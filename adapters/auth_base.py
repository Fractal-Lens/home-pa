"""Pluggable authentication interface, identity model, session derivation, and token cache.

Implements ADR-019 (Promise P35):
- `AuthProvider`: minimal plug-in interface (`verify(token) -> Identity`, raises on failure).
- `Identity`: provider-agnostic verified identity (`provider`, `subject_id`, `email`, `email_verified`).
- `InternetIdentityProvider`: placeholder provider that refuses startup cleanly until implemented.
- `derive_identity_session_id`: keeps Firebase session IDs as they were before plug-in sign-in (HMAC of uid alone)
  while prefixing non-Firebase providers with `"provider:subject_id"` so providers never collide.
- `TokenCache`: thread-safe in-memory cache keyed strictly by SHA-256(token) (never raw tokens),
  expiring at the earlier of token expiry or 10 minutes, capped at 256 entries (oldest dropped first).
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import hmac
import threading
import time
from typing import Protocol, runtime_checkable

DEFAULT_AUTH_PROVIDER = "firebase"
DEFAULT_CACHE_TTL_SECONDS = 600.0  # 10 minutes
DEFAULT_CACHE_MAX_ENTRIES = 256


class AuthError(ValueError):
    """Base error raised when bearer token verification fails."""


@dataclass(frozen=True)
class Identity:
    """Verified caller identity returned by an `AuthProvider`."""

    provider: str
    subject_id: str
    email: str
    email_verified: bool
    expires_at: float | None = None


@runtime_checkable
class AuthProvider(Protocol):
    """Minimal plug-in interface for verifying bearer tokens."""

    @property
    def name(self) -> str: ...

    def verify(self, token: str) -> Identity: ...


class InternetIdentityProvider:
    """Placeholder provider for Internet Identity — refuses startup until implemented."""

    name = "internet_identity"

    def __init__(self) -> None:
        raise NotImplementedError(
            "AUTH_PROVIDER='internet_identity' is not implemented yet."
        )

    def verify(self, token: str) -> Identity:
        raise NotImplementedError(
            "AUTH_PROVIDER='internet_identity' is not implemented yet."
        )


def hash_token_key(token: str) -> str:
    """Compute a SHA-256 hex cache key for a raw bearer token (never store raw tokens)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def derive_identity_session_id(identity: Identity, session_secret: str) -> str:
    """Derive a stable, opaque session ID from a verified `Identity`.

    - Firebase (`provider == "firebase"`): HMAC-SHA256(SESSION_SECRET, subject_id),
      unchanged since before plug-in sign-in.
    - Any other provider: HMAC-SHA256(SESSION_SECRET, f"{provider}:{subject_id}") so
      identities from different providers can never collide.
    """
    clean_provider = identity.provider.strip().lower() if isinstance(identity.provider, str) else ""
    clean_subject = identity.subject_id.strip() if isinstance(identity.subject_id, str) else ""
    clean_secret = session_secret.strip() if isinstance(session_secret, str) else ""
    if not clean_provider:
        raise ValueError("Identity provider must be non-empty.")
    if not clean_subject:
        raise ValueError("Identity subject_id must be non-empty.")
    if not clean_secret:
        raise ValueError("SESSION_SECRET must be non-empty when authentication is enabled.")

    material = clean_subject if clean_provider == "firebase" else f"{clean_provider}:{clean_subject}"
    digest = hmac.new(
        clean_secret.encode("utf-8"),
        material.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"sess_u_{digest[:24]}"


class TokenCache:
    """Thread-safe in-memory cache mapping SHA-256(token) -> (Identity, deadline).

    - Never stores raw tokens.
    - Evicts entries at the earlier of `identity.expires_at` or `now + ttl_seconds` (10 min).
    - Capped at `max_entries` (256), dropping the oldest entry first.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        max_entries: int = DEFAULT_CACHE_MAX_ENTRIES,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl_seconds = max(0.0, float(ttl_seconds))
        self._max_entries = max(1, int(max_entries))
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, tuple[Identity, float]] = OrderedDict()

    def get(self, token: str) -> Identity | None:
        key = hash_token_key(token)
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            identity, deadline = entry
            if now >= deadline or (
                identity.expires_at is not None and now >= identity.expires_at
            ):
                self._entries.pop(key, None)
                return None
            return identity

    def put(self, token: str, identity: Identity) -> None:
        now = self._clock()
        deadline = now + self._ttl_seconds
        if identity.expires_at is not None:
            deadline = min(deadline, float(identity.expires_at))
        if deadline <= now:
            return
        key = hash_token_key(token)
        with self._lock:
            if key in self._entries:
                del self._entries[key]
            self._entries[key] = (identity, deadline)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def keys(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._entries.keys())

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
