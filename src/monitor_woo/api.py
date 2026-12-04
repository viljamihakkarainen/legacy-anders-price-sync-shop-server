"""HTTP API exposing Woo -> Monitor transform.

Extension: Optional auto-post to Monitor ERP if configuration contains
`extensions.monitorClient` with:

    {
        "baseUrl": "https://host:8001",
        "languageCode": "fi",
        "companyNumber": "42",
        "forceRelogin": false,
        "autoPost": true
    }

Credentials are read from MONITOR_USERNAME and MONITOR_PASSWORD environment
variables. The MonitorClient session is cached per unique extension
configuration.
"""
import os
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .client import MonitorClient, MonitorClientError
from .config_loader import RuntimeConfig, load_config
from .logging_setup import configure_logging, mask_for_logging
from .transformer import transform
from  dotenv import load_dotenv
from woocommerce import API as WC_API

app = FastAPI(
    title="Monitor Woo Integration API",
    version="0.1.0",
    description=(
        """API for transforming WooCommerce orders into Monitor ERP
        CustomerOrder payloads. Optionally auto-posts when configuration
        includes an 'extensions.monitorClient' block with 'autoPost': true.

        Key endpoints:
        * POST /transform – perform transformation (and optional post).
        * GET  /health – liveness probe.

        Docs: Swagger UI: /docs, OpenAPI JSON: /openapi.json.
        """
    ),
    openapi_url="/openapi.json",
)


class TransformRequest(BaseModel):
    """Input body for the /transform endpoint.

    Provide a WooCommerce order JSON object directly. The logic maps /
    enriches the data into a Monitor ERP CustomerOrder payload.
    """

    # Accept arbitrary fields from WooCommerce order
    model_config = ConfigDict(
        extra='allow',
        json_schema_extra={
            "example": {
                "id": 2706,
                "parent_id": 0,
                "status": "on-hold",
                "currency": "EUR",
                "order_key": "wc_order_Fb5gE9l7XzgCx",
                "number": "2706",
                "billing": {
                    "first_name": "Testinimi",
                    "last_name": "Testisukunimi",
                    "company": "Testityritys"
                },
                "line_items": [
                    {
                        "id": 46,
                        "name": "Takavalo Aspöck Multipoint V vasen",
                        "product_id": 2604,
                        "sku": "1148951-V",
                        "quantity": 1,
                        "subtotal": "1000.00",
                        "total": "1000.00"
                    }
                ]
            }
        }
    )


class TransformResponse(BaseModel):
    """Successful transform output."""

    payload: Dict[str, Any] = Field(
        ..., description="CustomerOrder JSON payload (ready to POST)."
    )
    config_version: str = Field(
        ..., description="Version string from the configuration used."
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "payload": {
                    "CustomerId": 12345,
                    "OrderNumber": "wc_1234",
                    "IsStockOrder": False,
                    "Rows": [
                        {
                            "PartId": 987654,
                            "OrderedQuantity": 1,
                            "OrderRowType": 1,
                            "Price": 1000,
                            "PriceLockedFromAutomaticChanges": True,
                            "PartDescription": "Sample Product"
                        }
                    ],
                },
                "config_version": "2025-08-29",
            }
        }
    )


@lru_cache(maxsize=4)
def _load_cfg(path: str) -> RuntimeConfig:
    cfg = load_config(path)
    # Configure logging on first successful load.
    configure_logging(cfg.logging)
    return cfg


_monitor_client_cache: dict[tuple, MonitorClient] = {}


def _get_monitor_client(ext: dict) -> MonitorClient:
    key = (
        ext.get("baseUrl"),
        ext.get("languageCode"),
        ext.get("companyNumber"),
        bool(ext.get("forceRelogin")),
    )
    if key in _monitor_client_cache:
        return _monitor_client_cache[key]
    import os

    # Simple credential resolution from standard environment variables
    user = os.getenv("MONITOR_USERNAME")
    pwd = os.getenv("MONITOR_PASSWORD")

    if not user or not pwd:
        raise MonitorClientError(
            "Missing Monitor credentials: environment variables "
            "MONITOR_USERNAME and MONITOR_PASSWORD must be set"
        )
    client = MonitorClient(
        ext["baseUrl"],
        language_code=ext.get("languageCode", "fi"),
        company_number=ext["companyNumber"],
        username=user,
        password=pwd,
        force_relogin=bool(ext.get("forceRelogin", False)),
    )
    _monitor_client_cache[key] = client
    return client


def _default_config_path() -> Path:
    return Path(__file__).parent.parent.parent / "config" / "example.json"


def _effective_config_path(request_override: Optional[str]) -> str:
    """Resolve which config path to use based on environment.

    Precedence:
    1. If APP_ENV=prod: use MONITOR_WOO_CONFIG (fallback to default example).
    2. Else (dev): request override; else MONITOR_WOO_CONFIG; else default.
    """
    env = os.getenv("APP_ENV", "dev").lower()
    fixed = os.getenv("MONITOR_WOO_CONFIG")
    if env == "prod":
        return fixed or str(_default_config_path())
    # dev / other
    return request_override or fixed or str(_default_config_path())


def _augment_config_with_dynamic_skus(
    order: Dict[str, Any], cfg: RuntimeConfig
) -> RuntimeConfig:
    """If dynamicSkuLookup is enabled, attempt to resolve unmapped SKUs.

    Returns (possibly new) RuntimeConfig with augmented sku_part_map.
    Raises ValueError if after attempts any SKU remains unmapped.
    """
    ext = None
    if cfg.extensions:
        ext = (cfg.extensions or {}).get("monitorClient")
    if not (ext and ext.get("dynamicSkuLookup")):
        return cfg
    mc: MonitorClient
    try:
        mc = _get_monitor_client(ext)
    except MonitorClientError as e:  # pragma: no cover
        raise ValueError(f"Monitor client init failed: {e}") from e
    missing_map: dict[str, str] = {}

    def _maybe_add_mapping(line: Dict[str, Any]) -> None:
        sku = line.get("sku")
        if not sku or sku in cfg.sku_part_map:
            return
        part_no = mc.find_part_by_sku(
            sku, refresh=False, attempt_single_fetch=True
        )
        if not part_no:
            return
        # Coerce numeric string to int for consistency with static config
        pn = str(part_no)
        if pn.isdigit():
            try:
                missing_map[sku] = int(pn)  # type: ignore
                return
            except Exception:  # pragma: no cover
                pass
        missing_map[sku] = part_no  # type: ignore

    for line in order.get("line_items", []):
        _maybe_add_mapping(line)
    if not missing_map:
        # No new mappings discovered; verify completeness
        for line in order.get("line_items", []):
            s = line.get("sku")
            if s and s not in cfg.sku_part_map:
                raise ValueError(f"Missing part mapping for SKU {s}")
        return cfg
    # Build augmented config
    new_map = dict(cfg.sku_part_map)
    new_map.update(missing_map)
    return RuntimeConfig(
        version=cfg.version,
        customers=cfg.customers,
        sku_part_map=new_map,
        shipping_warehouse_map=cfg.shipping_warehouse_map,
        payment_order_type_map=cfg.payment_order_type_map,
        fallback_defaults=cfg.fallback_defaults,
        price_strategy=cfg.price_strategy,
        tax_handling=cfg.tax_handling,
        forced_vat_rate_id=cfg.forced_vat_rate_id,
        row_notes=cfg.row_notes,
        order_number_strategy=cfg.order_number_strategy,
        order_number_prefix=cfg.order_number_prefix,
        order_number_suffix=cfg.order_number_suffix,
        error_handling=cfg.error_handling,
        logging=cfg.logging,
        extensions=cfg.extensions,
    )


def _augment_config_with_dynamic_customer(
    order: Dict[str, Any], cfg: RuntimeConfig
) -> RuntimeConfig:
    """If dynamicCustomerLookup is enabled, resolve unknown billing.company.

    Adds a lower-cased company name -> CustomerId mapping when found. Returns
    original cfg if no change. Raises ValueError if lookup enabled but name
    still unmapped and policy is 'error'.
    """
    ext = (
        (cfg.extensions or {}).get("monitorClient")
        if cfg.extensions else None
    )
    if not (ext and ext.get("dynamicCustomerLookup")):
        return cfg

    billing = order.get("billing", {}) or {}
    company = billing.get("company")
    email = billing.get("email")
    customer_name = company or email
    if not customer_name:
        return cfg

    key = company.lower()
    if key in cfg.customers:
        return cfg

    try:
        mc = _get_monitor_client(ext)
    except MonitorClientError as e:  # pragma: no cover
        raise ValueError(f"Monitor client init failed: {e}") from e

    # Attempt lookup via client (future: more sophisticated search)
    finder = getattr(mc, "find_customer_by_name", None)
    customer_id = None
    if callable(finder):  # type: ignore
        try:
            customer_id = finder(customer_name)
        except Exception:  # pragma: no cover - defensive
            customer_id = None

    # If not found, check if we should create
    if not customer_id:
        policy = cfg.error_handling.get("onMissingCustomer", "error")

        if policy == "create":
            if not email:
                raise ValueError(
                    f"Cannot create customer '{customer_name}': missing billing company or email"
                )

            try:
                customer_id = mc.create_customer(customer_name)
            except MonitorClientError as e:
                raise ValueError(
                    f"Failed to create customer '{customer_name}': {e}"
                ) from e
        else:
            # Let downstream policy decide (select_customer)
            return cfg

    if not customer_id:
        # Let downstream policy decide (select_customer) if not added
        return cfg

    new_customers = dict(cfg.customers)
    new_customers[key] = int(customer_id)  # ensure int

    return RuntimeConfig(
        version=cfg.version,
        customers=new_customers,
        sku_part_map=cfg.sku_part_map,
        shipping_warehouse_map=cfg.shipping_warehouse_map,
        payment_order_type_map=cfg.payment_order_type_map,
        fallback_defaults=cfg.fallback_defaults,
        price_strategy=cfg.price_strategy,
        tax_handling=cfg.tax_handling,
        forced_vat_rate_id=cfg.forced_vat_rate_id,
        row_notes=cfg.row_notes,
        order_number_strategy=cfg.order_number_strategy,
        order_number_prefix=cfg.order_number_prefix,
        order_number_suffix=cfg.order_number_suffix,
        error_handling=cfg.error_handling,
        logging=cfg.logging,
        extensions=cfg.extensions,
    )


@app.post(
    "/transform",
    response_model=TransformResponse,
    summary="Transform WooCommerce order",
    response_description=(
        "Monitor ERP CustomerOrder payload plus config version."
    ),
    tags=["transform"],
    operation_id="transformOrder",
)
def api_transform(req: TransformRequest):  # type: ignore
    """Perform a stateless transform of a WooCommerce order into a Monitor ERP
    CustomerOrder payload.

    If configuration has extensions.monitorClient.autoPost true, the order is
    also submitted to Monitor ERP (idempotent by order-based key). A Monitor
    posting failure returns HTTP 502 after transform succeeds.
    """
    order_dict = req.model_dump()
    cfg_path = _effective_config_path(None)
    try:
        cfg = _load_cfg(cfg_path)
    except Exception as e:  # pragma: no cover
        raise HTTPException(status_code=400, detail=f"Config load failed: {e}")
    import logging
    logger = logging.getLogger("monitor_woo.api")
    # Prepare masked order snapshot for potential future richer logging.
    _ = mask_for_logging(order_dict, cfg.logging)  # noqa: F841
    # Optional strict testing shortcut: simulate prod missing mappings without
    # crafting a separate config (dev only convenience)
    if os.getenv("MONITOR_WOO_STRICT_EMPTY_MAPS") == "1":
        cfg = RuntimeConfig(
            version=cfg.version,
            customers={},
            sku_part_map={},
            shipping_warehouse_map=cfg.shipping_warehouse_map,
            payment_order_type_map=cfg.payment_order_type_map,
            fallback_defaults=cfg.fallback_defaults,
            price_strategy=cfg.price_strategy,
            tax_handling=cfg.tax_handling,
            forced_vat_rate_id=cfg.forced_vat_rate_id,
            row_notes=cfg.row_notes,
            order_number_strategy=cfg.order_number_strategy,
            order_number_prefix=cfg.order_number_prefix,
            order_number_suffix=cfg.order_number_suffix,
            error_handling={
                **cfg.error_handling,
                "onMissingCustomer": cfg.error_handling.get(
                    "onMissingCustomer", "error"
                ),
                "onMissingPart": cfg.error_handling.get(
                    "onMissingPart", "error"
                ),
            },
            logging=cfg.logging,
            extensions=cfg.extensions,
        )
    # Dynamic augmentation (separate helpers keep complexity low)
    try:
        cfg_effective = _augment_config_with_dynamic_customer(order_dict, cfg)
        cfg_effective = _augment_config_with_dynamic_skus(
            order_dict, cfg_effective
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    # Create client if Monitor extension is configured (for PartId lookup)
    ext = cfg.extensions.get("monitorClient") if cfg.extensions else None
    client = None
    if ext:
        try:
            client = _get_monitor_client(ext)
        except Exception as e:
            logger.warning(
                f"Failed to create Monitor client for PartId lookup: {e}"
            )

    try:
        transform_result = transform(order_dict, cfg_effective, client)
        payload = transform_result["payload"]
        post_creation_updates = transform_result["post_creation_updates"]
    except Exception as e:
        logger.error(
            "transform_failed",
            extra={
                "event": "transform_failed",
                "exception": str(e),
                "config_version": cfg.version,
            },
            exc_info=True,
        )
        raise HTTPException(status_code=422, detail=str(e))
    logger.info(
        "transform_ok",
        extra={
            "event": "transform_ok",
            "config_version": cfg.version,
        },
    )
    # Optional auto-post extension
    if ext and ext.get("autoPost", True) and client:
        try:
            idem = f"woo-{order_dict.get('id', order_dict.get('number'))}"
            create_response = client.create_customer_order(
                payload, idempotency_key=idem
            )

            # Handle post-creation updates (e.g., PaymentTermId)
            if post_creation_updates:
                customer_order_id = create_response.get("EntityId")
                if customer_order_id:
                    client.set_customer_order_properties(
                        customer_order_id, post_creation_updates
                    )
                    logger.info(
                        "monitor.post_updates.ok",
                        extra={
                            "event": "monitor.post_updates.ok",
                            "config_version": cfg.version,
                            "order_id": order_dict.get("id"),
                            "updates": list(post_creation_updates.keys()),
                        },
                    )

            logger.info(
                "monitor.post.ok",
                extra={
                    "event": "monitor.post.ok",
                    "config_version": cfg.version,
                    "order_id": order_dict.get("id"),
                },
            )
        except MonitorClientError as e:  # Retry error derives from base
            logger.error(
                "monitor.post.error",
                extra={
                    "event": "monitor.post.error",
                    "config_version": cfg.version,
                    "order_id": order_dict.get("id"),
                },
                exc_info=True,
            )
            raise HTTPException(
                status_code=502, detail=f"Monitor post failed: {e}"
            )
    # Order body intentionally omitted from logs to limit volume.
    return TransformResponse(payload=payload, config_version=cfg.version)


@app.get(
    "/health", tags=["meta"], summary="Health probe", include_in_schema=True
)
def health():  # type: ignore
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def root():  # type: ignore
    """Simple index pointing to documentation."""
    return {
        "message": "See /docs for Swagger UI or /openapi.json for schema.",
        "endpoints": ["/transform", "/health", "/docs"],
    }


@app.post(
    "/admin/reload-config",
    include_in_schema=False,
)
def admin_reload_config(
    x_admin_token: Optional[str] = Header(None),
):  # type: ignore
    """Clear cached configuration so next request reloads it.

    To enable simple auth set MONITOR_WOO_ADMIN_TOKEN env var; if set,
    caller must provide matching X-Admin-Token header. If not set, endpoint
    is open (dev only).
    """
    expected = os.getenv("MONITOR_WOO_ADMIN_TOKEN")
    if expected and x_admin_token != expected:
        raise HTTPException(status_code=403, detail="Forbidden")
    _load_cfg.cache_clear()
    return {"status": "reloaded"}


@app.get(
    "/config",
    tags=["meta"],
    summary="Show effective runtime config (debug)",
    include_in_schema=True,
)
def show_config():  # type: ignore
    """Expose a safe subset of the loaded configuration to aid debugging.

    Redacts any future sensitive fields; omits full customer / part maps.
    In prod, still honors the environment-selected config path.
    """
    import os
    try:
        cfg_path = _effective_config_path(None)
        cfg = _load_cfg(cfg_path)
    except Exception as e:  # pragma: no cover
        raise HTTPException(status_code=500, detail=f"Config load failed: {e}")
    return {
        "version": cfg.version,
        "orderNumberStrategy": cfg.order_number_strategy,
        "priceStrategy": cfg.price_strategy,
        "taxHandling": cfg.tax_handling,
        "hasForcedVatRateId": bool(cfg.forced_vat_rate_id),
        "rowNotes": cfg.row_notes,
        "defaultIds": {
            "warehouseId": cfg.fallback_defaults.warehouse_id,
            "orderTypeId": cfg.fallback_defaults.order_type_id,
            "projectId": cfg.fallback_defaults.project_id,
        },
        "desiredDeliveryDateRule": (
            cfg.fallback_defaults.desired_delivery_date_rule.__dict__
        ),
        "shippingRuleCount": len(cfg.shipping_warehouse_map),
        "maps": {
            "customers": len(cfg.customers),
            "skuPartMap": len(cfg.sku_part_map),
            "paymentOrderTypeMap": len(cfg.payment_order_type_map),
        },
        "extensions": list(cfg.extensions.keys()),
        "appEnv": os.getenv("APP_ENV", "dev"),
    }

def _get_woocommerce_client() -> WC_API:
    """Create WooCommerce API client from environment variables."""
    url = os.getenv("WOOCOMMERCE_API_URL")
    version = os.getenv("WOOCOMMERCE_API_VERSION", "wc/v3")
    key = os.getenv("WOOCOMMERCE_API_KEY")
    secret = os.getenv("WOOCOMMERCE_API_SECRET")

    if not url or not key or not secret:
        raise ValueError(
            "Missing WooCommerce credentials: WOOCOMMERCE_API_URL, "
            "WOOCOMMERCE_API_KEY, and WOOCOMMERCE_API_SECRET must be set"
        )

    return WC_API(
        url=url,
        consumer_key=key,
        consumer_secret=secret,
        version=version,
        wp_api=True,
        timeout=30
    )


@app.get(
    "/update_balances",
    tags=["admin"],
    summary="Update part balances from Monitor ERP",
    include_in_schema=True,
)
def update_balances(
    x_admin_token: Optional[str] = Header(None),
    skus: Optional[str] = None,
    update_woocommerce: bool = False,
    dump_to_disk: bool = False,
    price_list_number: int = 1,
):
    """Fetch WooCommerce products and update stock status and prices from Monitor ERP.

    Workflow:
    1. Fetch all products from WooCommerce
    2. For each product, look up matching part in Monitor by SKU
    3. Get balance info from Monitor for each warehouse
    4. Update WooCommerce product with stock status and regular price

    Optional admin token protection via X-Admin-Token header if
    MONITOR_WOO_ADMIN_TOKEN is set.
    """
    import logging
    logger = logging.getLogger("monitor_woo.api")

    # Optional token check
    expected = os.getenv("MONITOR_WOO_ADMIN_TOKEN")
    if expected and x_admin_token != expected:
        raise HTTPException(status_code=403, detail="Forbidden")

    # Load config to get Monitor client settings
    cfg_path = _effective_config_path(None)
    try:
        cfg = _load_cfg(cfg_path)
    except Exception as e:
        raise HTTPException(
            status_code=400, detail=f"Config load failed: {e}"
        )

    ext = cfg.extensions.get("monitorClient") if cfg.extensions else None
    if not ext:
        raise HTTPException(
            status_code=400,
            detail="Monitor client not configured in extensions",
        )

    try:
        monitor_client = _get_monitor_client(ext)
    except MonitorClientError as e:
        raise HTTPException(
            status_code=502, detail=f"Monitor client init failed: {e}"
        )

    wc_client = None
    try:
        wc_client = _get_woocommerce_client()
        logger.info(
                "woocommerce.client.initialized",
                extra={"event": "woocommerce.client.initialized"}
        )
    except Exception as e:
        logger.warning(
                f"Failed to initialize WooCommerce client: {e}. "
                "Updates will be skipped.",
                extra={"event": "woocommerce.client.init_failed", "error": str(e)}
        )

    logger.info("balance_update.start", extra={"event": "balance_update.start"})

    try:
        # Fetch all warehouses once
        warehouses = monitor_client.list_warehouses()
        logger.info(
            "balance_update.warehouses_fetched",
            extra={
                "event": "balance_update.warehouses_fetched",
                "count": len(warehouses),
            },
        )
        # Fetch WooCommerce products
        wc_products = []
        if wc_client:
            try:
                page = 1
                per_page = 100
                while True:
                    products_page = wc_client.get(
                        "products",
                        params={"per_page": per_page, "page": page}
                    ).json()
                    if not products_page:
                        break
                    wc_products.extend(products_page)
                    if len(products_page) < per_page:
                        break
                    page += 1

                logger.info(
                    "woocommerce.products_fetched",
                    extra={
                        "event": "woocommerce.products_fetched",
                        "count": len(wc_products)
                    }
                )
            except Exception as e:
                logger.error(
                    "woocommerce.fetch_failed",
                    extra={"event": "woocommerce.fetch_failed", "error": str(e)},
                    exc_info=True
                )
                raise HTTPException(
                    status_code=502,
                    detail=f"Failed to fetch WooCommerce products: {e}"
                )

        # Filter products by SKU if specified
        if skus:
            sku_list = set(s.strip() for s in skus.split(","))
            wc_products = [p for p in wc_products if p.get("sku") in sku_list]

        # Build balance structure and update products
        balances: Dict[str, Dict[str, Any]] = {}
        wc_updates = {"success": 0, "failed": 0, "skipped": 0, "price_updates": 0}

        for wc_product in wc_products:
            sku = wc_product.get("sku")
            if not sku:
                logger.debug(
                    "woocommerce.product.no_sku",
                    extra={
                        "event": "woocommerce.product.no_sku",
                        "product_id": wc_product.get("id")
                    }
                )
                wc_updates["skipped"] += 1
                continue

            # Find matching Monitor part by SKU
            try:
                monitor_part = monitor_client.get_inventory_part_by_sku(sku)
            except MonitorClientError as e:
                logger.warning(
                    "monitor.part.not_found",
                    extra={
                        "event": "monitor.part.not_found",
                        "sku": sku,
                        "error": str(e)
                    }
                )
                wc_updates["skipped"] += 1
                continue

            part_id = monitor_part.get("Id")
            part_number = monitor_part.get("PartNumber")

            if not part_id:
                wc_updates["skipped"] += 1
                continue
            # find price from monitor
            list_id = monitor_client.get_price_list(price_list_number)
            sales_price = monitor_client.get_sales_price(part_id, price_list_id=list_id)

            # Calculate total balance across all warehouses
            total_balance = 0.0
            for warehouse in warehouses:
                warehouse_id = warehouse.get("Id")
                if not warehouse_id:
                    continue

                warehouse_key = str(warehouse_id)
                if warehouse_key not in balances:
                    balances[warehouse_key] = {}

                try:
                    balance_info = monitor_client.get_part_balance_info(
                        part_id, warehouse_id
                    )
                    balance = balance_info.get("CurrentBalance", 0.0)
                    total_balance += balance

                    balances[warehouse_key][str(part_number)] = {
                        "MonitorId": part_id,
                        "Balance": balance,
                        "SalesPrice": sales_price
                    }

                    logger.debug(
                        "balance_update.part_fetched",
                        extra={
                            "event": "balance_update.part_fetched",
                            "part_id": part_id,
                            "part_number": part_number,
                            "warehouse_id": warehouse_id,
                            "balance": balance
                        }
                    )
                except MonitorClientError as e:
                    logger.warning(
                        "balance_update.fetch_failed",
                        extra={
                            "event": "balance_update.fetch_failed",
                            "part_id": part_id,
                            "warehouse_id": warehouse_id,
                            "error": str(e),
                        },
                    )

            # Update WooCommerce product
            if wc_client and update_woocommerce:
                try:
                    product_id = wc_product.get("id")
                    current_status = wc_product.get("stock_status")
                    current_price = wc_product.get("regular_price")
                    new_status = "instock" if total_balance > 0 else "outofstock"

                    # Prepare update data
                    update_data = {}
                    #if current_status != new_status:
                    #    update_data["stock_status"] = new_status

                    # Only update price if StandardPrice > 0
                    if sales_price is not None and sales_price > 0 and str(sales_price) != current_price:
                        update_data["regular_price"] = str(sales_price)

                    # Only make API call if there's something to update
                    if update_data:
                        wc_client.put(f"products/{product_id}", update_data)

                        logger.info(
                            "woocommerce.product.updated",
                            extra={
                                "event": "woocommerce.product.updated",
                                "sku": sku,
                                "product_id": product_id,
                                "old_status": current_status,
                                "new_status": new_status,
                                "total_balance": total_balance,
                                "price_updated": "regular_price" in update_data,
                                "new_price": sales_price if "regular_price" in update_data else None
                            }
                        )
                        wc_updates["success"] += 1
                        if "regular_price" in update_data:
                            wc_updates["price_updates"] += 1
                    else:
                        wc_updates["skipped"] += 1

                except Exception as e:
                    logger.error(
                        "woocommerce.product.update_failed",
                        extra={
                            "event": "woocommerce.product.update_failed",
                            "sku": sku,
                            "error": str(e)
                        },
                        exc_info=True
                    )
                    wc_updates["failed"] += 1

        # Optionally dump to disk
        if dump_to_disk:
            output_path = Path(__file__).parent.parent.parent / "balances.json"
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(balances, f, indent=2)

            logger.info(
                "balance_update.disk_write_complete",
                extra={
                    "event": "balance_update.disk_write_complete",
                    "output_path": str(output_path),
                    "warehouse_count": len(balances),
                    "total_balances": sum(len(v) for v in balances.values()),
                },
            )

        logger.info(
            "balance_update.complete",
            extra={
                "event": "balance_update.complete",
                "products_processed": len(wc_products),
                **wc_updates
            }
        )

        return {
            "balances_updated": True,
            "products_processed": len(wc_products),
            "woocommerce_updates": wc_updates if wc_client else None
        }

    except Exception as e:
        logger.error(
            "balance_update.error",
            extra={"event": "balance_update.error", "error": str(e)},
            exc_info=True,
        )
        raise HTTPException(
            status_code=502, detail=f"Balance update failed: {e}"
        )


def main():  # pragma: no cover
    import uvicorn
    load_dotenv()
    host = os.getenv("WOOC_MONITOR_HOST", "0.0.0.0")
    port = int(os.getenv("WOOC_MONITOR_PORT", "8000"))
    uvicorn.run(app, host=host, port=port)
    uvicorn.run("monitor_woo.api:app", host=host, port=port, reload=False)


__all__ = ["app", "main"]
