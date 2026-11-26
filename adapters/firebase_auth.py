"""Firebase 'Sign in with Google' authentication and config-driven household allow-list.

All allowed accounts and Firebase settings are loaded strictly from configuration
(environment / `.env` / Secret Manager)—never hardcoded in source code:
- `ALLOWED_EMAILS`: comma-separated allow-list of authorized Google account emails
- `FIREBASE_WEB_API_KEY`: public Firebase Web API key (also used for stdlib token lookup)
- `FIREBASE_AUTH_DOMAIN`: Firebase Auth domain (e.g., `your-project.firebaseapp.com`)
- `FIREBASE_PROJECT_ID`: Firebase project ID
- `FIREBASE_APP_ID`: Firebase Web App ID
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
import json
import os
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

TokenVerifierFn = Callable[[str], Mapping[str, Any]]

_IDENTITY_TOOLKIT_LOOKUP_URL = "https://identitytoolkit.googleapis.com/v1/accounts:lookup"


class TokenVerificationError(ValueError):
    """Raised when a Firebase ID token is invalid, expired, or cannot be verified."""


@dataclass(frozen=True)
class FirebaseWebConfig:
    """Public Firebase Web SDK config handed to the browser login screen."""

    api_key: str = ""
    auth_domain: str = ""
    project_id: str = ""
    app_id: str = ""

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key and self.auth_domain and self.project_id)

    def to_public_dict(self) -> dict[str, str]:
        return {
            "apiKey": self.api_key,
            "authDomain": self.auth_domain,
            "projectId": self.project_id,
            "appId": self.app_id,
        }


@dataclass(frozen=True)
class AuthResult:
    """Result of authenticating one HTTP request."""

    ok: bool
    status: int
    email: str = ""
    uid: str = ""
    error: str = ""


def parse_allowed_emails(raw: str | Iterable[str] | None) -> frozenset[str]:
    """Parse a comma-separated string or iterable of emails into a normalized frozenset."""
    if raw is None:
        return frozenset()
    if isinstance(raw, str):
        parts = raw.split(",")
    else:
        parts = list(raw)
    cleaned = {p.strip().lower() for p in parts if isinstance(p, str) and p.strip()}
    return frozenset(cleaned)


def parse_allowed_hosts(raw: str | Iterable[str] | None) -> frozenset[str]:
    """Parse a comma-separated string or iterable of allowed Host hostnames."""
    if raw is None:
        return frozenset()
    if isinstance(raw, str):
        parts = raw.split(",")
    else:
        parts = list(raw)
    cleaned = {p.strip().lower().rstrip(".") for p in parts if isinstance(p, str) and p.strip()}
    return frozenset(cleaned)


def load_firebase_web_config(env: Mapping[str, str] | None = None) -> FirebaseWebConfig:
    """Load public Firebase Web SDK configuration strictly from environment/config."""
    source = env if env is not None else os.environ
    return FirebaseWebConfig(
        api_key=source.get("FIREBASE_WEB_API_KEY", "").strip(),
        auth_domain=source.get("FIREBASE_AUTH_DOMAIN", "").strip(),
        project_id=source.get("FIREBASE_PROJECT_ID", "").strip(),
        app_id=source.get("FIREBASE_APP_ID", "").strip(),
    )


def _verify_via_firebase_admin(id_token: str, *, project_id: str = "") -> dict[str, Any] | None:
    """Use `firebase_admin.auth.verify_id_token` when installed in the runtime."""
    try:
        import firebase_admin  # type: ignore[import-not-found]
        from firebase_admin import auth as fb_auth  # type: ignore[import-not-found]
    except ImportError:
        return None

    if not firebase_admin._apps:
        clean_pid = project_id.strip()
        if clean_pid:
            firebase_admin.initialize_app(options={"projectId": clean_pid})
        else:
            firebase_admin.initialize_app()

    try:
        decoded = fb_auth.verify_id_token(id_token)
    except Exception as exc:
        raise TokenVerificationError(f"Invalid Firebase ID token: {exc}") from exc

    return {
        "uid": str(decoded.get("uid", "")),
        "email": str(decoded.get("email", "")),
        "email_verified": bool(decoded.get("email_verified", False)),
    }


def _verify_via_identity_toolkit(
    id_token: str,
    api_key: str,
    *,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Verify a Firebase ID token via Google's official Identity Toolkit lookup endpoint."""
    if not api_key:
        raise TokenVerificationError(
            "Firebase token verification requires firebase-admin or FIREBASE_WEB_API_KEY."
        )
    qs = urllib.parse.urlencode({"key": api_key})
    url = f"{_IDENTITY_TOOLKIT_LOOKUP_URL}?{qs}"
    body = json.dumps({"idToken": id_token}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise TokenVerificationError(f"Invalid or expired Firebase ID token (HTTP {exc.code}).") from exc
    except Exception as exc:
        raise TokenVerificationError(f"Could not verify Firebase ID token: {exc}") from exc

    users = data.get("users")
    if not isinstance(users, list) or not users or not isinstance(users[0], dict):
        raise TokenVerificationError("No user found for Firebase ID token.")

    user = users[0]
    if user.get("disabled"):
        raise TokenVerificationError("User account is disabled.")

    return {
        "uid": str(user.get("localId", "")),
        "email": str(user.get("email", "")),
        "email_verified": bool(user.get("emailVerified", False)),
    }


class FirebaseAuthGuard:
    """Authenticates Bearer Firebase ID tokens against a config-driven email allow-list."""

    def __init__(
        self,
        *,
        allowed_emails: Iterable[str],
        web_config: FirebaseWebConfig | None = None,
        token_verifier: TokenVerifierFn | None = None,
    ) -> None:
        self.allowed_emails = parse_allowed_emails(allowed_emails)
        self.web_config = web_config if web_config is not None else FirebaseWebConfig()
        self._token_verifier = token_verifier

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        token_verifier: TokenVerifierFn | None = None,
    ) -> FirebaseAuthGuard | None:
        """Build a guard from `ALLOWED_EMAILS` + Firebase config, or return None if unset."""
        source = env if env is not None else os.environ
        allowed = parse_allowed_emails(source.get("ALLOWED_EMAILS"))
        if not allowed:
            return None
        return cls(
            allowed_emails=allowed,
            web_config=load_firebase_web_config(source),
            token_verifier=token_verifier,
        )

    def _verify_token(self, id_token: str) -> Mapping[str, Any]:
        if self._token_verifier is not None:
            return self._token_verifier(id_token)
        admin_claims = _verify_via_firebase_admin(id_token, project_id=self.web_config.project_id)
        if admin_claims is not None:
            return admin_claims
        return _verify_via_identity_toolkit(id_token, self.web_config.api_key)

    def authenticate(self, authorization_header: str | None) -> AuthResult:
        """Validate `Authorization: Bearer <id_token>` and enforce the email allow-list."""
        if not authorization_header or not authorization_header.strip():
            return AuthResult(ok=False, status=401, error="Sign in with Google required.")

        parts = authorization_header.strip().split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            return AuthResult(ok=False, status=401, error="Invalid Authorization header.")

        id_token = parts[1].strip()
        try:
            claims = self._verify_token(id_token)
        except Exception:
            return AuthResult(ok=False, status=401, error="Invalid or expired sign-in token.")

        email = str(claims.get("email", "")).strip().lower()
        uid = str(claims.get("uid", claims.get("sub", ""))).strip()
        verified = bool(claims.get("email_verified", False))

        if not email or not verified:
            return AuthResult(
                ok=False,
                status=403,
                email=email,
                uid=uid,
                error="A verified Google account email is required.",
            )

        if email not in self.allowed_emails:
            return AuthResult(
                ok=False,
                status=403,
                email=email,
                uid=uid,
                error="This account is not authorized to access this assistant.",
            )

        return AuthResult(ok=True, status=200, email=email, uid=uid)
