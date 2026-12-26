"""Version constants and shared exception taxonomy for Skein.

Separates recoverable bad-input rejections (`SkeinInputError`) from
unrecoverable state/hash/invariant violations (`SkeinIntegrityError`).
"""

from __future__ import annotations

# The design revision the ledger format follows, saved with every entry. It isn't the app's version.
SKEIN_SPEC_VERSION = "2.1-draft-revB"
PACKAGE_VERSION = "0.1.0"


class SkeinError(Exception):
    """Root exception for all Skein harness errors."""


class SkeinInputError(SkeinError, ValueError):
    """Bad external input or payload: reject the input and keep running."""


class SkeinIntegrityError(SkeinError, RuntimeError):
    """Unrecoverable record, hash, or structural invariant violation: halt immediately."""
