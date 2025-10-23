import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import jsonschema  # type: ignore
except ImportError:  # pragma: no cover
    jsonschema = None  # type: ignore


class ConfigValidationError(Exception):
    """Raised when configuration fails schema validation."""


@dataclass(frozen=True)
class DeliveryDateRule:
    mode: str
    days: Optional[int] = None
    calendar: Optional[str] = None


@dataclass(frozen=True)
class ShippingWarehouseRule:
    warehouse_id: int
    priority: int
    match: Dict[str, str]


@dataclass(frozen=True)
class DiscountRule:
    discount_percent: float
    priority: int
    match: Dict[str, Any]


@dataclass(frozen=True)
class PaymentTermMapping:
    payment_term_id: int


@dataclass(frozen=True)
class BusinessRules:
    customer_group_mapping: Dict[str, int] = field(default_factory=dict)
    discount_rules: List[DiscountRule] = field(default_factory=list)
    payment_term_mapping: Dict[str, PaymentTermMapping] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class FallbackDefaults:
    warehouse_id: Optional[int]
    order_type_id: Optional[int]
    project_id: Optional[int]
    is_stock_order: bool
    desired_delivery_date_rule: DeliveryDateRule
    lock_row_prices: bool = True
    payment_term_id: Optional[int] = None
    account_group_id: Optional[int] = None


@dataclass(frozen=True)
class RuntimeConfig:
    version: str
    customers: Dict[str, int]
    sku_part_map: Dict[str, int]
    shipping_warehouse_map: List[ShippingWarehouseRule]
    payment_order_type_map: Dict[str, int]
    fallback_defaults: FallbackDefaults
    price_strategy: str = "useWooNet"
    tax_handling: str = "monitorAuto"
    forced_vat_rate_id: Optional[int] = None
    row_notes: Dict[str, bool] = field(default_factory=dict)
    # Default order number strategy prefers Woo order_key for uniqueness
    order_number_strategy: str = "useWooOrderKey"
    order_number_prefix: str = ""
    order_number_suffix: str = ""
    error_handling: Dict[str, str] = field(default_factory=dict)
    logging: Dict[str, Any] = field(default_factory=dict)
    extensions: Dict[str, Any] = field(default_factory=dict)
    business_rules: BusinessRules = field(default_factory=BusinessRules)


SCHEMA_PATH = (
    Path(__file__).parent.parent.parent
    / "schemas"
    / "monitor-woo-config.schema.json"
)


def load_schema() -> Dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _validate(raw: Dict[str, Any]) -> None:
    if jsonschema is None:
        return
    schema = load_schema()
    jsonschema.validate(raw, schema)  # type: ignore


def _coerce_delivery_rule(d: Dict[str, Any]) -> DeliveryDateRule:
    return DeliveryDateRule(
        mode=d["mode"], days=d.get("days"), calendar=d.get("calendar")
    )


def _coerce_shipping_rule(d: Dict[str, Any]) -> ShippingWarehouseRule:
    return ShippingWarehouseRule(
        warehouse_id=d["warehouseId"],
        priority=d.get("priority", 0),
        match=d["match"],
    )


def _coerce_discount_rule(d: Dict[str, Any]) -> DiscountRule:
    return DiscountRule(
        discount_percent=d["discountPercent"],
        priority=d.get("priority", 0),
        match=d["match"],
    )


def _coerce_payment_term_mapping(d: Dict[str, Any]) -> PaymentTermMapping:
    return PaymentTermMapping(
        payment_term_id=d["paymentTermId"],
    )


def _coerce_business_rules(d: Dict[str, Any]) -> BusinessRules:
    customer_group_mapping = d.get("customerGroupMapping", {})
    
    discount_rules = sorted(
        (
            _coerce_discount_rule(r)
            for r in d.get("discountRules", [])
        ),
        key=lambda r: r.priority,
        reverse=True,
    )
    
    payment_term_mapping = {
        k: _coerce_payment_term_mapping(v)
        for k, v in d.get("paymentTermMapping", {}).items()
    }
    
    return BusinessRules(
        customer_group_mapping=customer_group_mapping,
        discount_rules=discount_rules,
        payment_term_mapping=payment_term_mapping,
    )


def _coerce_fallback(d: Dict[str, Any]) -> FallbackDefaults:
    return FallbackDefaults(
        warehouse_id=d.get("warehouseId"),
        order_type_id=d.get("orderTypeId"),
        project_id=d.get("projectId"),
        is_stock_order=d.get("isStockOrder", False),
        desired_delivery_date_rule=_coerce_delivery_rule(
            d["desiredDeliveryDateRule"]
        ),
        lock_row_prices=d.get("lockRowPrices", True),
        payment_term_id=d.get("paymentTermId"),
        account_group_id=d.get("accountGroupId"),
    )


def _normalize_keys_lower(map_: Dict[str, int]) -> Dict[str, int]:
    return {k.lower(): v for k, v in map_.items()}


def build_runtime(raw: Dict[str, Any]) -> RuntimeConfig:
    # Work on a shallow copy so we can strip editor-only keys like $schema
    data = dict(raw)
    data.pop("$schema", None)
    _validate(data)
    customers = _normalize_keys_lower(data["customers"])
    sku_part = data["skuPartMap"]
    shipping_rules = sorted(
        (
            _coerce_shipping_rule(r)
            for r in data["shippingWarehouseMap"]
        ),
        key=lambda r: r.priority,
        reverse=True,
    )
    fallback = _coerce_fallback(data["fallbackDefaults"])
    business_rules = _coerce_business_rules(data.get("businessRules", {}))
    return RuntimeConfig(
        version=data["version"],
        customers=customers,
        sku_part_map=sku_part,
        shipping_warehouse_map=shipping_rules,
        payment_order_type_map=data["paymentOrderTypeMap"],
        fallback_defaults=fallback,
        price_strategy=data.get("priceStrategy", "useWooNet"),
        tax_handling=data.get("taxHandling", "monitorAuto"),
        forced_vat_rate_id=data.get("forcedVatRateId"),
        row_notes=data.get("rowNotes", {}),
        # Default now prefers Woo order_key for uniqueness
        order_number_strategy=data.get(
            "orderNumberStrategy", "useWooOrderKey"
        ),
        order_number_prefix=data.get("orderNumberPrefix", ""),
        order_number_suffix=data.get("orderNumberSuffix", ""),
        error_handling=data.get("errorHandling", {}),
        logging=data.get("logging", {}),
        extensions=data.get("extensions", {}),
        business_rules=business_rules,
    )


def load_config(path: str | Path) -> RuntimeConfig:
    p = Path(path)
    raw = json.loads(p.read_text(encoding="utf-8"))
    return build_runtime(raw)


__all__ = [
    "RuntimeConfig",
    "load_config",
    "ConfigValidationError",
]
