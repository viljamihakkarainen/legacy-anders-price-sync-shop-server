import copy

from monitor_woo import config_loader as cl  # type: ignore


def test_build_runtime_when_jsonschema_missing(monkeypatch):
    """Ensure _validate early-exit path (jsonschema == None) is covered.

    We monkeypatch the module attribute so _validate returns immediately
    without performing validation, exercising that branch for coverage.
    """
    monkeypatch.setattr(cl, "jsonschema", None)
    raw = {
        "version": "v1.2.3",
        "customers": {"example": 1},
        "skuPartMap": {"SKU": 10},
        "shippingWarehouseMap": [],
        "paymentOrderTypeMap": {"bacs": 5},
        "fallbackDefaults": {"desiredDeliveryDateRule": {"mode": "none"}},
    }
    runtime = cl.build_runtime(copy.deepcopy(raw))
    assert runtime.version == "v1.2.3"
    # Sanity: schema didn't run, but build still normalized
    # customer key to lower
    assert 1 in runtime.customers.values()
