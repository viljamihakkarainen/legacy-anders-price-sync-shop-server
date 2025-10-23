import json
from pathlib import Path

from monitor_woo import load_config, transform

if __name__ == "__main__":
    root = Path(__file__).parent.parent
    cfg = load_config(root / "config" / "example.json")
    order_path = root / "woocommerce-order-created.json"
    order = json.loads(order_path.read_text(encoding="utf-8"))
    result = transform(order, cfg)
    
    print("=== Transform Result ===")
    print("Payload (for CreateCustomerOrder):")
    print(json.dumps(result["payload"], indent=2))
    print()
    print("Post-creation updates (for SetPropertiesCustomerOrder):")
    print(json.dumps(result["post_creation_updates"], indent=2))
