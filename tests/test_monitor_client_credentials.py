from monitor_woo import api


def test_monitor_client_standard_env_vars(monkeypatch):
    """Test credential resolution from standard environment variables."""
    monkeypatch.setenv("MONITOR_USERNAME", "test-user")
    monkeypatch.setenv("MONITOR_PASSWORD", "test-pass")
    ext = {
        "baseUrl": "https://api.example",
        "companyNumber": "42",
    }
    api._monitor_client_cache.clear()
    client = api._get_monitor_client(ext)
    assert client is not None


def test_monitor_client_missing_env_values(monkeypatch):
    """Test error when standard env vars are not set."""
    # Ensure env vars don't exist
    monkeypatch.delenv("MONITOR_USERNAME", raising=False)
    monkeypatch.delenv("MONITOR_PASSWORD", raising=False)
    ext = {
        "baseUrl": "https://api.example",
        "companyNumber": "42",
    }
    api._monitor_client_cache.clear()
    try:
        api._get_monitor_client(ext)
        raised = False
    except Exception as e:
        raised = True
        assert "Missing Monitor credentials" in str(e)
        assert "MONITOR_USERNAME" in str(e)
        assert "MONITOR_PASSWORD" in str(e)
    assert raised
