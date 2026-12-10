"""Locked hardening tests from peer architectural reviews.

Covers:
1. `__all__` export completeness and zero duplicates.
2. `SkeinError` hierarchy (`SkeinInputError` vs `SkeinIntegrityError`).
3. Golden fingerprint + `PYTHONHASHSEED` cross-process determinism.
4. Ledger hash recipe recording & `LedgerVersionMismatchError` vs `LedgerTamperError`.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import types

import pytest

import skein
from skein import (
    CanonError,
    CartridgeValidationError,
    ClockError,
    EVENT_LAYER_AUTHORITY,
    FROZEN_LAYERS,
    HASH_METHOD,
    IngressError,
    LEDGER_HASH_METHOD,
    LedgerEntry,
    LedgerTamperError,
    LedgerVersionMismatchError,
    SKEIN_SPEC_VERSION,
    SQLiteLedger,
    SkeinError,
    SkeinInputError,
    SkeinIntegrityError,
    TripwireError,
    ViewportInvariantError,
    verify_chain,
)


CARTRIDGE_PATH = Path(__file__).resolve().parent.parent / "cartridges" / "pa_v1" / "blueprint.xml"


def test_exports_match_imports() -> None:
    listed = skein.__all__
    public = {
        name
        for name, val in vars(skein).items()
        if not name.startswith("_") and not isinstance(val, types.ModuleType)
    }
    assert len(listed) == len(set(listed)), "duplicate in __all__"
    assert set(listed) == public, set(listed) ^ public


def test_error_hierarchy_splits_input_vs_integrity() -> None:
    input_errors = (
        IngressError,
        CanonError,
        CartridgeValidationError,
        ClockError,
    )
    integrity_errors = (
        LedgerTamperError,
        LedgerVersionMismatchError,
        TripwireError,
        ViewportInvariantError,
    )

    for cls in input_errors:
        assert issubclass(cls, SkeinInputError)
        assert issubclass(cls, SkeinError)
        assert not issubclass(cls, SkeinIntegrityError)

    for cls in integrity_errors:
        assert issubclass(cls, SkeinIntegrityError)
        assert issubclass(cls, SkeinError)
        assert not issubclass(cls, SkeinInputError)

    assert set(EVENT_LAYER_AUTHORITY.values()).issubset(set(FROZEN_LAYERS))


def test_pythonhashseed_cross_process_golden_determinism() -> None:
    # Cartridge pa_v1 1.9.1 (Block 18c: web_search and read_webpage tool lines removed; ADR-006 status line).
    expected_frozen = (
        "sha256:c14n-v1:986930163c86a8cf3842251481c055c26e7f5703ce4f5aa099355c44fd25141b"
    )
    expected_entry_hash = (
        "sha256:ledger-v1:7dde8816ff5626c4289198d3ae9d3c024e784e688115f5a07a3dd3863251901c"
    )
    snippet = (
        "import json; "
        "from datetime import datetime, timezone; "
        "from pathlib import Path; "
        "from skein import SQLiteLedger, SkeinEngine, load_cartridge; "
        f"c = load_cartridge(Path({str(CARTRIDGE_PATH)!r})); "
        "l = SQLiteLedger(':memory:'); "
        "e = SkeinEngine(c, l); "
        "t = e.run_turn('sess_golden_pa_check', 'Good morning, what is on my list?', "
        "now_utc=datetime(2026, 11, 21, 17, 30, tzinfo=timezone.utc)); "
        "head = l.head('sess_golden_pa_check'); "
        "print(json.dumps({'frozen': t.viewport.frozen_fingerprint, 'fps': t.viewport.fingerprints, 'entry_hash': head.entry_hash}, sort_keys=True))"
    )
    repo_root = str(Path(__file__).resolve().parent.parent)

    outputs: list[dict[str, object]] = []
    for seed in ("1", "424242"):
        env = dict(os.environ)
        env["PYTHONHASHSEED"] = seed
        env["PYTHONPATH"] = repo_root
        proc = subprocess.run(
            [sys.executable, "-c", snippet],
            cwd=repo_root,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.append(json.loads(proc.stdout.strip()))

    assert outputs[0] == outputs[1]
    assert outputs[0]["frozen"] == expected_frozen
    assert outputs[0]["entry_hash"] == expected_entry_hash


def test_ledger_records_hash_recipe_and_separates_version_mismatch_from_tamper() -> None:
    ledger = SQLiteLedger(":memory:")
    e1 = ledger.append(
        "sess_v",
        "scene_change",
        {"band": "morning"},
        chronos_ts="2026-11-21T17:30:00Z",
    )
    assert e1.hash_recipe == {
        "canon": HASH_METHOD,
        "ledger": LEDGER_HASH_METHOD,
        "spec": SKEIN_SPEC_VERSION,
    }

    future_entry = LedgerEntry(
        session_id="sess_v",
        seq=1,
        chronos_ts="2026-11-21T17:30:00Z",
        event_type="scene_change",
        payload={"band": "morning"},
        prev_hash=e1.prev_hash,
        entry_hash="sha256:ledger-v99:00" + "a" * 62,
        layer_fingerprints={},
        hash_recipe={"canon": HASH_METHOD, "ledger": "sha256:ledger-v99", "spec": "9.9"},
    )
    with pytest.raises(LedgerVersionMismatchError, match="ledger-v99"):
        verify_chain([future_entry])
