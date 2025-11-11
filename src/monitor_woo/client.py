"""HTTP client for posting orders to Monitor API (session auth).

Workflow:
    * Login: POST /{languageCode}/{companyNumber}/login (Username, Password).
    * Read X-Monitor-SessionId header; send it on later requests.
    * Retry transient network / 5xx errors with backoff.
    * Idempotency key header support.

Simplifications:
    * MFA not implemented (raises if MfaToken present).
    * No automatic silent session refresh beyond simple 403 re-login attempt.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional


logger = logging.getLogger(__name__)

try:  # pragma: no cover - import guard
    import httpx
except ImportError as e:  # pragma: no cover
    raise RuntimeError(
        "httpx required. Install with pip or the 'client' extra."
    ) from e


class MonitorClientError(Exception):
    """Base client error."""


class MonitorClientRetryError(MonitorClientError):
    """Raised when all retry attempts fail."""


@dataclass(frozen=True)
class RetryConfig:
    attempts: int = 3
    initial_backoff: float = 0.5  # seconds
    max_backoff: float = 5.0
    multiplier: float = 2.0


class MonitorClient:
    def __init__(
        self,
        base_url: str,
        *,
        language_code: str = "fi",
        company_number: str,
        username: str,
        password: str,
        force_relogin: bool = False,
        timeout: float = 10.0,
        retry: RetryConfig | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        """Initialize the Monitor client.

        language_code default set to 'fi'; pass another code to override.
        """
        # Base settings
        self._base_url = base_url.rstrip('/')
        self._timeout = timeout
        # Auth params
        self._language = language_code or "fi"
        self._company = company_number
        self._username = username
        self._password = password
        self._force_relogin = force_relogin
        # Retry / infra
        self._retry = retry or RetryConfig()
        self._sleep = sleep_fn
        self._client = httpx.Client(
            base_url=self._base_url,
            timeout=self._timeout,
            transport=transport,
            verify=False,
        )
        self._session_id: Optional[str] = None
        # Cache for inventory parts keyed by PartNumber (or chosen key field)
        self._part_cache: dict[str, Dict[str, Any]] = {}

    def close(self) -> None:
        self._client.close()

    def _headers(
        self, extra: Optional[Dict[str, str]] = None, *, session: bool = True
    ) -> Dict[str, str]:
        h: Dict[str, str] = {"Content-Type": "application/json"}
        if session and self._session_id:
            h["X-Monitor-SessionId"] = self._session_id
        if extra:
            h.update(extra)
        return h

    def _login(self) -> None:
        """Authenticate and store session id."""
        body = {
            "Username": self._username,
            "Password": self._password,
            "ForceRelogin": self._force_relogin,
        }
        path = f"/{self._language}/{self._company}/login"
        resp = self._client.post(
            path, json=body, headers=self._headers(session=False)
        )
        if resp.status_code != 200:
            raise MonitorClientError(
                f"Login failed {resp.status_code}: {resp.text[:120]}"
            )
        # MFA handling (not implemented)
        try:
            data = resp.json()
        except ValueError:  # pragma: no cover - unlikely
            data = {}
        if data.get("MfaToken"):
            raise MonitorClientError(
                "MFA required but not implemented"
            )
        sess = resp.headers.get("X-Monitor-SessionId")
        if not sess:
            raise MonitorClientError(
                "Missing X-Monitor-SessionId in login response"
            )
        self._session_id = sess

    def _ensure_session(self) -> None:
        if not self._session_id:
            self._login()

    def create_customer_order(
        self,
        payload: Dict[str, Any],
        idempotency_key: Optional[str] = None,
        endpoint: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create a customer order via the documented command endpoint.

        Default endpoint when *endpoint* is None:
            /{languageCode}/{companyNumber}/api/v1/Sales/CustomerOrders/Create

        This matches the Monitor ERP API pattern described in
        https://api.monitor.se/api/Monitor.API.Sales.Commands.CustomerOrders.CreateCustomerOrder.html

        Retry policy:
          * Retries network errors & generic 5xx (except 501/505).
          * Immediate fail on 4xx.
        """
        self._ensure_session()
        if endpoint is None:
            endpoint = (
                f"/{self._language}/{self._company}/api/v1/"
                "Sales/CustomerOrders/Create"
            )
        idem = idempotency_key or str(uuid.uuid4())
        headers = self._headers({"Idempotency-Key": idem})
        resp = self._do_with_retries(endpoint, payload, headers)
        return self._parse_json(resp)

    def set_customer_order_properties(
        self,
        customer_order_id: int,
        properties: Dict[str, Any],
        endpoint: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Set properties on an existing customer order.

        Default endpoint when *endpoint* is None:
            /{languageCode}/{companyNumber}/api/v1/Sales/CustomerOrders/SetPropertiesCustomerOrder

        This matches the Monitor ERP API pattern described in
        https://api.monitor.se/api/Monitor.API.Sales.Commands.CustomerOrders.SetPropertiesCustomerOrder.html

        Args:
            customer_order_id: The CustomerOrderId (EntityId from create response)
            properties: Dictionary of properties to set (e.g., {"PaymentTermId": 123})
        """
        self._ensure_session()
        if endpoint is None:
            endpoint = (
                f"/{self._language}/{self._company}/api/v1/"
                "Sales/CustomerOrders/SetProperties"
            )

        payload = {
            "CustomerOrderId": customer_order_id,
            **properties
        }

        headers = self._headers()
        resp = self._do_with_retries(endpoint, payload, headers)
        return self._parse_json(resp)

    @staticmethod
    def _parse_json(resp: "httpx.Response") -> Dict[str, Any]:
        try:
            return resp.json()
        except ValueError as exc:  # pragma: no cover - unlikely
            raise MonitorClientError(
                f"Invalid JSON in response (status {resp.status_code})"
            ) from exc

    @staticmethod
    def _handle_response(resp: "httpx.Response") -> Exception | None:
        code = resp.status_code
        if 200 <= code < 300:
            return None
        if 400 <= code < 500:
            raise MonitorClientError(
                f"Request failed {code}: {resp.text[:200]}"
            )
        if code in (501, 505):
            raise MonitorClientError(
                f"Server responded {code}, not retrying"
            )
        return MonitorClientError(
            f"Transient server error {code}: {resp.text[:120]}"
        )

    def _post_json(
        self, endpoint: str, payload: Dict[str, Any], headers: Dict[str, str]
    ) -> "httpx.Response":
        return self._client.post(endpoint, json=payload, headers=headers)

    def _get(
        self,
        endpoint: str,
        headers: Dict[str, str],
        params: Optional[Dict[str, Any]] = None,
    ) -> "httpx.Response":
        return self._client.get(endpoint, headers=headers, params=params)

    def _single_attempt(
        self,
        endpoint: str,
        payload: Dict[str, Any],
        headers: Dict[str, str],
        attempt: int,
    ) -> tuple["httpx.Response" | None, Exception | None]:
        """Execute one POST attempt.

        Returns (response, error). If response is not None the call succeeded.
        If a 403 occurs on first attempt, a re-login is performed and the
        caller should retry (returns (None, None) on successful re-login).
        """
        try:
            resp = self._post_json(endpoint, payload, headers)
        except httpx.HTTPError as exc:
            return None, exc

        if resp.status_code == 403 and attempt == 0:
            # Refresh session once then let caller retry next loop iteration
            self._session_id = None
            try:
                self._login()
            except Exception as exc:  # pragma: no cover - rarely hit
                return None, exc
            return None, None

        err = self._handle_response(resp)
        if err is None:
            return resp, None
        return None, err

    def _do_with_retries(
        self, endpoint: str, payload: Dict[str, Any], headers: Dict[str, str]
    ) -> "httpx.Response":  # noqa: C901
        attempts = self._retry.attempts
        backoff = self._retry.initial_backoff
        last_exc: Exception | None = None
        for attempt in range(attempts):
            resp, err = self._single_attempt(
                endpoint, payload, headers, attempt
            )
            if resp is not None:
                return resp
            if err is not None:
                last_exc = err
            if attempt < attempts - 1:
                self._sleep(backoff)
                backoff = min(
                    backoff * self._retry.multiplier,
                    self._retry.max_backoff,
                )
        raise MonitorClientRetryError(
            f"Failed after {attempts} attempts: {last_exc}"
        )

    # ---------------- Inventory Parts (SKU mapping) -----------------
    def list_inventory_parts(
        self,
        *,
        filter_expr: Optional[str] = None,
        select: Optional[str] = None,
        top: Optional[int] = None,
        skip: Optional[int] = None,
        extra_params: Optional[Dict[str, Any]] = None,
    ) -> list[Dict[str, Any]]:
        """Fetch a list of inventory parts.

        This issues a GET to the presumed Monitor endpoint:
          /{language}/{company}/api/v1/Inventory/Parts

        NOTE: Path & parameter names follow observed Monitor patterns but may
        need adjustment if the upstream API differs (e.g. using $filter).

        Parameters:
          filter_expr: Optional server-side filter string (e.g.
            "startswith(PartNumber,'SKU')").
          select: Comma-separated property projection.
          top / skip: Basic paging controls.
          extra_params: Additional raw query parameters.
        Returns list of part dicts (accepts either a raw list or an object
        with 'Items' list key).
        """
        self._ensure_session()
        endpoint = (
            f"/{self._language}/{self._company}/api/v1/Inventory/Parts"
        )
        params: Dict[str, Any] = {}
        if filter_expr:
            # Use '$filter' for OData queries
            params["$filter"] = filter_expr
        if select:
            params["$select"] = select
        if top is not None:
            params["$top"] = top
        if skip is not None:
            params["$skip"] = skip
        if extra_params:
            params.update(extra_params)
        headers = self._headers()
        # Simple retry loop for GET (reuse post retry infra by adapting)
        return self._retry_get_json_list(endpoint, headers, params)

    def get_part_id_by_sku(self, sku: str) -> Optional[int]:
        """Get PartId by looking up SKU (PartNumber) in Monitor ERP.

        Args:
            sku: The SKU/PartNumber to look up

        Returns:
            PartId if found, None otherwise
        """
        try:
            filter_expr = f"PartNumber eq '{sku}'"
            parts = self.list_inventory_parts(
                filter_expr=filter_expr, select="Id"
            )
            if parts and len(parts) > 0:
                return parts[0].get("Id")
            return None
        except Exception as e:
            logger.warning(f"Failed to lookup PartId for SKU '{sku}': {e}")
            return None

    # ---------------- Internal helpers for GET with retries ---------
    def _parse_parts_payload(self, data: Any) -> list[Dict[str, Any]]:
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            items = data.get("Items") or data.get("items")
            if isinstance(items, list):
                return items
            return [data]
        return []

    def _retry_get_json_list(
        self, endpoint: str, headers: Dict[str, str], params: Dict[str, Any]
    ) -> list[Dict[str, Any]]:
        attempts = self._retry.attempts
        backoff = self._retry.initial_backoff
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                resp = self._get(endpoint, headers, params=params)
            except httpx.HTTPError as exc:
                last_exc = exc
                resp = None
            else:
                err = self._handle_response(resp)
                if err is None:
                    try:
                        data = resp.json()
                    except ValueError as exc:  # pragma: no cover
                        raise MonitorClientError(
                            "Invalid JSON in parts response"
                        ) from exc
                    return self._parse_parts_payload(data)
                last_exc = err
            if attempt < attempts - 1:
                self._sleep(backoff)
                backoff = min(
                    backoff * self._retry.multiplier, self._retry.max_backoff
                )
        raise MonitorClientRetryError(
            f"Failed to list parts after {attempts} attempts: {last_exc}"
        )

    def get_inventory_part(self, part_no: str) -> Dict[str, Any]:
        """Fetch a single inventory part by part number (no cache)."""
        self._ensure_session()
        endpoint = (
            f"/{self._language}/{self._company}/api/v1/Inventory/Parts/"
            f"{part_no}"
        )
        headers = self._headers()
        resp = self._client.get(endpoint, headers=headers)
        err = self._handle_response(resp)
        if err is not None:
            raise err
        try:
            return resp.json()
        except ValueError as exc:  # pragma: no cover
            raise MonitorClientError("Invalid JSON for single part") from exc

    def get_inventory_part_by_sku(self, sku: str) -> Dict[str, Any]:
        self._ensure_session()
        endpoint = (
            f"/{self._language}/{self._company}/api/v1/Inventory/Parts/?$filter="
            f"PartNumber eq '{sku}'"
        )
        headers = self._headers()
        resp = self._client.get(endpoint, headers=headers)
        err = self._handle_response(resp)
        if err is not None:
            raise err
        try:
            data = resp.json()
        except ValueError as exc:  # pragma: no cover
            raise MonitorClientError("Invalid JSON for part lookup") from exc
        parts = self._parse_parts_payload(data)
        if not parts:
            raise MonitorClientError(
                f"No part found with SKU '{sku}'"
            )
        if len(parts) > 1:
            raise MonitorClientError(
                f"Multiple parts found with SKU '{sku}'"
            )
        return parts[0]

    def refresh_part_cache(
        self, *, filter_expr: Optional[str] = None, key_field: str = "PartNumber"
    ) -> int:
        """Refresh the internal part cache using list_inventory_parts.

        key_field: Which field of each part object to use as key (defaults
        to 'PartNumber'). Returns the number of cached entries.
        """
        parts = self.list_inventory_parts(filter_expr=filter_expr)
        self._part_cache = {}
        for p in parts:
            k = p.get(key_field)
            if isinstance(k, str):
                self._part_cache[k] = p
        return len(self._part_cache)

    def find_part_by_sku(
        self,
        sku: str,
        *,
        key_field: str = "PartNumber",
        refresh: bool = False,
        attempt_single_fetch: bool = True,
    ) -> Optional[str]:
        """Attempt to map a Woo SKU to a Monitor part number.

        Strategy:
          1. Look in current cache (keyed by key_field).
          2. If not found and refresh=True, refresh cache & look again.
          3. If still not found and attempt_single_fetch, try fetching a
             single part assuming sku == part number.
        Returns the monitor part number (Id) if found, else None.
        """
        if refresh:
            self.refresh_part_cache(key_field=key_field)

        if sku in self._part_cache:
            monitor_part = self._part_cache[sku]
            return monitor_part.get("Id", None)
        if attempt_single_fetch:
            try:
                part = self.get_inventory_part_by_sku(sku)
            except MonitorClientError:
                return None
            k = part.get(key_field)
            if isinstance(k, str):
                self._part_cache[k] = part
                return part.get("Id", None)
        return None

    # ---------------- Customer lookup (dynamic mapping) -------------
    def find_customer_by_name(
        self, name: str, *, key_field: str = "CustomerId"
    ) -> Optional[int]:
        """Attempt to locate a customer by (exact) Name field.

        Simplified implementation calling presumed endpoint:
          /{language}/{company}/api/v1/Sales/Customers?filter=Name eq '{name}'
        and returning first item's key_field (default CustomerId).

        If customer is not found on monitor, attempt to customer and use email as name.

        Returns int customer id or None if not found / error.
        """
        self._ensure_session()
        endpoint = (
            f"/{self._language}/{self._company}/api/v1/Sales/Customers"
        )
        # Basic filter param; adjust to $filter if required by upstream API
        params = {"filter": f"Name eq '{name}'", "top": 1}
        headers = self._headers()
        try:
            resp = self._client.get(endpoint, headers=headers, params=params)
        except Exception:  # pragma: no cover - network layer
            return None
        err = self._handle_response(resp)
        if err is not None:
            return None
        try:
            data = resp.json()
        except ValueError:  # pragma: no cover
            return None
        items: list[dict[str, Any]]
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = data.get("Items") or data.get("items") or []
            if not isinstance(items, list):
                items = [data]
        else:
            return None
        if not items:
            return None
        first = items[0]
        cid = first.get(key_field)
        try:
            return int(cid) if cid is not None else None
        except Exception:  # pragma: no cover
            return None

    def create_customer(self, customer_name: str) -> int:
        """Create a new customer in Monitor ERP using customer_name as name.

        Args:
            customer_name: customer_name address to use as customer name. Company or email can be used.

        Returns:
            CustomerId of the newly created customer

        Raises:
            MonitorClientError: If creation fails
        """
        endpoint = f"/{self._language}/{self._company}/api/v1/Sales/Customers/Create"
        payload = {"Name": customer_name}

        logger.info(
            "monitor.customer.create.attempt",
            extra={"event": "monitor.customer.create.attempt",
                   "customer_name": customer_name}
        )

        resp_data = self._post_json(endpoint, payload, self._headers())

        # Extract CustomerId from response (typically in EntityId field)
        customer_id = resp_data.json().get("EntityId")
        if not customer_id:
            raise MonitorClientError(
                f"Customer creation succeeded but no EntityId in response: {resp_data}"
            )

        logger.info(
            "monitor.customer.create.ok",
            extra={
                "event": "monitor.customer.create.ok",
                "customer_name": customer_name,
                "customer_id": customer_id
            }
        )

        return int(customer_id)

    def list_warehouses(
        self,
        *,
        filter_expr: Optional[str] = None,
        select: Optional[str] = None,
        top: Optional[int] = None,
        skip: Optional[int] = None,
        extra_params: Optional[Dict[str, Any]] = None,
    ) -> list[Dict[str, Any]]:
        """Fetch a list of warehouses.

        Issues a GET to: /{language}/{company}/api/v1/Common/Warehouses
        """
        self._ensure_session()
        endpoint = (
            f"/{self._language}/{self._company}/api/v1/Common/Warehouses"
        )
        params: Dict[str, Any] = {}
        if filter_expr:
            params["$filter"] = filter_expr
        if select:
            params["$select"] = select
        if top is not None:
            params["$top"] = top
        if skip is not None:
            params["$skip"] = skip
        if extra_params:
            params.update(extra_params)
        headers = self._headers()
        return self._retry_get_json_list(endpoint, headers, params)

    def get_part_balance_info(
        self, part_id: int, warehouse_id: int
    ) -> Dict[str, Any]:
        """Get balance information for a specific part and warehouse.

        POST to: /{language}/{company}/api/v1/Inventory/Parts/GetPartBalanceInfo
        """
        self._ensure_session()
        endpoint = (
            f"/{self._language}/{self._company}/api/v1/"
            "Inventory/Parts/GetPartBalanceInfo"
        )
        payload = {"PartId": part_id, "WarehouseId": warehouse_id}
        headers = self._headers()
        resp = self._do_with_retries(endpoint, payload, headers)
        return self._parse_json(resp)

    def get_price_list(self, list_number=1)->int:
        """Get price list ID by list number.

        GET to: /{language}/{company}/api/v1/Sales/PriceLists

        Args:
            list_number: The Monitor price list number

        Returns:
            Price list ID as int if found, None otherwise
        """
        self._ensure_session()
        endpoint = (
            f"/{self._language}/{self._company}/api/v1/Common/PriceLists/?$filter=Number eq {list_number}"
        )
        headers = self._headers()
        try:
            resp = self._get(endpoint, headers)
            err = self._handle_response(resp)
            if err is not None:
                logger.warning(
                    f"Failed to get price list for ListNumber {list_number}: {err}"
                )
                return None

            data = resp.json()
            items = self._parse_parts_payload(data)
            if items and len(items) > 0:
                return items[0].get("Id")
            return None
        except Exception as e:
            logger.warning(
                f"Failed to get price list for ListNumber {list_number}: {e}"
            )
            return None



    def get_sales_price(
        self,
        part_id: int,
        price_list_id,
    ) -> Optional[float]:
        """Get sales price for a part from a specific price list.

        GET to: /{language}/{company}/api/v1/Sales/SalesPrices

        Args:
            part_id: The Monitor part ID
            price_list_id: The price list number (defaults to 1)

        Returns:
            Price as float if found, None otherwise
        """
        self._ensure_session()
        endpoint = (
            f"/{self._language}/{self._company}/api/v1/Sales/SalesPrices/?$filter=PartId eq {part_id} and PriceListId eq {price_list_id}"
        )
        headers = self._headers()
        try:
            resp = self._get(endpoint, headers)
            err = self._handle_response(resp)
            if err is not None:
                logger.warning(
                    f"Failed to get price for PartId {part_id}: {err}"
                )
                return None

            data = resp.json()
            items = self._parse_parts_payload(data)
            if items and len(items) > 0:
                return items[0].get("Price")
            return None
        except Exception as e:
            logger.warning(
                f"Failed to get price for PartId {part_id}: {e}"
            )
            return None


__all__ = [
    "MonitorClient",
    "MonitorClientError",
    "MonitorClientRetryError",
    "RetryConfig",
]
