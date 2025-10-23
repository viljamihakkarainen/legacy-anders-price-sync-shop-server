"""Logging setup utilities for the Monitor Woo integration.

Provides a JSON formatter and a configure_logging function that can be
invoked once a config is loaded. Sensitive fields can be masked before
logging using the helper mask_for_logging.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List

_configured = False
_lock = threading.Lock()


LOG_LEVEL_MAP = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warn": logging.WARNING,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:  # noqa: D401
        payload: Dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        # Include standard extras if present
        for attr in ("event", "order_id", "config_version"):
            if hasattr(record, attr):  # pragma: no branch - trivial
                payload[attr] = getattr(record, attr)
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(logging_cfg: Dict[str, Any] | None) -> None:
    """Configure root logging once based on config.logging section.

    Safe to call multiple times; only first call has effect.
    """
    global _configured
    if _configured:
        return
    with _lock:
        if _configured:  # double-checked locking
            return
        level_name = (logging_cfg or {}).get("level", "info").lower()
        level = LOG_LEVEL_MAP.get(level_name, logging.INFO)
        root = logging.getLogger()
        root.setLevel(level)
        # Avoid adding duplicate JsonFormatter handlers
        if not any(
            isinstance(h, logging.StreamHandler)
            and isinstance(getattr(h, "formatter", None), JsonFormatter)
            for h in root.handlers
        ):
            handler = logging.StreamHandler()
            handler.setFormatter(JsonFormatter())
            root.addHandler(handler)
        _configured = True


def _mask(value: str) -> str:
    if not value:
        return value
    return value[:2] + "***" + value[-2:]


def _apply_masking(doc: Dict[str, Any], masks: List[str]):
    for path in masks:
        parts = path.split('.')
        node: Any = doc
        for p in parts[:-1]:
            if isinstance(node, dict):
                node = node.get(p)
            else:
                node = None
                break
        if node and isinstance(node, dict) and parts[-1] in node:
            val = node[parts[-1]]
            if isinstance(val, str):
                node[parts[-1]] = _mask(val)


def mask_for_logging(
    order: Dict[str, Any], logging_cfg: Dict[str, Any] | None
) -> Dict[str, Any]:
    """Return shallow-copied order with sensitive fields masked for logs."""
    if not logging_cfg:
        return order
    masked = dict(order)
    masks = logging_cfg.get("maskFields", [])
    if masks:
        _apply_masking(masked, masks)
    return masked


__all__ = ["configure_logging", "mask_for_logging"]
