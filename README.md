# Skein Harness (SkeinLite / 2.1-draft rev B)

Deterministic stateful harness surrounding language models: **the model proposes; the harness disposes.**

* **Core (`skein/`):** Python 3.12+ standard library plus `tzdata` (IANA timezone database required for accurate world time and DST on Windows).
* **Five Viewport Layers:** `P0` Kernel, `P1` Cartridge Core (`cartridges/pa_v1/blueprint.xml` v1.9.0), `P2` User, `P3` Session (frozen half) + `P4` Moving Half in canonical house XML (`sha256:c14n-v1`). Inside `P4`, `<recent_turns>` (each `<turn>` stamped with `at="YYYY-MM-DD HH:MM"` in the cartridge timezone) sits at the top, followed by volatile `<fields>` (window counts, local date/weekday/time, timezone, and `since_last_message`), `<verdict>`, and sliding `<turn_hash>`, with `<player_input>` strictly last.
* **Storage vs. Active Memory:** The append-only SQLite ledger (`SQLiteLedger`, behind the `LedgerStore` protocol) preserves every committed turn permanently, while the active prompt window holds up to 30 recent turns and drops 10 turns at a time (at turn 31 and turn 41, or earlier under the ~30,000-token size cap, with a single-turn fallback that always retains the newest turn). Saved lists are replayed directly from ledger events (`SessionState.notes`) and can be inspected locally with `skein: notes`.
* **Sovereign Event Log & Removable Raw Pile:** Append-only SHA-256 hash-chained SQLite ledger (`sha256:ledger-v1`) enforced by SQLite triggers and atomic `append_batch` transactions. Because the chain uses unkeyed SHA-256 (no HMAC key or external head anchor), hash verification catches accidental corruption and broken links—not full chain recomputation or tail truncation by someone with direct database access. User messages, replies, and tool payloads live in the content-addressed `raw_pile` table referenced via `{"$raw": "sha256:raw-v1:<hex>"}` so individual turns can be erased with `forget.py` without breaking the chain.
* **OpenAI Packaging & Multi-User Auth:** SkeinLite is optimized for OpenAI (`adapters/openai_seat.py` sends `P0–P3` in a `developer` message, splits `P4` at turn boundaries, and places explicit cache breakpoints when supported); other providers or OpenRouter belong in separate `NarratorSeat` adapter files. When authentication is enabled, each signed-in user gets their own private thread and lists derived via HMAC-SHA256 from their account ID, synced across devices.

See [PROMISES.md](PROMISES.md) for the full promise index and guarding tests, and [DECISIONS.md](DECISIONS.md) for the append-only architectural decision ledger.

## Running Locally

Install dependencies (standard library + `tzdata`) into a virtual environment, create a local `.env` file with your settings, and run either interface:

```bash
# Terminal dev chat (defaults to pa_dev.sqlite3; prints which DB it opened)
python chat.py
python chat.py --debug
python chat.py --db custom.sqlite3

# Local web / PWA server on http://127.0.0.1:8000 (defaults to pa_chat.sqlite3)
python app.py

# Production / hosted mode (requires ALLOWED_EMAILS and SESSION_SECRET)
python app.py --host 127.0.0.1 --port 8000 --require-auth
```

* With authentication **off** (local loopback dev), `app.py` uses `--session` (default `sess_local_pa_default`) in `pa_chat.sqlite3`, while `chat.py` defaults to its separate `pa_dev.sqlite3` database so terminal testing stays out of web chat history.
* With authentication **on**, each signed-in account gets its own private session derived from `SESSION_SECRET` and their identity provider subject ID (never a shared default session, and raw emails/UIDs never appear in session IDs, viewports, or ledger payloads).
* At startup, `app.py` verifies cartridge and kernel versions against every existing session in the database and refuses to boot if `blueprint.xml` or `skein/kernel.py` changed without a version bump.
* Built-in local chat commands (case-insensitive, zero model calls): `skein: diagnostic` (shows your session ID, frozen prefix hash, layer estimates, and your own latest ledger token usage), `skein: notes`, `skein: tools`, `skein: commands`, and `skein: long` (raises the output cap to `LONG_OUTPUT_TOKENS` for your next chat reply in the web server).

## Environment Variables

Configure via `.env` (loaded automatically on startup) or environment variables. All values below are placeholders:

| Variable | Example / Default | Required | Purpose |
| --- | --- | --- | --- |
| `OPENAI_API_KEY` | `sk-...` | Yes (live chat) | OpenAI API key for `/v1/responses`. |
| `OPENAI_MODEL` | `gpt-6-luna` | No | Model name used by `adapters/openai_seat.py`. |
| `MODEL_OVERRIDE` | *(unset)* | No | Allows one model that isn't on the small-model list; must match `OPENAI_MODEL` exactly. Unset by default. |
| `OPENAI_SERVICE_TIER` | `default` | No | OpenAI speed tier (`default` = Standard speed). |
| `OPENAI_API_BASE` | `https://api.openai.com/v1` | No | Override OpenAI Responses API base URL. |
| `OPENAI_CACHE_MARKERS` | `auto` (`auto` \| `on` \| `off`) | No | Explicit prompt-cache markers (`auto` enables them for `gpt-6*` and `gpt-5.6*`). |
| `OPENAI_CACHE_TTL` | `30m` (`30m` \| `12h`) | No | Explicit prompt-cache TTL; any other value is refused at startup. |
| `MAX_OUTPUT_TOKENS` | `2000` (positive whole number) | No | Per-call output token cap (includes reasoning tokens); invalid values are refused at startup. |
| `LONG_OUTPUT_TOKENS` | `6000` (positive whole number) | No | Per-call output token cap used for one chat turn after `skein: long`; invalid values are refused at startup. |
| `MODEL_VERBOSITY` | `medium` (`low` \| `medium` \| `high`) | No | Response verbosity passed in `text.verbosity`; invalid values are refused at startup. |
| `MODEL_TIMEOUT_S` | `120` (positive number, seconds) | No | Per-call HTTP timeout in seconds (timeouts are never retried); invalid values are refused at startup. |
| `TAVILY_API_KEY` | `tvly-...` | No | Enables Tavily primary `web_search` and selective `read_webpage` extraction; falls back to DuckDuckGo when unset. |
| `ALLOWED_EMAILS` | `you@example.com,other@example.com` | Yes when auth is on | Comma-separated allow-list of verified Google account emails. Required for `--require-auth`, non-loopback binds, or `ALLOWED_HOSTS`. |
| `ALLOWED_HOSTS` | `<your-domain>` | Behind proxy | Comma-separated hostnames allowed in `Host` / `Origin` headers (enforces auth when set). |
| `SESSION_SECRET` | `<long-random-secret>` | Yes when auth is on | Secret key for HMAC-SHA256 per-user session IDs. Refuses startup if missing when auth is enabled. |
| `AUTH_PROVIDER` | `firebase` | No | Pluggable auth provider (`firebase` default; `internet_identity` placeholder refuses startup as not implemented yet). |
| `FIREBASE_WEB_API_KEY` | `<firebase-web-api-key>` | Yes for Firebase auth | Public Firebase Web API key used by the browser SDK and stdlib token lookup. |
| `FIREBASE_AUTH_DOMAIN` | `<project>.firebaseapp.com` (default) or `<your-domain>` | No (defaults to `<project>.firebaseapp.com`) | Auth domain served by `/api/auth-config`; defaults to `<project>.firebaseapp.com` unless you use a custom domain (`<your-domain>` for iPhone redirect sign-in). |
| `FIREBASE_PROJECT_ID` | `<project>` | Yes for Firebase auth | Firebase project ID for token verification and Web SDK init. |
| `FIREBASE_APP_ID` | `<firebase-app-id>` | Recommended for Firebase auth | Firebase Web App ID passed to the browser SDK. |

> **Security & Data Warnings**
> - **Never commit `.env`, `*.sqlite3*`, key files, or backups.** They are excluded by `.gitignore` and blocked by `export_codebase.py`.
> - **Never change `SESSION_SECRET` once set in production.** Changing it changes every user's derived HMAC session ID (`sess_u_...`), which orphans everyone's existing history and lists.

## Maintenance CLIs

When authentication is on, send `skein: diagnostic` in chat to find your per-user `sess_u_...` session ID for `usage_report.py` and `forget.py`.

### Daily Token Usage & Estimated Cost (`usage_report.py`)

Summarizes per-day turns, input, cached, cache-write, uncached (`input - cached - cache_write`), output tokens, and estimated USD cost directly from the ledger:

```bash
python usage_report.py --db pa_chat.sqlite3 --session <session-id> --days 7
python usage_report.py --db pa_chat.sqlite3 --session <session-id> --days 0  # all time
```

Re-check `PRICES_PER_MILLION` at the top of `usage_report.py` against current provider pricing before relying on cost estimates.

### Erasing Sensitive Turns (`forget.py`)

Search turns and delete raw text from `raw_pile` while appending `"raw_removed"` tombstones so the ledger hash chain stays unbroken (deleted text replays as `"[removed]"` and removed `save_note` tool calls drop out of lists):

```bash
# Find turn numbers matching a phrase (case-insensitive)
python forget.py --db pa_chat.sqlite3 --session <session-id> --find "some phrase"

# Dry run (default — changes nothing)
python forget.py --db pa_chat.sqlite3 --session <session-id> --turn 3

# Apply deletion and append raw_removed tombstones
python forget.py --db pa_chat.sqlite3 --session <session-id> --turn 3 --yes
```

Because `raw_pile` is content-addressed, identical text is stored once—forgetting a turn appends a `raw_removed` tombstone for that turn's entries, and the shared `raw_pile` row is only deleted once no other live entry in any session still references it.

## Home-Screen Sign-In (iPhone / PWA)

When opened from a phone home screen (`display-mode: standalone` or `navigator.standalone`), Google sign-in uses redirect flow (`signInWithRedirect`) and checks `getRedirectResult` on page load (normal browser tabs keep popup sign-in). For redirect sign-in to work on iPhone when self-hosted behind Caddy:

1. Set `FIREBASE_AUTH_DOMAIN` (`authDomain`) to your own domain (`<your-domain>`).
2. Add a Caddy rule proxying `/__/auth/*` to `https://<project>.firebaseapp.com` with `header_up Host {upstream_hostport}`.
3. Register `https://<your-domain>/__/auth/handler` as an authorized OAuth redirect URI in your OAuth client settings.

## Attribution & License

Designed and specified by Fractal-Lens. Code drafted by AI coding models (Google Antigravity / Gemini) under his direction. Licensed under Apache-2.0; see LICENSE and NOTICE.
