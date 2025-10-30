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
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .client import MonitorClient, MonitorClientError
from .config_loader import RuntimeConfig, load_config
from .logging_setup import configure_logging, mask_for_logging
from .transformer import transform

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
                import logging
                logger = logging.getLogger("monitor_woo.api")
                logger.info(
                    "customer.created",
                    extra={
                        "event": "customer.created",
                        "company": company,
                        "email": email,
                        "customer_id": customer_id
                    }
                )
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


def main():  # pragma: no cover
    import uvicorn
    host = os.getenv("WOOC_MONITOR_HOST", "0.0.0.0")
    port = int(os.getenv("WOOC_MONITOR_PORT", "8000"))
    uvicorn.run("monitor_woo.api:app", host=host, port=port, reload=False)


__all__ = ["app", "main"]
