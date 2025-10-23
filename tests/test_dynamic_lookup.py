import json
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from monitor_woo.api import app  # type: ignore

ROOT = Path(__file__).parent.parent
client = TestClient(app)


def load_order() -> Dict[str, Any]:
    return json.loads(
        (ROOT / "woocommerce-order-created.json").read_text(encoding="utf-8")
    )


class DummyMC:
    """Minimal stand-in for MonitorClient focusing on find_part_by_sku."""

    def __init__(self, hits: dict[str, str | int]):
        self.hits = hits

    def find_part_by_sku(
        self,
        sku: str,
        *,
        refresh: bool = False,
        attempt_single_fetch: bool = True,
    ):
        return self.hits.get(sku)


@pytest.fixture(autouse=True)
def patch_client(monkeypatch):
    # Patch _get_monitor_client to return dummy client always
    from monitor_woo import api as api_mod  # type: ignore

    def _fake_get(ext):  # type: ignore
        return DummyMC({"NEW-SKU": 999001, "STR-SKU": "123456"})

    monkeypatch.setattr(api_mod, "_get_monitor_client", _fake_get)
    # Clear monitor client cache so patched function is used
    api_mod._monitor_client_cache.clear()
    yield
    api_mod._monitor_client_cache.clear()


def test_dynamic_lookup_adds_numeric_mapping(tmp_path, monkeypatch):
    order = load_order()
    # Inject a new line with unmapped numeric part
    order["line_items"][0]["sku"] = "NEW-SKU"
    # Config: empty skuPartMap + dynamicSkuLookup enabled
    raw = json.loads(
        (ROOT / "config" / "example.json").read_text(encoding="utf-8")
    )
    raw["skuPartMap"] = {}
    raw["extensions"]["monitorClient"]["dynamicSkuLookup"] = True
    cfg_path = tmp_path / "dyn.json"
    cfg_path.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setenv("APP_ENV", "dev")
    resp = client.post(
        "/transform", json={"order": order, "config_path": str(cfg_path)}
    )
    assert resp.status_code == 200
    data = resp.json()
    # PartId from dummy lookup should appear
    assert data["payload"]["Rows"][0]["PartId"] == 999001


def test_dynamic_lookup_coerces_string_numeric(tmp_path, monkeypatch):
    order = load_order()
    order["line_items"][0]["sku"] = "STR-SKU"
    raw = json.loads(
        (ROOT / "config" / "example.json").read_text(encoding="utf-8")
    )
    raw["skuPartMap"] = {}
    raw["extensions"]["monitorClient"]["dynamicSkuLookup"] = True
    cfg_path = tmp_path / "dyn2.json"
    cfg_path.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setenv("APP_ENV", "dev")
    resp = client.post(
        "/transform", json={"order": order, "config_path": str(cfg_path)}
    )
    assert resp.status_code == 200
    part_id = resp.json()["payload"]["Rows"][0]["PartId"]
    # Should be int after coercion
    assert isinstance(part_id, int)
    assert part_id == 123456


def test_dynamic_lookup_missing_still_errors(tmp_path, monkeypatch):
    order = load_order()
    order["line_items"][0]["sku"] = "UNKNOWN-NEVER"
    raw = json.loads(
        (ROOT / "config" / "example.json").read_text(encoding="utf-8")
    )
    raw["skuPartMap"] = {}
    raw["extensions"]["monitorClient"]["dynamicSkuLookup"] = True
    cfg_path = tmp_path / "dyn3.json"
    cfg_path.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setenv("APP_ENV", "dev")
    resp = client.post(
        "/transform", json={"order": order, "config_path": str(cfg_path)}
    )
    assert resp.status_code == 422
    assert "Missing part mapping" in resp.json()["detail"]
