import datetime as dt
import logging
from typing import Any, Dict, List, Optional

from .config_loader import RuntimeConfig
from .logging_setup import mask_for_logging


def select_customer(order: Dict[str, Any], cfg: RuntimeConfig) -> int:
    billing = order.get("billing", {})
    candidates = [billing.get("company"), billing.get("email")]
    for c in candidates:
        if c and c.lower() in cfg.customers:
            return cfg.customers[c.lower()]
    policy = cfg.error_handling.get("onMissingCustomer", "error")
    if policy == "useDefault":
        # Fall back to first configured customer mapping if available
        if cfg.customers:
            return next(iter(cfg.customers.values()))
        raise ValueError("No default customer available")
    raise ValueError("Missing customer mapping")


def _extract_shipping_context(order: Dict[str, Any]) -> Dict[str, Any]:
    shipping_lines = order.get("shipping_lines", [])
    if not shipping_lines:
        return {}
    sl = shipping_lines[0]
    shipping = order.get("shipping", {})
    return {
        "method_id": sl.get("method_id"),
        "method_title": sl.get("method_title"),
        "country": shipping.get("country"),
        "postcode": shipping.get("postcode"),
    }


def _rule_matches(rule_match: Dict[str, str], ctx: Dict[str, Any]) -> bool:
    if (
        rule_match.get("methodId")
        and rule_match["methodId"] != ctx.get("method_id")
    ):
        return False
    if (
        rule_match.get("methodTitleContains")
        and (ctx.get("method_title") or "").find(
            rule_match["methodTitleContains"]
        )
        == -1
    ):
        return False
    if (
        rule_match.get("country")
        and rule_match["country"] != ctx.get("country")
    ):
        return False
    if rule_match.get("postcodePrefix") and not (
        (ctx.get("postcode") or "").startswith(rule_match["postcodePrefix"])
    ):
        return False
    return True


def map_warehouse(order: Dict[str, Any], cfg: RuntimeConfig) -> int | None:
    ctx = _extract_shipping_context(order)
    for rule in cfg.shipping_warehouse_map:
        if _rule_matches(rule.match, ctx):
            return rule.warehouse_id
    policy = cfg.error_handling.get("onMissingWarehouse", "useDefault")
    if policy == "useDefault":
        return cfg.fallback_defaults.warehouse_id
    raise ValueError("Missing warehouse mapping")


def _truncate_order_number(order_num: str) -> str:
    """Truncate order number to fit Monitor ERP 15-character limit.
    
    Strips '_order_' from the middle and caps length to 15 characters.
    """
    if not order_num:
        return order_num
    
    # Strip '_order_' from the middle to save space
    cleaned = order_num.replace("_order_", "_")
    
    # Cap at 15 characters for Monitor ERP
    if len(cleaned) > 15:
        cleaned = cleaned[:15]
    
    return cleaned


def derive_order_number(order: Dict[str, Any], cfg: RuntimeConfig) -> Any:
    strategy = cfg.order_number_strategy
    # Prefer Woo order_key as it is globally unique; id/number may conflict.
    order_key = order.get("order_key")
    woo_number = order.get("number")
    
    if strategy == "useWooNumber":  # legacy option
        return _truncate_order_number(str(woo_number)) if woo_number else None
    if strategy == "useWooOrderKey":  # new explicit strategy
        return _truncate_order_number(order_key) if order_key else None
    if strategy == "auto":
        return None
    if strategy == "prefixWoo":
        prefixed = f"{cfg.order_number_prefix}{woo_number}"
        return _truncate_order_number(prefixed)
    if strategy == "suffixWoo":
        suffixed = f"{woo_number}{cfg.order_number_suffix}"
        return _truncate_order_number(suffixed)
    # Default fallback: use order_key if present else Woo number
    fallback = order_key or str(woo_number) if woo_number else None
    return _truncate_order_number(fallback) if fallback else None


def _calc_desired_delivery(order_date: Any, cfg: RuntimeConfig) -> Any:
    """Compute desired delivery date based on config rule.

    If order_date is missing or unparsable, return None (omit field).
    """
    rule = cfg.fallback_defaults.desired_delivery_date_rule
    if rule.mode == "none" or not order_date:
        return None
    try:
        base = dt.datetime.fromisoformat(str(order_date))
    except Exception:  # pragma: no cover - invalid format edge
        return None
    if rule.mode == "sameAsOrderDate":
        return base.isoformat()
    if rule.mode in ("orderDatePlusDays", "orderDatePlusBusinessDays"):
        days = rule.days or 0
        d = base
        added = 0
        while added < days:
            d += dt.timedelta(days=1)
            if rule.mode == "orderDatePlusBusinessDays" and d.weekday() >= 5:
                continue
            added += 1
        return d.isoformat()
    return None


def _unit_net(line: Dict[str, Any], cfg: RuntimeConfig) -> float | None:
    strategy = cfg.price_strategy
    qty = line.get("quantity", 1) or 1
    subtotal = float(line.get("subtotal")) if line.get("subtotal") else 0.0
    tax = float(line.get("subtotal_tax")) if line.get("subtotal_tax") else 0.0
    if strategy == "letMonitorCalculate":
        return None
    if strategy == "useWooNet":
        return subtotal / qty
    if strategy == "useWooGrossMinusTax":
        return (subtotal + tax - tax) / qty
    return subtotal / qty


def _build_row(item, discount_percent=None, client=None, cfg=None):
    """Build a single product row for Monitor ERP"""
    row = {
        "OrderRowType": 1,  # Part
        "PartDescription": item.get("name", ""),
        "OrderedQuantity": item.get("quantity", 0),
    }
    
    # Calculate price based on strategy
    if cfg:
        unit_price = _unit_net(item, cfg)
        if unit_price is not None:
            row["Price"] = unit_price
            # Add price lock flag if enabled
            lock_prices = (hasattr(cfg.fallback_defaults, 'lock_row_prices')
                           and cfg.fallback_defaults.lock_row_prices)
            if lock_prices:
                row["PriceLockedFromAutomaticChanges"] = True
    else:
        # Fallback for tests without config
        row["Price"] = float(item.get("price", 0))
    
    # Handle PartId lookup from SKU
    sku = item.get("sku")
    if sku:
        part_id = None
        # Try dynamic lookup first
        if client and hasattr(client, 'get_part_id_by_sku'):
            part_id = client.get_part_id_by_sku(sku)
        
        # Fall back to static mapping if dynamic lookup failed or no client
        if part_id is None and cfg and sku in cfg.sku_part_map:
            part_id = cfg.sku_part_map[sku]
        
        # Handle missing part based on config
        if part_id is None and cfg:
            error_handling = cfg.error_handling.get("onMissingPart", "error")
            if error_handling == "error":
                raise ValueError(f"Part not found for SKU: {sku}")
            elif error_handling == "skip":
                return None  # Skip this row entirely
        
        row["PartId"] = part_id
    
    # Apply row-level discount if provided
    if discount_percent is not None:
        row["Discount"] = discount_percent
    
    # Handle row notes if configured
    if cfg and hasattr(cfg, 'row_notes'):
        row_notes = cfg.row_notes
        if row_notes.get("includeSku") and sku:
            row["AdditionalPartCode"] = sku
        if row_notes.get("includeWooLineId"):
            line_id = item.get("id")
            if line_id is not None:
                row["CustomerOrderRowPosition"] = str(line_id)
    
    return row


def build_rows(
    order: Dict[str, Any],
    cfg: RuntimeConfig,
    client: Optional[Any] = None
) -> List[Dict[str, Any]]:
    # Calculate discount percentage for all rows
    discount_percent = _calculate_discount_percent()
    
    rows: List[Dict[str, Any]] = []
    for idx, line in enumerate(order.get("line_items", []), start=1):
        row = _build_row(line, discount_percent, client, cfg)
        if row:  # Skip None rows (when onMissingPart = "skip")
            rows.append(row)
    return rows


def _calculate_discount_percent() -> float:
    """Calculate discount percentage based on embedded business rules."""
    # Embedded business rule: discount_percent = "15"
    # This is hardcoded per the custom input specification
    return 15.0


def _resolve_payment_terms(cfg: RuntimeConfig) -> int | None:
    """Resolve payment term ID based on embedded business rules."""
    # Embedded business rule: pay_time = "30"
    # This is hardcoded per the custom input specification
    pay_time = "30"
    
    # Look up payment term mapping
    term_mapping = cfg.business_rules.payment_term_mapping
    
    if pay_time in term_mapping:
        mapping = term_mapping[pay_time]
        return mapping.payment_term_id
    
    # Use fallback default
    return cfg.fallback_defaults.payment_term_id


def _resolve_category_string() -> str:
    """Resolve category string based on embedded business rules."""
    # Embedded business rule: group = "S-ryhma"
    # This is hardcoded per the custom input specification
    return "S-ryhma"


def transform(
    order: Dict[str, Any],
    cfg: RuntimeConfig,
    client: Optional[Any] = None
) -> Dict[str, Any]:
    logger = logging.getLogger("monitor_woo.transformer")
    masked_order = mask_for_logging(order, cfg.logging)
    logger.debug(
        "transform_start",
        extra={
            "event": "transform_start",
            "config_version": cfg.version,
        },
    )
    customer_id = select_customer(order, cfg)
    # Warehouse mapping: map_warehouse already applies policy (returns default
    # or raises). No reachable branch sets a deliberate None currently, so we
    # remove the previously unreachable omission logic.
    warehouse_id = map_warehouse(order, cfg)
    order_number = derive_order_number(order, cfg)
    desired_delivery = _calc_desired_delivery(order.get("date_created"), cfg)
    rows = build_rows(order, cfg, client)
    
    # Calculate business rule values
    payment_term_id = _resolve_payment_terms(cfg)
    category_string = _resolve_category_string()
    
    payload = {
        "CustomerId": customer_id,
        "OrderNumber": order_number,
        "IsStockOrder": cfg.fallback_defaults.is_stock_order,
        "Rows": rows,
    }
    # Include identifiers only when provided / resolved
    if cfg.fallback_defaults.order_type_id is not None:
        payload["OrderTypeId"] = cfg.fallback_defaults.order_type_id
    if warehouse_id is not None:
        payload["WarehouseId"] = warehouse_id
    if cfg.fallback_defaults.project_id is not None:
        payload["ProjectId"] = cfg.fallback_defaults.project_id
    
    # Add business rule fields (none for CreateCustomerOrder payload)
    # Account groups and categories are set via post-creation updates
    
    if desired_delivery:
        for r in rows:
            r.setdefault("DesiredDeliveryDate", desired_delivery)
    
    # Prepare post-creation updates
    post_creation_updates = {}
    if payment_term_id is not None:
        post_creation_updates["PaymentTermId"] = payment_term_id
    if category_string is not None:
        post_creation_updates["CategoryString"] = category_string
    
    logger.debug(
        "transform_end",
        extra={
            "event": "transform_end",
            "config_version": cfg.version,
            "order_id": order.get("id"),
            # include a tiny masked snippet for traceability
            "masked_order": {"id": masked_order.get("id")},
        },
    )
    logger.info(
        "transform.builtPayload",
        extra={
            "event": "transform.builtPayload",
            "config_version": cfg.version,
            "order_id": order.get("id"),
            "row_count": len(rows),
            "has_post_creation_updates": bool(post_creation_updates),
        },
    )
    
    return {
        "payload": payload,
        "post_creation_updates": post_creation_updates
    }


__all__ = ["transform"]
