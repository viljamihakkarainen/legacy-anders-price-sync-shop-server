import json
from pathlib import Path

import pytest

from monitor_woo import load_config, transform  # type: ignore
from monitor_woo.config_loader import build_runtime  # type: ignore

ROOT = Path(__file__).parent.parent


def load_sample_order():
    path = ROOT / "woocommerce-order-created.json"
    return json.loads(path.read_text(encoding="utf-8"))


def load_cfg():
    return load_config(ROOT / "config" / "example.json")


def load_raw_cfg():
    cfg_path = ROOT / "config" / "example.json"
    return json.loads(cfg_path.read_text(encoding="utf-8"))


# --- Core happy path tests ---
def test_basic_transform_builds_rows():
    order = load_sample_order()
    cfg = load_cfg()
    result = transform(order, cfg)
    payload = result["payload"]
    assert payload["CustomerId"] == 1132669047463242814
    # OrderTypeId omitted in default example now
    assert "OrderTypeId" not in payload
    assert payload["Rows"], "Expected at least one row"
    row = payload["Rows"][0]
    assert row["PartId"] == 987654
    assert row["OrderedQuantity"] == 1


def test_order_number_strategy_default():
    order = load_sample_order()
    cfg = load_cfg()
    result = transform(order, cfg)
    payload = result["payload"]
    # Default now prefers Woo order_key for uniqueness, but truncated to 15 chars
    # Original: "wc_order_Fb5gE9l7XzgCx" -> "wc_Fb5gE9l7XzgC"
    assert payload["OrderNumber"] == "wc_Fb5gE9l7XzgC"
    assert len(payload["OrderNumber"]) <= 15


def test_order_number_strategy_use_woo_number_legacy():
    order = load_sample_order()
    cfg_raw = load_raw_cfg()
    cfg_raw["orderNumberStrategy"] = "useWooNumber"
    cfg = build_runtime(cfg_raw)
    result = transform(order, cfg)
    payload = result["payload"]
    assert payload["OrderNumber"] == order["number"]


def test_desired_delivery_applied():
    order = load_sample_order()
    cfg_raw = load_raw_cfg()
    # Ensure rule explicitly set under fallbackDefaults
    cfg_raw["fallbackDefaults"]["desiredDeliveryDateRule"] = {
        "mode": "orderDatePlusDays",
        "days": 7,
    }
    cfg = build_runtime(cfg_raw)
    result = transform(order, cfg)
    payload = result["payload"]
    row = payload["Rows"][0]
    assert "DesiredDeliveryDate" in row


# --- Branch coverage tests ---
def test_missing_customer_error():
    cfg_raw = load_raw_cfg()
    order = load_sample_order()
    order["billing"]["company"] = "UnknownCo"
    cfg = build_runtime(cfg_raw)
    with pytest.raises(ValueError):
        transform(order, cfg)


def test_missing_customer_use_default():
    cfg_raw = load_raw_cfg()
    cfg_raw.setdefault("errorHandling", {})["onMissingCustomer"] = "useDefault"
    order = load_sample_order()
    order["billing"]["company"] = "NopeCo"
    cfg = build_runtime(cfg_raw)
    result = transform(order, cfg)
    payload = result["payload"]
    # Falls back to first configured customer id
    assert payload["CustomerId"] == 1132669047463242814


def test_missing_part_skip():
    cfg_raw = load_raw_cfg()
    cfg_raw.setdefault("errorHandling", {})["onMissingPart"] = "skip"
    order = load_sample_order()
    order["line_items"][0]["sku"] = "UNKNOWN-SKU"
    cfg = build_runtime(cfg_raw)
    result = transform(order, cfg)
    payload = result["payload"]
    assert payload["Rows"] == []


def test_missing_part_error():
    cfg_raw = load_raw_cfg()
    order = load_sample_order()
    order["line_items"][0]["sku"] = "UNKNOWN-SKU"
    cfg = build_runtime(cfg_raw)
    with pytest.raises(ValueError):
        transform(order, cfg)


def test_price_strategy_let_monitor_calculate():
    cfg_raw = load_raw_cfg()
    cfg_raw["priceStrategy"] = "letMonitorCalculate"
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    result = transform(order, cfg)
    payload = result["payload"]
    assert "Price" not in payload["Rows"][0]


def test_price_strategy_gross_minus_tax():
    cfg_raw = load_raw_cfg()
    cfg_raw["priceStrategy"] = "useWooGrossMinusTax"
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    order["line_items"][0]["subtotal"] = "124.00"
    order["line_items"][0]["subtotal_tax"] = "24.00"
    result = transform(order, cfg)
    payload = result["payload"]
    assert payload["Rows"][0]["Price"] == pytest.approx(124.00)


def test_delivery_date_same_as_order():
    cfg_raw = load_raw_cfg()
    cfg_raw["fallbackDefaults"]["desiredDeliveryDateRule"] = {
        "mode": "sameAsOrderDate"
    }
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    result = transform(order, cfg)
    payload = result["payload"]
    date_created = order["date_created"]
    assert payload["Rows"][0]["DesiredDeliveryDate"].startswith(
        date_created[:10]
    )


def test_delivery_date_none():
    cfg_raw = load_raw_cfg()
    cfg_raw["fallbackDefaults"]["desiredDeliveryDateRule"] = {"mode": "none"}
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    result = transform(order, cfg)
    payload = result["payload"]
    assert "DesiredDeliveryDate" not in payload["Rows"][0]


def test_delivery_date_plus_days():
    cfg_raw = load_raw_cfg()
    cfg_raw["fallbackDefaults"]["desiredDeliveryDateRule"] = {
        "mode": "orderDatePlusDays",
        "days": 2,
    }
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    result = transform(order, cfg)
    payload = result["payload"]
    assert payload["Rows"][0]["DesiredDeliveryDate"] is not None


def test_delivery_date_business_days():
    cfg_raw = load_raw_cfg()
    cfg_raw["fallbackDefaults"]["desiredDeliveryDateRule"] = {
        "mode": "orderDatePlusBusinessDays",
        "days": 3,
    }
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    result = transform(order, cfg)
    payload = result["payload"]
    assert payload["Rows"][0]["DesiredDeliveryDate"].startswith("2025-09-01")


# --- Additional branch coverage ---
def test_order_number_strategy_auto():
    cfg_raw = load_raw_cfg()
    cfg_raw["orderNumberStrategy"] = "auto"
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    result = transform(order, cfg)
    payload = result["payload"]
    assert payload["OrderNumber"] is None


def test_order_number_strategy_prefix_suffix():
    cfg_raw = load_raw_cfg()
    cfg_raw["orderNumberStrategy"] = "prefixWoo"
    cfg_raw["orderNumberPrefix"] = "PRE-"
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    result = transform(order, cfg)
    payload = result["payload"]
    assert payload["OrderNumber"].startswith("PRE-")
    assert len(payload["OrderNumber"]) <= 15  # Verify ERP limit compliance
    # Now suffix
    cfg_raw["orderNumberStrategy"] = "suffixWoo"
    cfg_raw["orderNumberSuffix"] = "-SUF"
    cfg2 = build_runtime(cfg_raw)
    result2 = transform(order, cfg2)
    payload2 = result2["payload"]
    assert payload2["OrderNumber"].endswith("-SUF")
    assert len(payload2["OrderNumber"]) <= 15  # Verify ERP limit compliance


def test_order_number_truncation():
    """Test that order numbers are properly truncated to 15 characters."""
    from monitor_woo.transformer import _truncate_order_number
    
    # Test cases
    test_cases = [
        # Strip _order_ and truncate
        ("wc_order_Fb5gE9l7XzgCx", "wc_Fb5gE9l7XzgC"),
        ("short", "short"),  # No change for short strings
        # Strip and truncate long string
        ("wc_order_VeryLongOrderNumberThatExceeds15Chars", "wc_VeryLongOrde"),
        ("order_12345", "order_12345"),  # No _order_ to strip, fits in 15
        ("", ""),  # Empty string
    ]
    
    for input_str, expected in test_cases:
        result = _truncate_order_number(input_str)
        assert result == expected, \
            f"Input: {input_str}, Expected: {expected}, Got: {result}"
        assert len(result) <= 15, \
            f"Result {result} exceeds 15 characters"


def test_row_notes_include_sku_and_line_id():
    cfg_raw = load_raw_cfg()
    cfg_raw["rowNotes"] = {
        "includeProductName": True,
        "includeSku": True,
        "includeWooLineId": True,
    }
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    result = transform(order, cfg)
    payload = result["payload"]
    row = payload["Rows"][0]
    assert row["AdditionalPartCode"] == order["line_items"][0]["sku"]
    assert row["CustomerOrderRowPosition"] == str(order["line_items"][0]["id"])


def test_price_lock_and_unit_price_quantity():
    cfg_raw = load_raw_cfg()
    # Ensure row price locking enabled for this test scenario even if
    # the shared example config sets it false.
    cfg_raw["fallbackDefaults"]["lockRowPrices"] = True
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    # Modify quantity & subtotal to test unit price division
    # and presence of price lock flag
    order["line_items"][0]["quantity"] = 4
    order["line_items"][0]["subtotal"] = "400.00"
    result = transform(order, cfg)
    payload = result["payload"]
    row = payload["Rows"][0]
    assert row["Price"] == pytest.approx(100.0)
    assert row.get("PriceLockedFromAutomaticChanges") is True


def test_warehouse_rule_match_variants():
    cfg_raw = load_raw_cfg()
    # Rule uses methodId, country, postcodePrefix to cover branches
    cfg_raw["shippingWarehouseMap"] = [
        {
            "match": {
                "methodId": "free_shipping",
                "country": "FI",
                "postcodePrefix": "111",
            },
            "warehouseId": 99,
            "priority": 5,
        }
    ]
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    result = transform(order, cfg)
    payload = result["payload"]
    assert payload["WarehouseId"] == 99


def test_missing_warehouse_error():
    cfg_raw = load_raw_cfg()
    cfg_raw["shippingWarehouseMap"] = []
    cfg_raw.setdefault("errorHandling", {})["onMissingWarehouse"] = "error"
    cfg = build_runtime(cfg_raw)
    order = load_sample_order()
    with pytest.raises(ValueError):
        transform(order, cfg)
