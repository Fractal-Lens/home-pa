"""Thin runtime adapters around the pure Skein core."""

from adapters.env import load_dotenv
from adapters.firebase_auth import (
    AuthResult,
    FirebaseAuthGuard,
    FirebaseWebConfig,
    TokenVerificationError,
    load_firebase_web_config,
    parse_allowed_emails,
    parse_allowed_hosts,
)
from adapters.openai_seat import (
    DEFAULT_MODEL,
    DEFAULT_REASONING_EFFORT,
    DEFAULT_SERVICE_TIER,
    DEFAULT_VERBOSITY,
    OpenAINarratorSeat,
    UsageStats,
    extract_emission,
)

__all__ = [
    "AuthResult",
    "DEFAULT_MODEL",
    "DEFAULT_REASONING_EFFORT",
    "DEFAULT_SERVICE_TIER",
    "DEFAULT_VERBOSITY",
    "FirebaseAuthGuard",
    "FirebaseWebConfig",
    "OpenAINarratorSeat",
    "TokenVerificationError",
    "UsageStats",
    "extract_emission",
    "load_dotenv",
    "load_firebase_web_config",
    "parse_allowed_emails",
    "parse_allowed_hosts",
]
