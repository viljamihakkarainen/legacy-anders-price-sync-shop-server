import os
import sys
import types


def test_api_main_invokes_uvicorn(monkeypatch):
    # Prepare dummy uvicorn module capturing call arguments
    called = {}

    def fake_run(app_path, host=None, port=None, reload=None):  # type: ignore
        called["app_path"] = app_path
        called["host"] = host
        called["port"] = port
        called["reload"] = reload
        return True

    dummy = types.SimpleNamespace(run=fake_run)
    monkeypatch.setitem(sys.modules, "uvicorn", dummy)
    # Set environment values to ensure branches executed
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "8765")

    from monitor_woo import api  # import after monkeypatch

    api.main()  # should call fake_run without raising
    assert called["app_path"] == "monitor_woo.api:app"
    assert called["host"] == "127.0.0.1"
    assert called["port"] == 8765
    assert called["reload"] is False


def test_api_main_defaults(monkeypatch):
    """Call main() without HOST/PORT to cover default host/port branch."""
    import sys as _sys
    import types as _types

    # Ensure env vars absent
    for var in ("HOST", "PORT"):
        if var in os.environ:
            del os.environ[var]

    called = {}

    def fake_run(app_path, host=None, port=None, reload=None):  # type: ignore
        called["app_path"] = app_path
        called["host"] = host
        called["port"] = port
        called["reload"] = reload
        return True

    dummy = _types.SimpleNamespace(run=fake_run)
    monkeypatch.setitem(_sys.modules, "uvicorn", dummy)
    from monitor_woo import api as _api

    _api.main()
    assert called["host"] == "0.0.0.0"
    assert called["port"] == 8000
    assert called["reload"] is False
