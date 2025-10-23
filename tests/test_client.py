import json
from pathlib import Path

import httpx
import pytest

from monitor_woo import (
    MonitorClient,
    MonitorClientError,
    MonitorClientRetryError,
)

ROOT = Path(__file__).parent.parent


class DummyTransport(httpx.BaseTransport):
    """Transport that returns a sequence of responses.

    First request should be login; we attach session header when status=200
    for the login path.
    """

    def __init__(self, responses):
        self._responses = responses
        self.calls = 0
        self.request_paths = []

    def handle_request(self, request):  # type: ignore
        self.request_paths.append(request.url.path)
        r = self._responses[min(self.calls, len(self._responses) - 1)]
        self.calls += 1
        status, json_body = r
        headers = {}
        # If this is a login call, include session header
        if request.url.path.endswith("/login") and status == 200:
            headers["X-Monitor-SessionId"] = "SESSION-123"
        content = json.dumps(json_body).encode()
        return httpx.Response(
            status_code=status,
            content=content,
            headers=headers,
            request=request,
        )


def test_create_customer_order_success():
    # (login 200), (order 200)
    t = DummyTransport([
        (200, {"SessionId": "abc", "MfaToken": None}),
        (200, {"ok": True, "id": 1}),
    ])
    client = MonitorClient(
        "https://api.example",
        # language_code default 'fi'
        company_number="42",
        username="u",
        password="p",
        transport=t,
    )
    resp = client.create_customer_order({"foo": "bar"})
    assert resp["ok"] is True
    # Validate path formation matches spec
    assert any(
        p.endswith("/fi/42/api/v1/Sales/CustomerOrders/Create")
        for p in t.request_paths
    )


def test_create_customer_order_retry_then_success():
    # login ok, first order attempt 500, second 200
    t = DummyTransport([
        (200, {"SessionId": "abc", "MfaToken": None}),
        (500, {"error": "boom"}),
        (200, {"ok": True}),
    ])
    from monitor_woo import RetryConfig

    client = MonitorClient(
        "https://api.example",
        company_number="42",
        username="u",
        password="p",
        transport=t,
        retry=RetryConfig(attempts=3, initial_backoff=0.0),
        sleep_fn=lambda s: None,
    )
    resp = client.create_customer_order({"foo": "bar"})
    assert resp["ok"] is True
    # 1 login + 2 order attempts = 3
    assert t.calls == 3


def test_create_customer_order_exhaust_retries():
    t = DummyTransport([
        (200, {"SessionId": "abc", "MfaToken": None}),
        (503, {"error": "x"}),
        (503, {"error": "x2"}),
    ])
    from monitor_woo import RetryConfig

    client = MonitorClient(
        "https://api.example",
        company_number="42",
        username="u",
        password="p",
        transport=t,
        retry=RetryConfig(attempts=2, initial_backoff=0.0),
        sleep_fn=lambda s: None,
    )
    with pytest.raises(MonitorClientRetryError):
        client.create_customer_order({})


def test_create_customer_order_client_error():
    t = DummyTransport([
        (200, {"SessionId": "abc", "MfaToken": None}),
        (404, {"error": "nf"}),
    ])
    client = MonitorClient(
        "https://api.example",
        company_number="42",
        username="u",
        password="p",
        transport=t,
    )
    with pytest.raises(MonitorClientError):
        client.create_customer_order({})
