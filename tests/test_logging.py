import json
import logging
from pathlib import Path

from monitor_woo import (  # type: ignore
    configure_logging,
    load_config,
    transform,
)

ROOT = Path(__file__).parent.parent


def test_logging_payload_event_and_masking(caplog):
    cfg = load_config(ROOT / "config" / "example.json")
    configure_logging(cfg.logging)
    order_path = ROOT / "woocommerce-order-created.json"
    order = json.loads(order_path.read_text(encoding="utf-8"))
    with caplog.at_level(logging.INFO):
        transform(order, cfg)
    # Expect the builtPayload event
    assert "transform.builtPayload" in caplog.text
    # Masking fields should not leak raw email
    masked_email_fragment = order["billing"]["email"][2:-2]
    combined = " ".join(r.message for r in caplog.records)
    assert masked_email_fragment not in combined
