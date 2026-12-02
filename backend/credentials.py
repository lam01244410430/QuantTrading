"""Per-user exchange API keys, encrypted at rest with AES-256-GCM. Keys are write-only: never returned or logged."""
import base64
import binascii
import os
from os import environ

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select

from . import exchange
from .database import exchange_credentials

NONCE_BYTES = 12


def master_key() -> bytes | None:
    """`QT_CREDENTIALS_KEY`: 32 random bytes, base64. Unset turns stored credentials off."""
    value = environ.get("QT_CREDENTIALS_KEY", "").strip()
    if not value:
        return None
    try:
        key = base64.b64decode(value.replace("-", "+").replace("_", "/"), validate=True)
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != 32:
        raise ValueError("QT_CREDENTIALS_KEY must be 32 bytes, base64-encoded")
    return key


def _aad(username: str, sandbox: str, field: str) -> bytes:
    # Binds a ciphertext to its row and column, so it cannot be moved to another user or sandbox.
    return f"{username}\n{sandbox}\n{field}".encode()


def encrypt(key: bytes, value: str, username: str, sandbox: str, field: str) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, value.encode(), _aad(username, sandbox, field))


def decrypt(key: bytes, blob: bytes, username: str, sandbox: str, field: str) -> str:
    return AESGCM(key).decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], _aad(username, sandbox, field)).decode()


class Accounts:
    """Exchange adapters by account: a user's own stored key, else the key shared through the environment."""

    def __init__(self, engine, client):
        self._engine, self._client = engine, client
        self.shared = exchange.BinanceSpotAdapter.from_env(client)
        self._own: dict[str, tuple[object, exchange.BinanceSpotAdapter]] = {}

    async def _rows(self, username: str | None = None):
        key = master_key()
        if exchange.mode() != "testnet":
            return key, []
        query = select(exchange_credentials).where(exchange_credentials.c.sandbox == exchange.sandbox())
        if username is not None:
            query = query.where(exchange_credentials.c.username == username)
        async with self._engine.connect() as connection:
            return key, (await connection.execute(query.order_by(exchange_credentials.c.username))).mappings().all()

    def _build(self, key: bytes | None, row) -> exchange.BinanceSpotAdapter | None:
        cached = self._own.get(row["username"])
        if cached is not None and cached[0] == row["updated_at"]:
            return cached[1]
        if key is None:
            # The master key is gone: the stored key is unusable, and its owner does not move to the shared account.
            return None
        try:
            pair = [
                decrypt(key, row[field], row["username"], row["sandbox"], field)
                for field in ("api_key", "api_secret")
            ]
        except InvalidTag:
            # Encrypted under another master key: unusable until the user saves the key again.
            return None
        adapter = exchange.BinanceSpotAdapter(self._client, *pair, exchange.sandbox_url())
        adapter.owner, adapter.generation = row["username"], row["updated_at"]
        self._own[row["username"]] = (row["updated_at"], adapter)
        return adapter

    async def adapter(self, username: str) -> exchange.BinanceSpotAdapter | None:
        key, rows = await self._rows(username)
        if not rows:
            self._own.pop(username, None)
            return self.shared
        # A stored key that cannot be read never falls back to the shared account.
        return self._build(key, rows[0])

    async def owners(self) -> dict[str, exchange.BinanceSpotAdapter | None]:
        """Every user with a stored key for the current sandbox; None where it cannot be decrypted."""
        key, rows = await self._rows()
        return {row["username"]: self._build(key, row) for row in rows}
