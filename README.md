# Woo → Monitor ERP Integration

Python package that transforms a WooCommerce order JSON into a Monitor `CreateCustomerOrder` payload using a JSON Schema–validated configuration with embedded business rules.

## Key Features

* **Embedded Business Rules Engine**: Hardcoded business logic for customer groups, discount calculations, and payment terms
* **Dynamic PartId Lookup**: Real-time SKU to PartId mapping via Monitor ERP API
* **Two-Phase Order Creation**: CreateCustomerOrder + SetPropertiesCustomerOrder for complete Monitor ERP integration
* **Flexible Mapping**: Map WooCommerce data to Monitor ERP fields with configurable strategies
* **Order Number Strategy**: Defaults to WooCommerce `order_key` for uniqueness (configurable)
* **HTTP API**: FastAPI server for webhook integration with optional auto-posting to Monitor ERP
* **Comprehensive Testing**: 90%+ test coverage with integration tests

## Recent Updates

* **Embedded Business Rules (NEW)**: Implemented hardcoded business logic for "group": "S-ryhma", "discount_percent": "15", "pay_time": "30"
* **Dynamic PartId Lookup**: SKU to PartId mapping via Monitor ERP Inventory/Parts API with fallback to static config
* **Two-Phase API Integration**: CreateCustomerOrder followed by SetPropertiesCustomerOrder for payment terms and category
* **Row-Level Discounts**: Applied discount percentage to individual product rows instead of order-level
* **CategoryString Mapping**: Customer group assignment via SetPropertiesCustomerOrder API

## Structure
```
schemas/monitor-woo-config.schema.json   # JSON Schema for config validation
config/example.json                      # Example configuration file with business rules
src/monitor_woo/                         # Package source
	├─ __init__.py                         # Exports load_config, transform
	├─ config_loader.py                    # Loads & validates config, builds runtime object
	├─ transformer.py                      # Core transformation logic with business rules
	└─ api.py                             # FastAPI HTTP server
src/run_example.py                       # Demo runner printing Monitor payload
tests/                                   # Pytest tests (90%+ coverage)
woocommerce-order-created.json           # Sample Woo order input
BUSINESS_RULES.md                        # Documentation for business rules feature
SSH_TUNNEL_SETUP.md                      # SSH tunnel setup for Monitor ERP access
pyproject.toml                           # Packaging & dependency metadata
```

## Installation (Editable Dev Mode)
```bash
python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .venv\\Scripts\\Activate.ps1
pip install -e .[dev]
```

### Using pyenv / pyenv-win (Python 3.12.10) *without* pyenv-virtualenv
`.python-version` pins Python `3.12.10`. If `pyenv virtualenv` is unavailable, just select the version and create a standard venv:

```bash
# Install exact version (skip if already installed)
pyenv install 3.12.10

# Set local version for this project (writes .python-version)
pyenv local 3.12.10

# Create an in-repo virtual environment
python -m venv .venv

# Activate (choose the variant for your shell / OS)
source .venv/bin/activate            # macOS/Linux (bash/zsh)
# OR (Git Bash on Windows)
source .venv/Scripts/activate
# OR (PowerShell)
. .venv/ScriptS/Activate.ps1

# Verify
python -V                            # => Python 3.12.10
which python                         # Windows cmd/PowerShell: use 'where python'

# Install project (dev extras include pytest, ruff, fastapi, etc.)
pip install -e '.[dev]'
```

Windows (pyenv-win) notes:
* Ensure pyenv shims are first on PATH; open a new shell after installation.
* Use `where python` instead of `which python` in cmd/PowerShell.
* Quote extras if the shell mis-parses brackets.

Deactivate: `deactivate` (venv) and optionally switch pyenv version elsewhere with `pyenv local --unset`.

If extras bracket syntax is mis-parsed by your shell (rare): quote it `pip install -e '.[dev]'`.

## Run Example
```bash
python src/run_example.py
```
Outputs the derived Monitor payload JSON.

## Run Tests
```bash
pytest
```

## Lint (Ruff)
```bash
ruff check .
```

## Run API Server (optional)
Install API extra (or dev extras already include it):
```bash
pip install -e .[api]
monitor-woo-api  # starts FastAPI on :8000
```
Test health:
```bash
curl http://localhost:8000/health
```
Transform:
```bash
curl -X POST http://localhost:8000/transform -H "Content-Type: application/json" \
	-d @woocommerce-order-created.json | jq .
```

## Business Rules

The system implements embedded business rules that inject hardcoded values during transformation:

**Embedded Values:**
- `"group": "S-ryhma"` → `CategoryString: "S-ryhma"` (via SetPropertiesCustomerOrder)
- `"discount_percent": "15"` → `Discount: 15.0` (applied to each product row)
- `"pay_time": "30"` → `PaymentTermId: 1132659465393197602` (via SetPropertiesCustomerOrder)

**API Integration:**
1. **CreateCustomerOrder**: Main order payload with product rows and embedded discounts
2. **SetPropertiesCustomerOrder**: Post-creation updates for PaymentTermId and CategoryString

**Example transformation result:**
```json
{
  "payload": {
    "CustomerId": 1132669047463242814,
    "OrderNumber": "wc_Fb5gE9l7XzgC",
    "Rows": [
      {
        "OrderRowType": 1,
        "PartDescription": "Product Name",
        "OrderedQuantity": 1,
        "Price": 1000.0,
        "PartId": 987654,
        "Discount": 15.0
      }
    ]
  },
  "post_creation_updates": {
    "PaymentTermId": 1132659465393197602,
    "CategoryString": "S-ryhma"
  }
}
```

### Dynamic PartId Lookup

The system performs real-time SKU to PartId mapping:
1. **Primary**: Dynamic lookup via Monitor ERP API (`/api/v1/Inventory/Parts?$filter=PartNumber eq '{sku}'`)
2. **Fallback**: Static mapping from `config.skuPartMap`
3. **Error Handling**: Configurable behavior on missing parts (`error` or `skip`)

**Configuration:**
```json
{
  "extensions": {
    "monitorClient": {
      "dynamicSkuLookup": true,
      "baseUrl": "https://monitor.example/api"
    }
  },
  "skuPartMap": {
    "1148951-V": 987654
  },
  "errorHandling": {
    "onMissingPart": "error"
  }
}
```

### API Documentation (Swagger / OpenAPI)

When the server is running you automatically get interactive documentation:

* Swagger UI: http://localhost:8000/docs
* ReDoc: http://localhost:8000/redoc
* OpenAPI schema (JSON): http://localhost:8000/openapi.json

#### Transform Endpoint
`POST /transform` accepts a JSON body:

```jsonc
{
	"order": { /* Raw WooCommerce order object */ },
	"config_path": "config/example.json" // DEV only; ignored when APP_ENV=prod
}
```

Response (200):

```jsonc
{
	"payload": { /* Monitor ERP CustomerOrder payload */ },
	"config_version": "2025-08-29"
}
```

Error Responses:
* 400 – Config load failed (bad path / invalid file).
* 422 – Transformation error (input incompatible with config).
* 502 – Auto-post to Monitor failed (only when autoPost enabled).

Notes:
* Large order bodies are not echoed back in logs (volume control & privacy).
* Idempotency key: `woo-<order id|number>` when auto-post enabled.
* Health probe: `GET /health` returns `{ "status": "ok" }`.
* Admin reload: `POST /admin/reload-config` (no body). If env var `MONITOR_WOO_ADMIN_TOKEN` is set,
  include header `X-Admin-Token: <value>`.

You can download the OpenAPI JSON and feed it to tooling (e.g. `datamodel-codegen`, Postman import, or client generation with `openapi-generator`).

### Optional Auto‑Post to Monitor ERP

You can have the `/transform` endpoint automatically POST the generated
payload to Monitor ERP. Enable this by adding an `extensions.monitorClient`
block to your config and setting environment variables for credentials.

Config snippet (add inside your JSON root object):
```jsonc
"extensions": {
	"monitorClient": {
		"baseUrl": "https://monitor.example",      // API base URL
		"languageCode": "fi",                      // Login language (default fi)
		"companyNumber": "42",                      // Company number path segment
		"forceRelogin": false,                       // Optional, default false
		"autoPost": true                             // Enable auto POST
	}
}
```

Set credentials before starting the API:
```bash
export MONITOR_USERNAME="user@example"   # Windows PowerShell: $Env:MONITOR_USERNAME="user@example"
export MONITOR_PASSWORD="s3cret"         # Windows PowerShell: $Env:MONITOR_PASSWORD="s3cret"
```

Behavior:
* On each transform request, if `autoPost` is true the service logs in
	(session authentication) and sends the payload to
	`/{languageCode}/{companyNumber}/api/v1/Sales/CustomerOrders/Create`.
* An idempotency key `woo-<order id|number>` is sent via `Idempotency-Key`.
* Failures raise HTTP 502 with a masked error message; transform still
	succeeds or fails independently.
* Client retries transient network / 5xx errors (excluding 501/505) with
	exponential backoff; one automatic re-login on an initial 403.

Direct programmatic use of the client:
```python
from monitor_woo import MonitorClient

mc = MonitorClient(
		"https://monitor.example",
		language_code="fi",  # default can be omitted
		company_number="42",
		username="user",
		password="pass",
)
resp = mc.create_customer_order(payload, idempotency_key="woo-123")
```

## Deployment Options

Choose ONE of the following deployment methods. The recommended delivery artifact is a Docker container.

### Option A: Docker Container (Recommended)

### Build Image
```bash
docker build -t monitor-woo-api .
```

### Run Container (standalone)
```bash
docker run --rm -p 8000:8000 \
	-e MONITOR_USERNAME=user -e MONITOR_PASSWORD=pass \
	monitor-woo-api
```

### docker-compose
`docker-compose.yml` provided:
```bash
docker compose up --build
```

#### Production compose example
Minimal hardened example (`docker-compose.prod.yml`):

```yaml
version: '3.9'
services:
	monitor-woo-api:
		image: your-registry/monitor-woo-api:1.0.0
		container_name: monitor-woo-api
		environment:
			APP_ENV: prod
			MONITOR_WOO_CONFIG: /app/config/prod.json
			MONITOR_WOO_ADMIN_TOKEN: ${MONITOR_WOO_ADMIN_TOKEN}
			MONITOR_USERNAME: ${MONITOR_USERNAME}
			MONITOR_PASSWORD: ${MONITOR_PASSWORD}
			HOST: 0.0.0.0
			PORT: 8000
		ports:
			- "8000:8000"
		volumes:
			- ./config/prod.json:/app/config/prod.json:ro
			# Optional: mount a directory if you rotate configs
			# - ./config/:/app/config:ro
		restart: unless-stopped
		healthcheck:
			test: ["CMD", "python", "-c", "import json,urllib.request,sys;\ntry:\n r=urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=3); data=json.loads(r.read().decode()); sys.exit(0 if data.get('status')=='ok' else 1)\nexcept Exception: sys.exit(1)"]
			interval: 30s
			timeout: 5s
			retries: 3
			start_period: 15s
```

Run:
```bash
docker compose -f docker-compose.prod.yml up -d
```

Rotate config (hot reload):
```bash
cp new_config.json config/prod.json && curl -X POST -H "X-Admin-Token: $MONITOR_WOO_ADMIN_TOKEN" http://localhost:8000/admin/reload-config
```

Set secrets (Linux example):
```bash
export MONITOR_USERNAME=api_user
export MONITOR_PASSWORD='superSecret!'
export MONITOR_WOO_ADMIN_TOKEN='rotateMe'
docker compose -f docker-compose.prod.yml up -d
```

### Multi-Stage / Slimming (Optional)
Current Dockerfile already uses python:3.12-slim. For even smaller images you can:
1. Build wheels in a builder stage.
2. Copy site-packages + entrypoints only to a distroless or slim runtime.

### Health Check
Dockerfile includes a `HEALTHCHECK` hitting `/health`; container status becomes `healthy` once available.

### Environment Variables
Provide `MONITOR_USERNAME` and `MONITOR_PASSWORD` at runtime; config file mounted if you customize (`/app/config`).

Optional:
* `PORT` (default 8000) – container listen port.
* `HOST` (default 0.0.0.0) – bind address.
* `APP_ENV` (dev|prod, default dev) – when `prod`, request `config_path` is ignored; service uses
	`MONITOR_WOO_CONFIG` or falls back to bundled example.
* `MONITOR_WOO_CONFIG` – absolute path to config file (overrides default example path).
* `MONITOR_WOO_ADMIN_TOKEN` – protects `/admin/reload-config` if set.
* `dynamicSkuLookup` (config flag under extensions.monitorClient) – enable on‑the‑fly SKU→Part mapping (see below).
* `dynamicCustomerLookup` (config flag) – enable on‑the‑fly billing.company → CustomerId mapping (see below).

Volume example (mount custom config directory):
```bash
docker run -v $(pwd)/config:/app/config:ro -p 8000:8000 \
	-e MONITOR_USERNAME=user -e MONITOR_PASSWORD=pass monitor-woo-api
```

### Option B: Direct Host Install via systemd (No Docker)

Use this only if containers are not allowed. Installs into a virtualenv and manages the service with systemd.

1. Install
```bash
sudo apt update && sudo apt install -y python3.12-venv curl
sudo mkdir -p /opt/monitor-woo && sudo chown "$USER" /opt/monitor-woo
python3 -m venv /opt/monitor-woo/venv
/opt/monitor-woo/venv/bin/pip install --upgrade pip
/opt/monitor-woo/venv/bin/pip install '.[api]'
```
2. Environment file: `/etc/monitor-woo.env`
```
MONITOR_USERNAME=your_user
MONITOR_PASSWORD=your_pass
PYTHONUNBUFFERED=1
```
```bash
sudo chmod 600 /etc/monitor-woo.env
```
3. Service unit: `/etc/systemd/system/monitor-woo.service`
```
[Unit]
Description=Monitor Woo → ERP API
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/monitor-woo
EnvironmentFile=/etc/monitor-woo.env
ExecStart=/opt/monitor-woo/venv/bin/monitor-woo-api
Restart=always
RestartSec=5
TimeoutStopSec=15
NoNewPrivileges=yes
ProtectSystem=full
ProtectHome=true
PrivateTmp=yes
LimitNOFILE=4096

[Install]
WantedBy=multi-user.target
```
4. (Optional) Health check timer
```
Script: /usr/local/bin/monitor-woo-healthcheck.sh
#!/usr/bin/env bash
set -euo pipefail
if ! curl -fsS --max-time 2 http://127.0.0.1:8000/health >/dev/null; then
	systemctl restart monitor-woo.service
fi
```
Timer unit (create service + timer like earlier version if desired) or use systemd watchdog.

5. Enable & start
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now monitor-woo.service
```
Update:
```bash
sudo systemctl stop monitor-woo
cd /opt/monitor-woo && git pull && /opt/monitor-woo/venv/bin/pip install -e '.[api]'
sudo systemctl start monitor-woo
```

## Using in Your Code
```python
from monitor_woo import load_config, transform
cfg = load_config("config/example.json")
order = {...}  # Woo order JSON dict
payload = transform(order, cfg)
```

## Configuration
`config/example.json` must conform to `schemas/monitor-woo-config.schema.json`. Add your mappings (customers, SKU→Part, shipping rules) there; reload service to apply changes.

Production template: see `config/prod.example.json` – copy to `config/prod.json`, adjust IDs & mappings, then run container with:
```
APP_ENV=prod MONITOR_WOO_CONFIG=/app/config/prod.json
```
and (optionally) `MONITOR_WOO_ADMIN_TOKEN` for securing `/admin/reload-config`.

### Order Number Strategy
Field: `orderNumberStrategy` (enum)

Options:
* `useWooOrderKey` (default) – uses Woo `order_key` (globally unique GUID-like string).
* `useWooNumber` – legacy numeric order `number` from Woo (may collide if stores merge / numbers reset).
* `auto` – omit `OrderNumber` (Monitor will assign / handle).
* `prefixWoo` – `orderNumberPrefix + number` (set `orderNumberPrefix`).
* `suffixWoo` – `number + orderNumberSuffix` (set `orderNumberSuffix`).

Rationale for new default: `order_key` is guaranteed unique and immutable; numeric order numbers can be user‑edited or reset in some workflows.

### Dynamic SKU Lookup (Optional)

If you set in `config.json`:
```jsonc
"extensions": {
	"monitorClient": {
		"dynamicSkuLookup": true,
		"baseUrl": "https://monitor.example/api",
		"companyNumber": "42"
	}
}
```
then any SKU appearing in an order line that is **not** present in `skuPartMap` will trigger a best‑effort lookup via the Monitor API:

1. Attempt direct fetch treating the Woo SKU as a Monitor part number.
2. (Future enhancement could add a list query / broader search.)

Successful lookups are merged into an in‑memory augmented mapping for that request only (they are not persisted back to disk). Numeric part numbers returned as strings are coerced to integers for consistency with static mappings.

If lookup finds nothing, the usual `errorHandling.onMissingPart` policy applies (e.g. `error` produces HTTP 422 in the API). In production you typically keep `onMissingPart: "error"` so missing SKUs fail fast.

Disable by leaving `dynamicSkuLookup` absent or `false` (default in the example config). This keeps unit tests deterministic and avoids external API calls.

### /config Debug Endpoint

`GET /config` returns a summarized, safe view of the currently loaded configuration (counts of maps, selected strategy flags, version, etc.) without exposing full customer or SKU mappings. Use it to confirm which file & strategy are active in a running container. In `prod` it still respects `MONITOR_WOO_CONFIG`; after you edit a config file, call `/admin/reload-config` (with token if configured) to refresh before re-checking `/config`.

### Local Testing Shortcut (No Mappings Simulation)

To quickly simulate a production request with *no* customer or SKU mappings (and force 422 errors) **without** preparing a special config file, set:

```bash
MONITOR_WOO_STRICT_EMPTY_MAPS=1 uvicorn monitor_woo.api:app --host 0.0.0.0 --port 8000
```

This wraps the loaded config in-memory, replacing `customers` and `skuPartMap` with empty dicts and ensuring `onMissingCustomer` / `onMissingPart` default to `error`. Unset the variable (or set to any other value) to restore normal behavior. Intended only for local/dev diagnostics; it has no effect on persisted files.

### Dynamic Customer Lookup (Optional)

Similar to dynamic SKU mapping, you can resolve unknown `billing.company` values to a Monitor CustomerId at request time. Enable with:

```jsonc
"extensions": {
	"monitorClient": {
		"dynamicCustomerLookup": true,
		"baseUrl": "https://monitor.example/api",
		"companyNumber": "42"
	}
}
```

Behavior:
1. If the lower‑cased `billing.company` is already in `customers`, normal logic applies.
2. Otherwise (and only when `dynamicCustomerLookup` is true) the service queries the Monitor Customers endpoint attempting an exact `Name` match (chosen because it holds the full company name per API docs).
3. On a match, the mapping is added in-memory for that request; subsequent selection uses the resolved CustomerId.
4. If still not found, normal `errorHandling.onMissingCustomer` policy applies (e.g. `error` raises 422 / ValueError, `useDefault` falls back to the first configured customer ID).

Notes:
* Mappings discovered dynamically are not written back to disk; restart or config reload will not persist them.
* This keeps existing test fixtures deterministic (feature disabled by default in `config/example.json`).
* Extend the lookup later (e.g. partial / case-insensitive contains searches) by enhancing `MonitorClient.find_customer_by_name`.
* For safety, keep `onMissingCustomer: "error"` in production if you prefer fail‑fast semantics when an unexpected company appears.

## Testing Against Internal Monitor ERP Servers

For testing against internal Monitor ERP test servers that are not publicly accessible, see **[SSH_TUNNEL_SETUP.md](SSH_TUNNEL_SETUP.md)** for detailed instructions on setting up SSH tunnels through development servers.

Quick example:
```bash
# Create tunnel to Monitor ERP test server
ssh -L 8080:80.95.130.234:8001 dev@89.116.23.241

# Update config to use tunneled endpoint
# "baseUrl": "http://localhost:8080"
```

## Roadmap / Next Steps
- Regex / advanced patterns in warehouse rules (e.g. methodTitleRegex).
- Enhanced logging: correlation/request IDs across API & client.
- Additional tests: remaining client failure / retry branches, edge error paths.
- Bitbucket Pipelines already runs Ruff + Pytest (see `bitbucket-pipelines.yml`).
- Optional MFA handling for Monitor login (currently not implemented).

## Disclaimer
Adapt row field names once full Monitor AddRow schema usage is confirmed in CreateCustomerOrder context.
