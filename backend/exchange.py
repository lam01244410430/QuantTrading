"""Signed Binance Spot REST adapter. Mainnet is reachable only in the explicitly acknowledged `live` mode."""
import hashlib
import hmac
import time
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from os import environ
from urllib.parse import urlencode, urlsplit

import httpx

TESTNET_URL = "https://testnet.binance.vision"
# Test-fund environments only; their API keys are not interchangeable.
SANDBOX_URLS = {"testnet": TESTNET_URL, "demo": "https://demo-api.binance.com"}
SANDBOX_HOSTS = frozenset(urlsplit(url).hostname for url in SANDBOX_URLS.values())
MODES = ("paper", "testnet", "live")
# Real money. Reached only with QT_EXCHANGE_MODE=live and QT_LIVE_TRADING set to LIVE_ACK.
LIVE_URL = "https://api.binance.com"
LIVE_ENVIRONMENT = "mainnet"
LIVE_ACK = "real-money"
RECV_WINDOW_MS = 5000
ORDER_NOT_FOUND = -2013
UNKNOWN_ORDER = -2011
BAD_TIMESTAMP = -1021


class ExchangeError(Exception):
    """The exchange answered and refused the request; nothing was executed."""

    def __init__(self, status: int, code: int, message: str):
        super().__init__(f"{status} {code} {message}")
        self.status, self.code, self.message = status, code, message


class ExchangeUnavailable(Exception):
    """No definite answer (timeout, 5xx, rate limit): the request may or may not have executed."""


def mode() -> str:
    value = environ.get("QT_EXCHANGE_MODE", "paper").strip().lower() or "paper"
    if value not in MODES:
        raise ValueError("QT_EXCHANGE_MODE must be paper, testnet or live")
    if value == "live" and environ.get("QT_LIVE_TRADING", "").strip() != LIVE_ACK:
        raise ValueError(f"QT_EXCHANGE_MODE=live places real-money orders; it also needs QT_LIVE_TRADING={LIVE_ACK}")
    return value


def sandbox() -> str:
    """The exchange environment orders go to: a sandbox, or LIVE_ENVIRONMENT in `live` mode."""
    if mode() == "live":
        return LIVE_ENVIRONMENT
    value = environ.get("QT_BINANCE_SANDBOX", "testnet").strip().lower() or "testnet"
    if value not in SANDBOX_URLS:
        raise ValueError("QT_BINANCE_SANDBOX must be testnet or demo")
    return value


def sandbox_url() -> str:
    return LIVE_URL if mode() == "live" else SANDBOX_URLS[sandbox()]


def credentials() -> tuple[str, str] | None:
    # Separate variables, so a sandbox key is never sent to mainnet or the reverse.
    prefix = "QT_BINANCE_LIVE_API_" if mode() == "live" else "QT_BINANCE_TESTNET_API_"
    key = environ.get(prefix + "KEY", "").strip()
    secret = environ.get(prefix + "SECRET", "").strip()
    return (key, secret) if key and secret else None


@dataclass(frozen=True)
class SymbolFilters:
    tick_size: Decimal
    min_price: Decimal
    max_price: Decimal
    step_size: Decimal
    min_quantity: Decimal
    max_quantity: Decimal
    min_notional: Decimal

    def round_price(self, price: Decimal, *, up: bool) -> Decimal:
        if not self.tick_size:
            return price
        steps = (price / self.tick_size).to_integral_value(ROUND_CEILING if up else ROUND_FLOOR)
        return steps * self.tick_size

    def violation(self, quantity: Decimal, price: Decimal, *, limit: bool) -> str | None:
        if quantity < self.min_quantity or (self.max_quantity and quantity > self.max_quantity):
            return "filter_lot_size"
        if self.step_size and (quantity - self.min_quantity) % self.step_size:
            return "filter_lot_size"
        if limit:
            if price < self.min_price or (self.max_price and price > self.max_price):
                return "filter_price"
            if self.tick_size and (price - self.min_price) % self.tick_size:
                return "filter_price"
        if quantity * price < self.min_notional:
            return "filter_notional"
        return None


def parse_filters(payload: dict, symbol: str) -> SymbolFilters:
    listed = [item for item in payload.get("symbols", []) if item.get("symbol") == symbol]
    if not listed or listed[0].get("status") != "TRADING":
        raise ExchangeError(200, 0, "symbol_not_trading")
    filters = {item["filterType"]: item for item in listed[0]["filters"]}
    price, lot = filters["PRICE_FILTER"], filters["LOT_SIZE"]
    notional = filters.get("NOTIONAL") or filters.get("MIN_NOTIONAL") or {}
    return SymbolFilters(
        tick_size=Decimal(price["tickSize"]), min_price=Decimal(price["minPrice"]),
        max_price=Decimal(price["maxPrice"]), step_size=Decimal(lot["stepSize"]),
        min_quantity=Decimal(lot["minQty"]), max_quantity=Decimal(lot["maxQty"]),
        min_notional=Decimal(notional.get("minNotional", "0")),
    )


class BinanceSpotAdapter:
    def __init__(self, client: httpx.AsyncClient, api_key: str, api_secret: str, base_url: str = TESTNET_URL):
        host = urlsplit(base_url).hostname or ""
        live_host = mode() == "live" and base_url.rstrip("/") == LIVE_URL
        if host not in SANDBOX_HOSTS and not live_host and host.endswith(("binance.com", "binance.us")):
            raise ValueError("live Binance hosts are not allowed")
        self._client, self._key, self._secret = client, api_key, api_secret.encode()
        self._base = base_url.rstrip("/")
        self._offset_ms: int | None = None
        self._filters: dict[str, SymbolFilters] = {}
        self._blocked_until = 0.0
        # The user whose stored key this is; None for the account shared through the environment.
        self.owner: str | None = None
        # `updated_at` of the stored key this adapter was built from; None for the shared key.
        self.generation = None

    @classmethod
    def from_env(cls, client: httpx.AsyncClient):
        found = credentials()
        if mode() == "paper" or found is None:
            return None
        return cls(client, *found, sandbox_url())

    async def _send(self, method: str, path: str, params: dict | None = None, *, signed: bool = False):
        if time.monotonic() < self._blocked_until:
            raise ExchangeUnavailable("rate_limited")
        params = {key: value for key, value in (params or {}).items() if value is not None}
        headers = {}
        if signed:
            if self._offset_ms is None:
                await self.sync_time()
            params["recvWindow"] = RECV_WINDOW_MS
            params["timestamp"] = int(time.time() * 1000) + self._offset_ms
            query = urlencode(params)
            signature = hmac.new(self._secret, query.encode(), hashlib.sha256).hexdigest()
            url = f"{self._base}{path}?{query}&signature={signature}"
            headers["X-MBX-APIKEY"] = self._key
            params = None
        else:
            url = f"{self._base}{path}"
        try:
            response = await self._client.request(method, url, params=params, headers=headers, timeout=10.0)
        except httpx.HTTPError as error:
            raise ExchangeUnavailable(type(error).__name__) from None
        if response.status_code in (418, 429):
            try:
                delay = float(response.headers.get("Retry-After", "60"))
            except ValueError:
                delay = 60.0
            self._blocked_until = time.monotonic() + max(1.0, delay)
            raise ExchangeUnavailable("rate_limited")
        if response.status_code >= 500:
            raise ExchangeUnavailable(f"http_{response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise ExchangeUnavailable("invalid_response") from None
        if response.status_code >= 400:
            code = payload.get("code", 0) if isinstance(payload, dict) else 0
            message = str(payload.get("msg", ""))[:200] if isinstance(payload, dict) else ""
            if code == BAD_TIMESTAMP:
                self._offset_ms = None
            raise ExchangeError(response.status_code, code, message)
        return payload

    async def sync_time(self) -> None:
        server = (await self._send("GET", "/api/v3/time"))["serverTime"]
        self._offset_ms = int(server) - int(time.time() * 1000)

    async def filters(self, symbol: str) -> SymbolFilters:
        if symbol not in self._filters:
            payload = await self._send("GET", "/api/v3/exchangeInfo", {"symbol": symbol})
            self._filters[symbol] = parse_filters(payload, symbol)
        return self._filters[symbol]

    async def spot_usdt_symbols(self) -> dict:
        payload = await self._send("GET", "/api/v3/exchangeInfo", {"symbolStatus": "TRADING"})
        return {
            row["symbol"]: (row["baseAsset"], parse_filters({"symbols": [row]}, row["symbol"]))
            for row in payload["symbols"]
            if row["status"] == "TRADING" and row["quoteAsset"] == "USDT"
            and row.get("isSpotTradingAllowed", False)
        }

    async def spot_tickers(self) -> list:
        return await self._send("GET", "/api/v3/ticker/24hr", {"type": "MINI"})

    async def spot_book_tickers(self) -> list:
        return await self._send("GET", "/api/v3/ticker/bookTicker")

    async def spot_klines(self, symbol: str, *, interval: str, limit: int, start_ms: int | None = None) -> list:
        return await self._send("GET", "/api/v3/klines", {
            "symbol": symbol, "interval": interval, "limit": limit, "startTime": start_ms,
        })

    async def place_order(
        self, *, symbol: str, side: str, quantity: Decimal, price: Decimal,
        time_in_force: str, client_order_id: str,
    ) -> dict:
        """Always a LIMIT order: `IOC` at a protective price stands in for a market order."""
        params = {
            "symbol": symbol, "side": side, "type": "LIMIT", "quantity": format(quantity, "f"),
            "price": format(price, "f"), "timeInForce": time_in_force,
            "newClientOrderId": client_order_id, "newOrderRespType": "FULL",
        }
        return await self._send("POST", "/api/v3/order", params, signed=True)

    async def cancel_order(self, symbol: str, client_order_id: str) -> dict:
        return await self._send(
            "DELETE", "/api/v3/order", {"symbol": symbol, "origClientOrderId": client_order_id}, signed=True,
        )

    async def get_order(self, symbol: str, client_order_id: str) -> dict | None:
        try:
            return await self._send(
                "GET", "/api/v3/order", {"symbol": symbol, "origClientOrderId": client_order_id}, signed=True,
            )
        except ExchangeError as error:
            if error.code == ORDER_NOT_FOUND:
                return None
            raise

    async def open_orders(self, symbol: str | None = None) -> list[dict]:
        return await self._send("GET", "/api/v3/openOrders", {"symbol": symbol}, signed=True)

    async def balances(self) -> dict[str, dict[str, Decimal]]:
        account = await self._send("GET", "/api/v3/account", {"omitZeroBalances": "true"}, signed=True)
        return {
            item["asset"]: {"free": Decimal(item["free"]), "locked": Decimal(item["locked"])}
            for item in account["balances"]
        }

    async def account_id(self) -> str | None:
        """The exchange's own ID of the account behind this key; it survives a key rotation."""
        uid = (await self._send("GET", "/api/v3/account", {"omitZeroBalances": "true"}, signed=True)).get("uid")
        return str(uid) if uid else None

    async def my_trades(self, symbol: str, order_id: int) -> list[dict]:
        return await self._send("GET", "/api/v3/myTrades", {"symbol": symbol, "orderId": order_id}, signed=True)
