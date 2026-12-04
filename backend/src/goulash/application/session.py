"""Buyer authentication and the lifecycle of the browser session."""

from dataclasses import dataclass
from datetime import timedelta
from hashlib import scrypt, sha256
from hmac import compare_digest
from secrets import token_bytes, token_urlsafe
from typing import Protocol
from uuid import UUID

SESSION_LIFETIME = timedelta(days=7)
GUEST_LIFETIME = timedelta(days=1)
MAX_PASSWORD_LENGTH = 256


@dataclass(frozen=True)
class Buyer:
    id: UUID
    display_name: str


@dataclass(frozen=True)
class Credentials:
    buyer: Buyer
    password_hash: bytes


@dataclass(frozen=True)
class BrowserSession:
    token: str
    buyer: Buyer | None = None

    @property
    def csrf_token(self) -> str:
        # The cookie contains a server-generated secret. The response exposes
        # only a purpose-specific digest, which cannot be used as the cookie.
        return sha256(b"csrf:" + self.token.encode("ascii")).hexdigest()

    @property
    def anonymous_id(self) -> str:
        return token_digest(self.token)


class SessionStore(Protocol):
    def record_login_attempt(self, client: str, account: str) -> int: ...

    def credentials(self, username: str) -> Credentials | None: ...

    def buyer_for_token(self, digest: str) -> Buyer | None: ...

    def replace_token(self, previous: str | None, digest: str, buyer_id: UUID) -> bool: ...

    def revoke_token(self, digest: str) -> None: ...


class InvalidCredentials(Exception):
    pass


class LoginRateLimited(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


class InvalidSession(Exception):
    pass


def _derive_key(password: str, salt: bytes) -> bytes:
    return scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)


def hash_password(password: str) -> bytes:
    salt = token_bytes(16)
    return salt + _derive_key(password, salt)


def verify_password(password: str, hashed: bytes) -> bool:
    return compare_digest(_derive_key(password, hashed[:16]), hashed[16:])


def token_digest(token: str) -> str:
    return sha256(token.encode("ascii")).hexdigest()


def guest_session() -> BrowserSession:
    return BrowserSession("g." + token_urlsafe(32))


def resolve_session(store: SessionStore, token: str | None) -> BrowserSession | None:
    if token is None:
        return None
    if token.startswith("g."):
        return BrowserSession(token)
    buyer = store.buyer_for_token(token_digest(token))
    return BrowserSession(token, buyer) if buyer is not None else None


def sign_in(
    store: SessionStore, current: BrowserSession, username: str, password: str, *, client: str,
) -> BrowserSession:
    if retry_after := store.record_login_attempt(client, username.lower()):
        raise LoginRateLimited(retry_after)
    credentials = store.credentials(username)
    # Perform the same password derivation for unknown usernames.
    stored_hash = credentials.password_hash if credentials else bytes(80)
    if not verify_password(password, stored_hash) or credentials is None:
        raise InvalidCredentials
    previous = token_digest(current.token) if current.buyer else None
    session = BrowserSession("a." + token_urlsafe(32), credentials.buyer)
    if not store.replace_token(previous, token_digest(session.token), credentials.buyer.id):
        raise InvalidSession
    return session


def sign_out(store: SessionStore, current: BrowserSession) -> BrowserSession:
    if current.buyer is not None:
        store.revoke_token(token_digest(current.token))
    return guest_session()
