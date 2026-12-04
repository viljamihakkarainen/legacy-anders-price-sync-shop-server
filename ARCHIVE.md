# Archive: Anders' price sync (shop server version)

Read-only archive. Do not develop here; new work happens in `monitor-integration`.

- **What:** The older WooCommerce ↔ Monitor ERP integration, copied from the shop's Hostinger server (`/home/apiuser/ERP-WooC-API`) on 4 Dec 2026. Only its nightly price sync (`/update_balances`, cron 02:00 UTC) was in production use; orders ran on the Google Cloud version.
- **History:** Full git history from `github.com/Vilunki15/ERP-WooC-API` (remote `vilunki15`), all its branches included. Project uploaded by Ville Tanska; later changes by Aslan Venejoki.
- **Last commit here:** the production server's uncommitted state, added by us: the stock-status update commented out in `src/monitor_woo/api.py` (edited on the server 22 Apr 2026) and `config/production_config/prod.json`.
- **Not included:** `.env` (credentials) and `balances.json` (a data snapshot). The `/opt/wooc-erp-api` and `/home/testapi` copies on the server are older or test copies and were not archived.
- **Known issues:** no new login after a 401 (sync failed most nights), see the migration document.
