import json
from pathlib import Path

from fastapi.testclient import TestClient

from monitor_woo.api import app  # type: ignore

ROOT = Path(__file__).parent.parent
client = TestClient(app)


def load_order():
    order_path = ROOT / "woocommerce-order-created.json"
    return json.loads(order_path.read_text(encoding="utf-8"))


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_transform_ok():
    order = load_order()
    resp = client.post("/transform", json={"order": order})
    assert resp.status_code == 200
    body = resp.json()
    assert body["payload"]["CustomerId"] == 1132669047463242814
    assert body["config_version"].startswith("v")


def test_transform_missing_part_error():
    order = load_order()
    # Break SKU mapping to trigger error branch
    order["line_items"][0]["sku"] = "UNKNOWN-SKU-XYZ"
    resp = client.post("/transform", json={"order": order})
    assert resp.status_code == 422
    data = resp.json()
    assert "Part not found for SKU" in data["detail"]


def test_transform_ignores_client_config_in_prod(monkeypatch):
    order = load_order()
    # Force prod environment & set fixed config path env
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv(
        "MONITOR_WOO_CONFIG", str(ROOT / "config" / "example.json")
    )
    # Provide a bogus path override; should be ignored in prod
    resp = client.post(
        "/transform",
        json={
            "order": order,
            "config_path": "config/does_not_exist.json",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    # came from real config
    assert body["payload"]["CustomerId"] == 1132669047463242814


def test_admin_reload_clears_cache(monkeypatch):
    order = load_order()
    monkeypatch.setenv("APP_ENV", "dev")
    # Prime cache
    resp1 = client.post("/transform", json={"order": order})
    assert resp1.status_code == 200
    # Set admin token and call reload
    monkeypatch.setenv("MONITOR_WOO_ADMIN_TOKEN", "secret123")
    r = client.post(
        "/admin/reload-config", headers={"X-Admin-Token": "secret123"}
    )
    assert r.status_code == 200
    assert r.json()["status"] == "reloaded"
    # Ensure subsequent transform still works (cache rebuilt)
    resp2 = client.post("/transform", json={"order": order})
    assert resp2.status_code == 200


def test_admin_reload_requires_token(monkeypatch):
    monkeypatch.setenv("MONITOR_WOO_ADMIN_TOKEN", "sekret")
    r = client.post("/admin/reload-config")
    assert r.status_code == 403


def test_prod_missing_part_error(monkeypatch, tmp_path):
    """Prod + empty skuPartMap => 422 missing part."""
    cfg = json.loads(
        (ROOT / "config" / "example.json").read_text(encoding="utf-8")
    )
    cfg["skuPartMap"] = {}  # remove mapping
    prod_cfg = tmp_path / "prod_empty_map.json"
    prod_cfg.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("MONITOR_WOO_CONFIG", str(prod_cfg))
    order = load_order()
    resp = client.post("/transform", json={"order": order})
    assert resp.status_code == 422
    assert "Part not found for SKU" in resp.json()["detail"]


def test_prod_config_caching_and_reload(monkeypatch, tmp_path):
    """Prod config cache then reload refreshes mapping."""
    base = json.loads(
        (ROOT / "config" / "example.json").read_text(encoding="utf-8")
    )
    base["skuPartMap"] = {"1148951-V": 111111}
    prod_cfg = tmp_path / "prod_map.json"
    prod_cfg.write_text(json.dumps(base), encoding="utf-8")
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("MONITOR_WOO_CONFIG", str(prod_cfg))
    # Token for reload
    monkeypatch.setenv("MONITOR_WOO_ADMIN_TOKEN", "admintok")
    order = load_order()
    # First transform uses initial mapping
    r1 = client.post("/transform", json={"order": order})
    assert r1.status_code == 200
    assert r1.json()["payload"]["Rows"][0]["PartId"] == 111111
    # Modify file mapping; cached config should still serve old value
    updated = base
    updated["skuPartMap"]["1148951-V"] = 222222
    prod_cfg.write_text(json.dumps(updated), encoding="utf-8")
    r2 = client.post("/transform", json={"order": order})
    assert r2.status_code == 200
    assert r2.json()["payload"]["Rows"][0]["PartId"] == 111111  # still cached
    # Reload config
    rr = client.post(
        "/admin/reload-config", headers={"X-Admin-Token": "admintok"}
    )
    assert rr.status_code == 200
    r3 = client.post("/transform", json={"order": order})
    assert r3.status_code == 200
    assert r3.json()["payload"]["Rows"][0]["PartId"] == 222222
