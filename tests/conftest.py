import pytest


@pytest.fixture(autouse=True)
def clear_strict_empty_maps(monkeypatch):
    """Ensure test suite is not affected by local dev override flag.

    The env var MONITOR_WOO_STRICT_EMPTY_MAPS is a manual local diagnostic
    shortcut. We always clear it in tests so expected mappings from
    example config remain intact.
    """
    monkeypatch.delenv("MONITOR_WOO_STRICT_EMPTY_MAPS", raising=False)
