import json

import httpx
import pytest

from monitor_woo import (  # type: ignore
    MonitorClient,
    MonitorClientError,
    MonitorClientRetryError,
    RetryConfig,
)


class SeqTransport(httpx.BaseTransport):
    """Sequence-based transport matching each outgoing request.

    Optionally inject session header on login responses when flag set in tuple.
    Each response spec: (status, json_body, add_session_header_bool)
    """

    def __init__(self, responses):
        self._responses = responses
        self.calls = 0
        self.paths = []

    def handle_request(self, request):  # type: ignore
        self.paths.append(request.url.path)
        idx = min(self.calls, len(self._responses) - 1)
        status, body, sess = self._responses[idx]
        self.calls += 1
        headers = {}
        if request.url.path.endswith("/login") and sess:
            headers["X-Monitor-SessionId"] = "S-ABC"
        content = json.dumps(body).encode()
        return httpx.Response(
            status_code=status,
            content=content,
            headers=headers,
            request=request,
        )


def make_client(seq):
    return MonitorClient(
        "https://api.example",
        company_number="42",
        username="u",
        password="p",
        transport=seq,
        retry=RetryConfig(attempts=2, initial_backoff=0.0, max_backoff=0.0),
        sleep_fn=lambda s: None,
    )


def test_login_failure():
    seq = SeqTransport([(401, {"err": "bad"}, False)])
    client = make_client(seq)
    with pytest.raises(MonitorClientError):
        client.create_customer_order({})


def test_login_missing_session_header():
    # 200 login but no session header -> error
    seq = SeqTransport([(200, {}, False)])
    client = make_client(seq)
    with pytest.raises(MonitorClientError):
        client.create_customer_order({})


def test_order_403_relogin_then_success():
    # login ok, first post 403 triggers relogin, second login ok, then success
    seq = SeqTransport([
        (200, {}, True),     # initial login
        (403, {"e": "denied"}, False),  # first order attempt
        (200, {}, True),     # relogin
        (200, {"ok": True}, False),  # success
    ])
    client = make_client(seq)
    resp = client.create_customer_order({"a": 1})
    assert resp["ok"] is True
    # Ensure we attempted login twice
    assert sum(1 for p in seq.paths if p.endswith('/login')) == 2


def test_order_501_no_retry():
    seq = SeqTransport([
        (200, {}, True),
        (501, {"err": "not impl"}, False),
    ])
    client = make_client(seq)
    with pytest.raises(MonitorClientError):
        client.create_customer_order({})
    # Only one order attempt expected (no retry on 501)
    assert seq.calls == 2


def test_list_parts_retry_exhaustion():
    # login then two failing 500 GETs -> retry error
    statuses = [
        (200, {}, True),  # login
        (500, {"err": 1}, False),
        (500, {"err": 2}, False),
    ]
    seq = SeqTransport(statuses)
    client = make_client(seq)
    with pytest.raises(MonitorClientRetryError):
        client.list_inventory_parts()


def test_find_customer_by_name_success():
    seq = SeqTransport([
        (200, {}, True),
        (200, [{"CustomerId": 777, "Name": "Acme"}], False),
    ])
    client = make_client(seq)
    cid = client.find_customer_by_name("Acme")
    assert cid == 777


def test_find_customer_by_name_not_found():
    seq = SeqTransport([
        (200, {}, True),
        (200, [], False),
    ])
    client = make_client(seq)
    assert client.find_customer_by_name("GhostCo") is None


def test_find_customer_by_name_error():
    seq = SeqTransport([
        (200, {}, True),
        (500, {"err": "x"}, False),
    ])
    client = make_client(seq)
    assert client.find_customer_by_name("ErrCo") is None


def test_create_customer_order_endpoint_none_explicit():
    import json as _json

    import httpx as _httpx

    captured_headers = []

    class CaptureTransport(_httpx.BaseTransport):  # type: ignore
        def __init__(self):
            self.calls = 0
            self.paths: list[str] = []

        def handle_request(self, request):  # type: ignore
            self.paths.append(request.url.path)
            # First call login -> respond 200 with session header
            if self.calls == 0:
                self.calls += 1
                return _httpx.Response(
                    200,
                    content=_json.dumps({}).encode(),
                    headers={"X-Monitor-SessionId": "S-XYZ"},
                    request=request,
                )
            # Second call create order
            captured_headers.append(dict(request.headers))
            self.calls += 1
            return _httpx.Response(
                200,
                content=_json.dumps({"ok": True}).encode(),
                request=request,
            )

    tr = CaptureTransport()
    client = MonitorClient(
        "https://api.example",
        company_number="42",
        username="u",
        password="p",
        transport=tr,
    )
    resp = client.create_customer_order(
        {"a": 1}, idempotency_key="IDEMP-1", endpoint=None
    )
    assert resp["ok"] is True
    # Assert default path used
    assert any(
        p.endswith("/fi/42/api/v1/Sales/CustomerOrders/Create")
        for p in tr.paths
    )
    # Assert header contains provided idempotency key (httpx lowercases)
    assert any(h.get("idempotency-key") == "IDEMP-1" for h in captured_headers)


def test_create_customer_order_network_error_retry_success():
    """Covers branch where _post_json raises httpx.HTTPError on first
    attempt."""
    import json as _json

    import httpx as _httpx

    from monitor_woo import RetryConfig

    class FlakyTransport(_httpx.BaseTransport):  # type: ignore
        def __init__(self):
            self.calls = 0
            self.paths: list[str] = []

        def handle_request(self, request):  # type: ignore
            self.paths.append(request.url.path)
            # Call 0: login success
            if self.calls == 0:
                self.calls += 1
                return _httpx.Response(
                    200,
                    content=_json.dumps({}).encode(),
                    headers={"X-Monitor-SessionId": "S-NET"},
                    request=request,
                )
            # Call 1: simulate network error
            if self.calls == 1:
                self.calls += 1
                raise _httpx.TransportError("network glitch")
            # Call 2: success response
            self.calls += 1
            return _httpx.Response(
                200,
                content=_json.dumps({"ok": True}).encode(),
                request=request,
            )

    tr = FlakyTransport()
    client = MonitorClient(
        "https://api.example",
        company_number="42",
        username="u",
        password="p",
        transport=tr,
        retry=RetryConfig(attempts=3, initial_backoff=0.0, max_backoff=0.0),
        sleep_fn=lambda s: None,
    )
    resp = client.create_customer_order({"x": 1})
    assert resp["ok"] is True
    # Expect three calls: login, failing POST, successful retry POST
    assert tr.calls == 3


def test_create_customer_order_with_custom_endpoint():
    import json as _json

    import httpx as _httpx

    class CustomEndpointTransport(_httpx.BaseTransport):  # type: ignore
        def __init__(self):
            self.calls = 0
            self.paths: list[str] = []

        def handle_request(self, request):  # type: ignore
            self.paths.append(request.url.path)
            # Login
            if self.calls == 0:
                self.calls += 1
                return _httpx.Response(
                    200,
                    content=_json.dumps({}).encode(),
                    headers={"X-Monitor-SessionId": "S-CUSTOM"},
                    request=request,
                )
            # Order create using custom endpoint (not the default)
            self.calls += 1
            return _httpx.Response(
                200,
                content=_json.dumps({"ok": True}).encode(),
                request=request,
            )

    tr = CustomEndpointTransport()
    client = MonitorClient(
        "https://api.example",
        company_number="42",
        username="u",
        password="p",
        transport=tr,
    )
    custom_ep = "/fi/42/api/v1/Sales/CustomerOrders/AltCreate"
    resp = client.create_customer_order({"a": 1}, endpoint=custom_ep)
    assert resp["ok"] is True
    # Ensure second path exactly matches custom endpoint (branch where
    # endpoint is not None)
    assert any(p == custom_ep for p in tr.paths)
