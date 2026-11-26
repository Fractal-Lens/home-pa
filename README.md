# Skein Harness (2.1-draft rev B)

Deterministic stateful harness surrounding language models: **the model proposes; the harness disposes.**

* **Core (`skein/`):** Python 3.12+ standard library plus `tzdata` (IANA timezone database required for accurate world time and DST on Windows).
* **Five Viewport Layers:** `P0` Kernel, `P1` Cartridge Core, `P2` User, `P3` Session (frozen half) + `P4` Moving Half in canonical house XML (`sha256:c14n-v1`). Inside `P4`, `<recent_turns>` sits at the top, followed by volatile `<fields>`, `<verdict>`, and sliding `<turn_hash>`, with `<player_input>` strictly last.
* **Storage vs. Active Memory:** The append-only SQLite ledger (`SQLiteLedger`, behind the `LedgerStore` protocol) preserves every committed turn permanently in storage, while the assistant's active prompt window (`<recent_turns>` in `P4`) carries only the most recent 20 turns. Earlier turns stay preserved in the ledger rather than in active model context, and the cartridge instructs the assistant to say when a detail may be outside that 20-turn window rather than bluffing.
* **Sovereign Event Log:** Append-only SHA-256 hash-chained SQLite ledger (`sha256:ledger-v1`) enforced by SQLite triggers behind the `LedgerStore` seam. Because the chain uses unkeyed SHA-256 (no HMAC key or external head anchor), hash verification catches accidental corruption and broken links—not full chain recomputation or tail truncation by someone with direct database access.

## Attribution & License

Designed and specified by Fractal-Lens. Code drafted by AI coding models (Google Antigravity / Gemini) under his direction. Licensed under Apache-2.0; see LICENSE and NOTICE.
