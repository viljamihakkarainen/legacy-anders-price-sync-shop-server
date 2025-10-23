
import httpx
import pytest

from monitor_woo.client import MonitorClient, MonitorClientError, RetryConfig

BASE_URL = "https://example.invalid"
LANG = "fi"
COMPANY = "42"


def make_client(responder):
    transport = httpx.MockTransport(responder)
    return MonitorClient(
        BASE_URL,
        language_code=LANG,
        company_number=COMPANY,
        username="u",
        password="p",
        transport=transport,
        retry=RetryConfig(attempts=2, initial_backoff=0.01, max_backoff=0.02),
        sleep_fn=lambda s: None,
    )


def build_path(suffix: str) -> str:
    return f"/{LANG}/{COMPANY}{suffix}"


# ---------------- list_inventory_parts variants -----------------

def test_list_inventory_parts_raw_list():
    parts = [{"PartNo": "SKU-1"}, {"PartNo": "SKU-2"}]

    def responder(request: httpx.Request) -> httpx.Response:  # noqa: D401
        if request.url.path.endswith("/login"):
            return httpx.Response(
                200, json={}, headers={"X-Monitor-SessionId": "sess"}
            )
        if request.url.path == build_path("/api/v1/Inventory/Parts"):
            return httpx.Response(200, json=parts)
        raise AssertionError("Unexpected path" + request.url.path)

    client = make_client(responder)
    got = client.list_inventory_parts()
    assert {p["PartNo"] for p in got} == {"SKU-1", "SKU-2"}


def test_list_inventory_parts_items_dict():
    parts = [{"PartNo": "SKU-A"}]

    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/login"):
            return httpx.Response(
                200, json={}, headers={"X-Monitor-SessionId": "sess"}
            )
        if request.url.path == build_path("/api/v1/Inventory/Parts"):
            return httpx.Response(200, json={"Items": parts})
        raise AssertionError("Unexpected path" + request.url.path)

    client = make_client(responder)
    got = client.list_inventory_parts()
    assert got[0]["PartNo"] == "SKU-A"


def test_list_inventory_parts_single_object_fallback():
    part = {"PartNo": "SINGLE"}

    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/login"):
            return httpx.Response(
                200, json={}, headers={"X-Monitor-SessionId": "sess"}
            )
        if request.url.path == build_path("/api/v1/Inventory/Parts"):
            return httpx.Response(200, json=part)
        raise AssertionError("Unexpected path" + request.url.path)

    client = make_client(responder)
    got = client.list_inventory_parts()
    assert got[0]["PartNo"] == "SINGLE"


# ---------------- get_inventory_part & cache -----------------

def test_get_inventory_part_ok_and_cache_refresh():
    part_list = [{"PartNo": "SKU-X"}, {"PartNo": "SKU-Y"}]

    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/login"):
            return httpx.Response(
                200, json={}, headers={"X-Monitor-SessionId": "sess"}
            )
        if request.url.path == build_path("/api/v1/Inventory/Parts"):
            return httpx.Response(200, json=part_list)
        if request.url.path == build_path("/api/v1/Inventory/Parts/SKU-X"):
            return httpx.Response(200, json=part_list[0])
        raise AssertionError("Unexpected path" + request.url.path)

    client = make_client(responder)
    # Refresh cache
    count = client.refresh_part_cache()
    assert count == 2
    # Find existing via cache
    assert client.find_part_by_sku("SKU-X") == "SKU-X"
    # Single fetch path (simulate removal then fetch)
    client._part_cache.pop("SKU-X")
    assert client.find_part_by_sku(
        "SKU-X", attempt_single_fetch=True
    ) == "SKU-X"


def test_find_part_by_sku_refresh_flag():
    # First list returns empty so refresh then list again returns value.
    calls = {"list_calls": 0}

    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/login"):
            return httpx.Response(
                200, json={}, headers={"X-Monitor-SessionId": "sess"}
            )
        if request.url.path == build_path("/api/v1/Inventory/Parts"):
            calls["list_calls"] += 1
            if calls["list_calls"] == 1:
                return httpx.Response(200, json=[])  # empty first
            return httpx.Response(200, json=[{"PartNo": "LATER"}])
        if request.url.path.endswith("/Inventory/Parts/LATER"):
            return httpx.Response(200, json={"PartNo": "LATER"})
        raise AssertionError("Unexpected path" + request.url.path)

    client = make_client(responder)
    # Not in cache yet; with refresh should populate second attempt
    assert client.find_part_by_sku("LATER", refresh=True) == "LATER"
    # Implementation performs one list (refresh) then single fetch,
    # so only 1 list call
    assert calls["list_calls"] == 1
    # Subsequent lookup uses cache
    assert client.find_part_by_sku("LATER") == "LATER"


def test_find_part_by_sku_single_fetch_only():
    # list endpoint returns empty; direct single fetch succeeds
    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/login"):
            return httpx.Response(
                200, json={}, headers={"X-Monitor-SessionId": "sess"}
            )
        if request.url.path == build_path("/api/v1/Inventory/Parts"):
            return httpx.Response(200, json=[])  # list empty
        if request.url.path.endswith("/Inventory/Parts/DIRECT"):
            return httpx.Response(200, json={"PartNo": "DIRECT"})
        raise AssertionError("Unexpected path" + request.url.path)

    client = make_client(responder)
    assert (
        client.find_part_by_sku(
            "DIRECT", refresh=False, attempt_single_fetch=True
        )
        == "DIRECT"
    )


def test_find_part_by_sku_not_found():
    # list empty and single fetch 404
    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/login"):
            return httpx.Response(
                200, json={}, headers={"X-Monitor-SessionId": "sess"}
            )
        if request.url.path == build_path("/api/v1/Inventory/Parts"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/Inventory/Parts/MISSING"):
            return httpx.Response(404, json={"error": "not found"})
        raise AssertionError("Unexpected path" + request.url.path)

    client = make_client(responder)
    assert (
        client.find_part_by_sku(
            "MISSING", refresh=False, attempt_single_fetch=True
        )
        is None
    )


def test_get_inventory_part_error():
    # direct single fetch error path
    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/login"):
            return httpx.Response(
                200, json={}, headers={"X-Monitor-SessionId": "sess"}
            )
        if request.url.path.endswith("/Inventory/Parts/BAD"):
            return httpx.Response(500, json={"error": "boom"})
        raise AssertionError("Unexpected path" + request.url.path)

    client = make_client(responder)
    with pytest.raises(MonitorClientError):
        client.get_inventory_part("BAD")
