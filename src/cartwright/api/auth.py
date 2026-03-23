"""API keys: creation, verification and the dependency that enforces scopes.

A key is shown once, when it is created. Only its SHA-256 hash and an 8-character prefix are
stored; the prefix finds the candidates and the hash is compared in constant time. Scopes nest:
``admin`` can do everything ``dispatch`` can, and ``dispatch`` everything ``read`` can.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Header

from cartwright.api.errors import ApiError
from cartwright.api.service import Service, ServiceDep
from cartwright.logging import get_logger
from cartwright.store import SqliteStore, StoredKey

log = get_logger("api")

SCOPES = ("read", "dispatch", "admin")
_GRANTS = {
    "read": frozenset({"read"}),
    "dispatch": frozenset({"read", "dispatch"}),
    "admin": frozenset({"read", "dispatch", "admin"}),
}
KEY_TAG = "ck_"
PREFIX_LENGTH = 8
HEADER = "X-API-Key"


class InvalidScope(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ApiKey:
    id: int
    prefix: str
    name: str
    scopes: frozenset[str]
    created_at: float
    expires_at: float | None = None
    revoked_at: float | None = None

    def allows(self, scope: str) -> bool:
        return any(scope in _GRANTS[granted] for granted in self.scopes)

    def usable(self, now_s: float) -> bool:
        if self.revoked_at is not None:
            return False
        return self.expires_at is None or now_s < self.expires_at


DEV_PRINCIPAL = ApiKey(0, "dev", "dev", frozenset({"admin"}), 0.0)


def generate_key() -> str:
    return KEY_TAG + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _public(stored: StoredKey) -> ApiKey:
    return ApiKey(
        id=stored.id,
        prefix=stored.prefix,
        name=stored.name,
        scopes=frozenset(stored.scopes),
        created_at=stored.created_at,
        expires_at=stored.expires_at,
        revoked_at=stored.revoked_at,
    )


class KeyBook:
    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def create(
        self,
        name: str,
        scopes: Iterable[str],
        *,
        now_s: float,
        expires_at: float | None = None,
    ) -> tuple[ApiKey, str]:
        """Make a key. The plain text is returned here and nowhere else."""
        wanted = sorted(set(scopes))
        if not wanted:
            raise InvalidScope("a key needs at least one scope")
        unknown = [scope for scope in wanted if scope not in _GRANTS]
        if unknown:
            raise InvalidScope(f"unknown scope {unknown[0]!r}; use one of {', '.join(SCOPES)}")
        key = generate_key()
        key_id = self.store.add_api_key(
            prefix=key[:PREFIX_LENGTH],
            key_hash=hash_key(key),
            name=name,
            scopes=wanted,
            created_at=now_s,
            expires_at=expires_at,
        )
        return next(k for k in self.list() if k.id == key_id), key

    def verify(self, key: str, now_s: float) -> ApiKey | None:
        """The key that ``key`` belongs to, or ``None`` when it is unknown, revoked or expired."""
        digest = hash_key(key)
        for stored in self.store.api_keys(key[:PREFIX_LENGTH]):
            if hmac.compare_digest(stored.key_hash, digest):
                found = _public(stored)
                return found if found.usable(now_s) else None
        return None

    def list(self) -> list[ApiKey]:
        return [_public(stored) for stored in self.store.api_keys()]

    def revoke(self, key_id: int, now_s: float) -> bool:
        return self.store.revoke_api_key(key_id, now_s)


def authenticate(service: Service, presented: str | None) -> ApiKey:
    if service.dev:
        return DEV_PRINCIPAL
    challenge = {"WWW-Authenticate": "ApiKey"}
    if not presented:
        message = f"send an API key in the {HEADER} header"
        raise ApiError(401, "unauthorized", message, None, challenge)
    key = service.keys.verify(presented, service.clock()) if service.keys else None
    if key is None:
        raise ApiError(401, "unauthorized", "the API key is not valid", None, challenge)
    return key


def require(scope: str) -> Callable[..., Awaitable[ApiKey]]:
    """A dependency that lets a request through when its key has ``scope``."""

    async def check(
        service: ServiceDep, x_api_key: Annotated[str | None, Header()] = None
    ) -> ApiKey:
        key = authenticate(service, x_api_key)
        if not key.allows(scope):
            raise ApiError(403, "forbidden", f'this key does not have the "{scope}" scope')
        return key

    return check


READ = Depends(require("read"))
DISPATCH = Depends(require("dispatch"))
ADMIN = Depends(require("admin"))

router = APIRouter(prefix="/v1", tags=["auth"])


@router.get("/whoami")
async def whoami(key: Annotated[ApiKey, READ]) -> dict[str, object]:
    return {"name": key.name, "scopes": sorted(key.scopes), "prefix": key.prefix}
