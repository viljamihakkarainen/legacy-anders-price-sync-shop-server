import json
from pathlib import Path
from typing import Any, Dict

from fastapi.testclient import TestClient

from monitor_woo.api import app  # type: ignore

ROOT = Path(__file__).parent.parent
client = TestClient(app)


def load_order() -> Dict[str, Any]:
    return json.loads(
        (ROOT / "woocommerce-order-created.json").read_text(encoding="utf-8")
    )


class DummyMC:
    def __init__(self):  # noqa: D401
        # No state needed for dummy
        pass

    def find_customer_by_name(self, name: str):  # noqa: D401
        if name == "DynamicCo":
            return 54321
        return None


def test_dynamic_customer_lookup(tmp_path, monkeypatch):
    order = load_order()
    order["billing"]["company"] = "DynamicCo"
    raw = json.loads(
        (ROOT / "config" / "example.json").read_text(encoding="utf-8")
    )
    # Remove existing customers to force dynamic path
    raw["customers"] = {}
    raw.setdefault("extensions", {}).setdefault("monitorClient", {})[
        "dynamicCustomerLookup"
    ] = True
    cfg_path = tmp_path / "dyn_customer.json"
    cfg_path.write_text(json.dumps(raw), encoding="utf-8")
    from monitor_woo import api as api_mod  # type: ignore

    def _fake_get(ext):  # type: ignore
        return DummyMC()

    monkeypatch.setattr(api_mod, "_get_monitor_client", _fake_get)
    api_mod._monitor_client_cache.clear()  # ensure patched
    resp = client.post(
        "/transform", json={"order": order, "config_path": str(cfg_path)}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["payload"]["CustomerId"] == 54321


def test_dynamic_customer_missing_still_errors(tmp_path, monkeypatch):
    order = load_order()
    order["billing"]["company"] = "UnknownDynamicCo"
    raw = json.loads(
        (ROOT / "config" / "example.json").read_text(encoding="utf-8")
    )
    raw["customers"] = {}
    raw.setdefault("extensions", {}).setdefault("monitorClient", {})[
        "dynamicCustomerLookup"
    ] = True
    cfg_path = tmp_path / "dyn_customer2.json"
    cfg_path.write_text(json.dumps(raw), encoding="utf-8")
    from monitor_woo import api as api_mod  # type: ignore

    class EmptyMC:
        def find_customer_by_name(self, name: str):
            return None

    def _fake_get(ext):  # type: ignore
        return EmptyMC()

    monkeypatch.setattr(api_mod, "_get_monitor_client", _fake_get)
    api_mod._monitor_client_cache.clear()
    resp = client.post(
        "/transform", json={"order": order, "config_path": str(cfg_path)}
    )
    assert resp.status_code == 422
    assert "Missing customer mapping" in resp.json()["detail"]
