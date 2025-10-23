import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from monitor_woo.api import app

ROOT = Path(__file__).parent.parent


class DummyTransport(httpx.BaseTransport):
    def __init__(self, responses):
        self._responses = responses
        self.calls = 0

    def handle_request(self, request):  # type: ignore
        r = self._responses[min(self.calls, len(self._responses) - 1)]
        self.calls += 1
        status, json_body, headers = r
        content = json.dumps(json_body).encode()
        return httpx.Response(
            status_code=status,
            content=content,
            headers=headers,
            request=request,
        )


def _load_order():
    order_path = ROOT / "woocommerce-order-created.json"
    return json.loads(order_path.read_text(encoding="utf-8"))


def test_transform_autopost_success(monkeypatch):
    # Provide config with extension by writing temp file derived from example
    example = json.loads(
        (ROOT / "config" / "example.json").read_text(encoding="utf-8")
    )
    example.setdefault("extensions", {})["monitorClient"] = {
        "baseUrl": "https://api.example",
        "languageCode": "fi",
        "companyNumber": "42",
        "autoPost": True,
    }
    cfg_path = ROOT / "config" / "example_autopost.json"
    cfg_path.write_text(json.dumps(example), encoding="utf-8")

    # Prepare dummy transport: login ok (session header), order ok
    t = DummyTransport([
        (200, {"SessionId": "abc"}, {"X-Monitor-SessionId": "S1"}),
        (200, {"ok": True, "id": 99}, {}),
    ])

    # Patch MonitorClient to force custom transport
    from monitor_woo import MonitorClient

    real_init = MonitorClient.__init__

    def fake_init(self, *args, **kwargs):  # type: ignore
        kwargs["transport"] = t
        real_init(self, *args, **kwargs)

    monkeypatch.setenv("MONITOR_USERNAME", "u")
    monkeypatch.setenv("MONITOR_PASSWORD", "p")
    monkeypatch.setattr(MonitorClient, "__init__", fake_init)

    client = TestClient(app)
    order = _load_order()
    resp = client.post(
        "/transform",
        json={"order": order, "config_path": str(cfg_path)},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["payload"]["CustomerId"] == 1132669047463242814
    # 1 login + 1 PartId lookup + 1 order creation
    assert t.calls == 3


def test_transform_autopost_failure(monkeypatch):
    example = json.loads(
        (ROOT / "config" / "example.json").read_text(encoding="utf-8")
    )
    example.setdefault("extensions", {})["monitorClient"] = {
        "baseUrl": "https://api.example",
        "companyNumber": "42",  # missing language code -> default fi
        "autoPost": True,
    }
    cfg_path = ROOT / "config" / "example_autopost_fail.json"
    cfg_path.write_text(json.dumps(example), encoding="utf-8")

    # Login fails 401
    t = DummyTransport([
        (401, {"error": "bad"}, {}),
    ])

    from monitor_woo import MonitorClient

    real_init = MonitorClient.__init__

    def fake_init(self, *args, **kwargs):  # type: ignore
        kwargs["transport"] = t
        real_init(self, *args, **kwargs)

    monkeypatch.setenv("MONITOR_USERNAME", "u")
    monkeypatch.setenv("MONITOR_PASSWORD", "p")
    monkeypatch.setattr(MonitorClient, "__init__", fake_init)

    client = TestClient(app)
    order = _load_order()
    resp = client.post(
        "/transform",
        json={"order": order, "config_path": str(cfg_path)},
    )
    assert resp.status_code == 502
    assert "Monitor post failed" in resp.json()["detail"]
    # 1 failed login for PartId lookup + 1 failed login for order creation
    assert t.calls == 2
