# Architectural Decision Ledger (SkeinLite)

> **Ledger Rules**
> - **Append-only:** Never delete historical entries.
> - **Status updates:** Only append new numbered decisions (`ADR-NNN`) or append a dated status update line to an existing entry.
> - **Allowed statuses:** `Pending` (open question, not yet decided), `Decided` (agreed, not built yet), `Achieved` (built; the work it called for has landed), `Active` (a standing rule in force, with nothing to build), `Superseded` (replaced by a later ADR, named in a status line), `Rejected` (considered and turned down).
> - **Current status:** An ADR's current status is its latest dated status line, not the first Status line.
> - **Read-before-change:** Always read `DECISIONS.md` before changing storage, hosting, auth, model configuration, or viewport layer behavior.

---

## ADR-001 — Firestore Ledger & Serverless Hosting (Cloud Run / Cloud Functions)
- **Date:** 2026-11-23
- **Status:** `Rejected` (superseded by ADR-002)
- **Summary:** Early plan to move the ledger into Firebase Firestore (`adapters/firestore_ledger.py`, `firestore.rules`) on a serverless host. Dropped because single-household SQLite is simpler, avoids per-read replay billing, eliminates Firestore security-rule exposure, and requires a persistent local disk. Never re-introduce Firestore, another database, an ORM, Cloud Run, Cloud Functions, or container setups without asking first.
- **Status update (2026-12-25):** Stands for the core and the app as shipped. Stores built outside the core as connectors are welcome under ADR-036.

---

## ADR-002 — SQLite on a Single Compute Engine e2-micro VM
- **Date:** 2026-11-23
- **Status:** `Active` (code achieved; VM deploy & backups pending in ADR-011)
- **Summary:** *(Preserves original `2026-11-23 — SQLite on a Compute Engine e2-micro` decision.)* SkeinLite stays on a single local SQLite file (`pa_chat.sqlite3`) holding both the append-only hash-chained ledger (`ledger_entries`, `ledger_idempotency`) and the disposable, per-session `pa_notes` projection (rebuilt from the ledger on startup and synced on commit, with atomic in-memory staging so failed turns never mutate history or notes). Hosted on a single always-on Google Compute Engine `e2-micro` VM (`region`, Oregon) binding `127.0.0.1:8000` behind Caddy (HTTPS) and managed by `systemd`. App code stays portable to any small Linux server; only `deploy/` and backup upload scripts may reference Google services.
- **Status update (2026-11-26):** `pa_notes` projection superseded by ADR-021 on 2026-11-26; payload storage extended by ADR-018 and separate dev database by ADR-016.

---

## ADR-003 — Generalized Personal Assistant Scope & Scheduling Scrub
- **Date:** 2026-11-23
- **Status:** `Achieved`
- **Summary:** SkeinLite is strictly a generalized household Personal Assistant. All legacy scheduling, booking, and intake assistant fixtures were scrubbed across the codebase and test suite, and calendar tools (`get_month_calendar`, `date_info`, `days_between`, `offset_date`) remain strictly read-only date math and month layouts (never event scheduling, alarms, or reminders).

---

## ADR-004 — Default Model Upgrade to `gpt-6.1-terra` (Standard Speed)
- **Date:** 2026-11-23
- **Status:** `Achieved`
- **Summary:** `adapters/openai_seat.py` defaults to `gpt-6.1-terra`, `service_tier="default"` (Standard speed, overridable via `OPENAI_SERVICE_TIER`, overriding any project-level Fast default), `reasoning={"effort": "low"}` (no summary), `text={"verbosity": "medium"}`, and stateless `store: false` with refusal handling, empty/untagged live-reply guards, `<em>` shorthand unwrapping, and `Retry-After` / exponential backoff.
- **Status update (2026-11-26):** Emission-tag retry behavior superseded by ADR-014 on 2026-11-26; OpenAI request packaging and explicit prompt caching updated by ADR-020 on 2026-11-26.
- **Status update (2026-11-30):** Verbosity, output cap, timeout and timeout-retry behavior updated by ADR-027 on 2026-11-30.
- **Status update (2026-12-01):** Production runs `gpt-6-luna` via `OPENAI_MODEL` in the server `.env` since 2026-12-01 (decided 2026-11-27 after hand testing); the code default stays `gpt-6.1-terra` until a later ADR changes it together with the tests that pin it.
- **Status update (2026-12-08):** the code default is now `gpt-6-luna` (12-05 MF1A, ADR-033), and `app.py` and `chat.py` refuse at startup any model not on the small-model list (`gpt-6-luna`) unless `MODEL_OVERRIDE` in `.env` names that exact model (12-08 SM1A, OV1A; guarded by P44). The tests that pinned `gpt-6.1-terra` as the default were corrected in their own commit with this line.

---

## ADR-005 — Named Cartridge Timezone & `tzdata` Dependency
- **Date:** 2026-11-23
- **Status:** `Achieved`
- **Summary:** Because the Linux VM clock runs on UTC, `cartridges/pa_v1/blueprint.xml` uses `timezone="America/Los_Angeles"` (while still accepting legacy `utc_offset` in older cartridges) with load-time 24-hour Morpheus band gap/overlap validation. `tzdata` is a required dependency for Windows and global DST accuracy, and `get_current_time("local")` plus calendar `"today"`/`"tomorrow"`/`"yesterday"` resolve against the cartridge's named timezone rather than the host OS clock.

---

## ADR-006 — Web Search, News, and Webpage Reading Stack
- **Date:** 2026-11-23
- **Status:** `Achieved`
- **Summary:** `web_search` uses the Tavily Search API (`TAVILY_API_KEY`) as its primary provider (supporting `general`/`news` topics, `time_range`, and `published_date`) with automatic DuckDuckGo fallback when no key is set; `get_news` uses keyless Google News RSS; `read_webpage` supports bare domain names, direct-first fetching, redirect-safe SSRF blocking (unwrapping IPv4-mapped IPv6, blocking non-global hosts, and failing closed on DNS errors), a 6,000-character (~1,500-token) cap, and selective Tavily Extract fallback for WAF/bot-blocked or empty JS-shell sites (never sending blocked hosts, blocked redirects, or binary content to Tavily). `export_codebase.py` blocks OpenAI keys, Tavily keys, PEM private keys, and service-account secrets.
- **Status update (2026-12-09, Block 18c, P48):** `Superseded` in part: `web_search` (Tavily and DuckDuckGo) and `read_webpage` are retired (12-05 WT1A/TV1A; 12-08 RW1B), with P22 and their tests; `get_news` (Google News RSS) stays. The cartridge drops both tool lines (1.9.1). Safer read-only sources wait on the back burner.

---

## ADR-007 — Native PWA Served Directly by SkeinLite
- **Date:** 2026-11-23
- **Status:** `Achieved`
- **Summary:** SkeinLite serves its own minimal installable PWA (`web/index.html`, `manifest.webmanifest`, `sw.js`, allow-listed icons) on a single origin behind Caddy, with an explicit static offline shell, `Cache-Control: no-store` on all `/api/` routes, strict `Host` and `Origin` checks, paginated history (`50` default / `200` max), and `message_id` retry deduplication. A separate multi-bot PWA shell is deferred unless multiple independent SkeinBots need one launcher later.
- **Status update (2026-11-26):** Retry UX updated by ADR-022 on 2026-11-26; standalone home-screen redirect sign-in added by ADR-019 on 2026-11-26.

---

## ADR-008 — Household Authentication Provider (Keep Firebase Auth vs. Remove Firebase Completely)
- **Date:** 2026-11-23
- **Status:** `Pending` (currently implemented with Firebase Authentication + `ALLOWED_EMAILS`)
- **Summary:** Today Firebase is used strictly for Google Sign-In token verification (`adapters/firebase_auth.py`), with startup guards refusing to boot without `ALLOWED_EMAILS` whenever `--require-auth`, `ALLOWED_HOSTS`, or a non-loopback bind host is configured. Pending decision: confirm keeping Firebase Authentication strictly for sign-in, or replace it with direct Google OAuth / non-Firebase auth to remove Firebase from the stack completely.
- **Status update (2026-11-26):** Superseded by ADR-019 on 2026-11-26 (and ADR-016 for per-user sessions).

---

## ADR-009 — Tier 2 (`P2`) User Profile & First-Run Onboarding Questionnaire
- **Date:** 2026-11-23
- **Status:** `Pending`
- **Summary:** Planned internal tool and harness logic checking whether a session ID has a `user_profile_set` ledger event. If blank, trigger an optional first-run interview questionnaire that can be skipped permanently for that session ID (while new session IDs re-trigger if blank). Store structured JSON in the ledger, authorize `user_profile_set` on Layer `P2`, render clean Markdown inside a `<user>` tag without leaking Rule 3 address IDs, and keep the JSON shape ready for a future native PWA form endpoint.

---

## ADR-010 — Tier 4 (`P4`) Context Compaction / Chunked Eviction (`skein: collapse`)
- **Date:** 2026-11-23
- **Status:** `Pending`
- **Summary:** Currently `P4` uses a 20-turn FIFO sliding window while full history stays permanently in SQLite. Pending decision: keep FIFO as-is for SkeinLite or add chunked eviction / `skein: collapse` to preserve `P4` KV-cache prefix hits past Turn 21.
- **Status update (2026-11-26):** Superseded by ADR-012 on 2026-11-26.

---

## ADR-011 — Compute Engine VM Deployment & Nightly Verified SQLite Backups
- **Date:** 2026-11-23
- **Status:** `Pending`
- **Summary:** Create `deploy/` assets for the `e2-micro` VM: Caddy HTTPS reverse proxy configuration, `systemd` service unit running `app.py --require-auth` on `127.0.0.1:8000`, 1 GB swap setup, and a nightly backup script using SQLite's online backup API (`sqlite3.Connection.backup()`) that runs `verify_chain` on the backup before uploading to Cloud Storage (Block 9).

---

## ADR-012 — Chunked `P4` History Window (30→20 Turns) with ~30k-Token Size Cap
- **Date:** 2026-11-26
- **Status:** `Achieved` (supersedes ADR-010)
- **Context:** A 20-turn FIFO window dropped one turn on every new message past turn 20, invalidating the prompt-cache prefix on every single turn and offering no protection against unusually large turns.
- **Decision:** Replace `history_window` in `SkeinEngine` with `max_turns=30`, `evict_chunk=10`, and `max_history_tokens=30000` (each turn measured as `ceil(len(canonical <turn> XML) / 4)`). Evict oldest turns in chunks of 10 (dropping from 30 to 21 turns at `T=31` and `T=41`, or earlier when the token cap is exceeded), with a single-turn fallback that always retains at least the newest turn.
- **Consequence:** Prompt-cache prefixes remain byte-identical across 10-turn stretches instead of busting every turn, total prompt size stays bounded, and `history_total_turns`/`shown`/`omitted` remain exact.

---

## ADR-013 — Inline Per-Turn Token Usage & Daily Usage Report
- **Date:** 2026-11-26
- **Status:** `Achieved`
- **Context:** Understanding prompt-cache hit rates, cache-write overhead, and daily spend requires durable token telemetry even when conversation text is later removed.
- **Decision:** Add `cache_write_tokens` (summed across tool rounds) and `service_tier` to `UsageStats`; record inline numeric `"usage"` (`model`, `service_tier`, `input_tokens`, `cached_tokens`, `cache_write_tokens`, `output_tokens`, integer `tool_calls` count) on `turn_committed` when a seat ran (omitted offline); surface `cache_write` in `skein: diagnostic` and `chat.py --debug`; ship `usage_report.py` with a clearly commented per-1M-token price table.
- **Consequence:** Daily token and cost summaries work directly from the append-only ledger without touching `raw_pile`, and erasing sensitive chat text never corrupts usage accounting.
- **Status update (2026-11-26):** `skein: diagnostic` updated by ADR-025 on 2026-11-26 to read usage from the caller's own latest `turn_committed` ledger entry rather than shared `seat.last_usage`.

---

## ADR-014 — Single-Call Untagged Fallback, Forgiving Commands & Plain-Text Cartridge Rule
- **Date:** 2026-11-26
- **Status:** `Achieved` (partially supersedes ADR-004)
- **Context:** Retrying a live reply solely because `<emission>` tags were omitted doubled API spend when untagged fallback was already enabled; strict casing on `skein:` commands sent typos to the model; markdown formatting cluttered chat bubbles.
- **Decision:** Set `emission_retries_left = 0` when `allow_untagged_fallback=True` (strict retry behavior stays unchanged when fallback is off); make `skein:` commands case-insensitive with optional spaces and handle unknown commands locally; update `cartridges/pa_v1/blueprint.xml` to v1.9.0 with `r_plain_text`, `r_time`, updated window guidance, and `retry_offer`.
- **Consequence:** Untagged replies in live web/CLI chat cost one API call instead of two, mistyped local commands never leak to the model, and replies render cleanly as plain text.
- **Status update (2026-12-23):** The untagged fallback no longer passes on a damaged or unmatched wrapper tag at the start or end of a reply (F55, F37). Saved replies are cleaned the same way when they are shown or sent as history; the ledger is unchanged. Guarded by P47.

---

## ADR-015 — Always-On Local Clock Context in `P4` & Timestamped History Turns
- **Date:** 2026-11-26
- **Status:** `Achieved`
- **Context:** Without clock fields in `P4`, the model either guessed today's date/time or spent an extra tool round just to know what day it was or how long had elapsed since the previous message.
- **Decision:** Keep each committed turn's `chronos_ts` in the reducer, render `<turn role="..." at="YYYY-MM-DD HH:MM">` in the cartridge's local timezone without mutating committed bytes, and populate `now_local_date`, `now_weekday`, `now_local_time`, `timezone`, and `since_last_message` inside `<fields>` strictly below `</recent_turns>`.
- **Consequence:** The model always knows the current local date, weekday, time, and elapsed gap while committed `<recent_turns>` bytes stay frozen for prompt caching.

---

## ADR-016 — One Site, One Private Thread per Person & Separate Dev Database
- **Date:** 2026-11-26
- **Status:** `Achieved`
- **Context:** Sharing one `DEFAULT_SESSION` across all allowed household accounts mixed personal chats and lists together, and running local `chat.py` against `pa_chat.sqlite3` risked polluting web chat state.
- **Decision:** When auth is enabled, derive each caller's session ID via `"sess_u_" + HMAC-SHA256(SESSION_SECRET, uid)[:24]` (refusing startup without `SESSION_SECRET`), route turns, `/api/history`, `message_id` dedup, lists, and `skein:` commands to the caller's session, run `ensure_startup_releases` lazily once per session per process under a lock, and default `chat.py` to `pa_dev.sqlite3` while printing which DB it opened.
- **Consequence:** Each signed-in person has an isolated private thread and lists synced across all their devices with zero raw emails or UIDs in session IDs, viewports, or ledger payloads; `SESSION_SECRET` must remain permanent once set so sessions are not orphaned.
- **Status update (2026-11-26):** Startup verification extended by ADR-025 on 2026-11-26 to check every distinct existing session in the ledger at startup (in addition to lazy init for new sessions).

---

## ADR-017 — Atomic Multi-Event Turn Commits via `append_batch`
- **Date:** 2026-11-26
- **Status:** `Achieved`
- **Context:** Appending staged releases, `scene_change`, `tool_call`, and `turn_committed` events in separate transactions could leave half-committed events in SQLite if a later write failed.
- **Decision:** Add `SQLiteLedger.append_batch` (and add it to `LedgerStore`) to chain and insert all turn events and record `idempotency_key` on the final event inside one `BEGIN IMMEDIATE ... COMMIT` transaction (rolling back everything on error), and use it in `SkeinEngine.run_turn`.
- **Consequence:** Every committed turn saves completely or not at all, eliminating torn multi-event writes.

---

## ADR-018 — Fingerprinted Ledger Plus Removable Content-Addressed `raw_pile`
- **Date:** 2026-11-26
- **Status:** `Achieved`
- **Context:** An append-only hash-chained ledger cannot delete inline text without breaking the chain, yet household users need a clean way to forget sensitive messages or tool outputs.
- **Decision:** Add `skein/raw_pile.py` and table `raw_pile(fingerprint TEXT PRIMARY KEY, content TEXT NOT NULL, first_seen_ts TEXT NOT NULL)` keyed by `"sha256:raw-v1:<hex>"`. Externalize `turn_committed` (`player_input`, `emission`) and `tool_call` (`inputs`, `result` as canonical JSON) into `{"$raw": "<fp>"}` refs inserted in the same `append_batch` transaction. Run `verify_chain` strictly on stored entries before hydrating copies (verifying every fetched fingerprint and raising `SkeinIntegrityError` on mismatch; missing rows hydrate to `"[removed]"` and skip removed tool calls for notes). Provide transactional `remove_raw` (appends `"raw_removed"` tombstone + deletes raw row) and CLI `forget.py` (`--find`, dry-run `--turn`, `--yes`).
- **Consequence:** Sensitive conversation text can be erased cleanly without breaking ledger verification, tampering with `raw_pile` is caught on replay, and older inline ledgers remain readable. Because identical text is stored once, removing a fingerprint removes every copy referencing it.
- **Status update (2026-11-26):** Deletion semantics refined by ADR-025 on 2026-11-26 to reference-counted safe forget: `remove_raw` appends an entry-scoped `raw_removed` tombstone and only deletes the `raw_pile` row once zero live references remain across all sessions.
- **Status update (2026-12-06):** Every ledger connection now sets `secure_delete` ON, and `forget.py` truncates the WAL after a removal, so forgotten text doesn't stay in the database file or its `-wal` (F18, guarded by P43). Known limit (12-06 FP1A): the ledger keeps the plain SHA-256 fingerprint of forgotten text, so someone holding the file can confirm a guess; keyed fingerprints are on the back burner. Older backups are out of forget's reach; Block 20 sets backup retention.

---

## ADR-019 — Pluggable Auth Interface, SHA-256 Token Cache & Home-Screen Redirect Sign-In
- **Date:** 2026-11-26
- **Status:** `Achieved` (supersedes ADR-008)
- **Context:** Coupling `app.py` directly to Firebase made future auth providers harder, verifying every request over the network added latency, and iPhone standalone PWAs block `signInWithPopup`.
- **Decision:** Introduce `adapters/auth_base.py` (`AuthProvider.verify(token) -> Identity`, `TokenCache`, `derive_identity_session_id`, and placeholder `InternetIdentityProvider` refusing startup until implemented); select the provider via `AUTH_PROVIDER` (default `"firebase"`); keep Firebase session IDs unchanged (`HMAC(uid)`) while future providers use `HMAC("provider:subject_id")`; cache verified identities in memory keyed strictly by `SHA-256(token)` up to `min(token_exp, 10m)` capped at 256 oldest-first entries while running `ALLOWED_EMAILS` + `email_verified` in `app.py` on every request; use `signInWithRedirect` + `getRedirectResult` in standalone mode and expose `authDomain` via `/api/auth-config`.
- **Consequence:** Repeated requests avoid redundant verification calls while email revocations and token expiries take effect immediately, iPhone home-screen sign-in works via redirect + Caddy proxy, and future identity providers can plug in without colliding session IDs.

---

## ADR-020 — OpenAI Packaging (`developer` Message, Turn-Boundary Blocks & Explicit Cache Markers)
- **Date:** 2026-11-26
- **Status:** `Achieved` (updates ADR-004)
- **Context:** Passing `P0–P3` via `instructions` and `P4` as one monolithic string missed explicit cache breakpoints on models supporting explicit prompt caching.
- **Decision:** In `adapters/openai_seat.py` (without changing `skein/`), stop sending `instructions`; send `P0–P3` as `input[0]` (`role="developer"`) and split `P4` into `input[1]` (`role="user"`) `input_text` blocks at completed-turn boundaries (verifying `"".join(blocks) == moving_half`). When enabled (`OPENAI_CACHE_MARKERS=auto|on|off`, `auto` -> `gpt-6*`/`gpt-5.6*`; `OPENAI_CACHE_TTL=30m|12h`, default `30m`), send `prompt_cache_options` and place `prompt_cache_breakpoint` on the developer block and the last two completed turns only (never on the live tail or tool replay items), while keeping `prompt_cache_key`. Keep SkeinLite optimized for OpenAI; other providers or OpenRouter get their own `NarratorSeat` adapter files with provider-specific caching rules.
- **Consequence:** Maximizes OpenAI prompt-cache hit stability across consecutive turns and tool loops while preserving a clean provider seam at `NarratorSeat`.
- **Status update (2026-12-01):** Packaging changed by ADR-029 (one user message per finished exchange, tail last, markers at message ends) after F13 showed history cache reads never hit; P31 corrected to match in its own commit.

---

## ADR-021 — Ledger-Only Lists (Remove `pa_notes` Projection Table) & `skein: notes`
- **Date:** 2026-11-26
- **Status:** `Achieved` (supersedes `pa_notes` projection in ADR-002)
- **Context:** Maintaining a separate `pa_notes` SQLite projection table required startup rebuilds, post-commit syncs, and schema migrations that risked disagreeing with the ledger.
- **Decision:** Delete all `pa_notes` table creation, sync, and direct-SQLite note functions from `skein/tools/notes.py` and startup/commit hooks (without dropping tables in existing DBs); replay lists strictly from ledger `tool_call`/`notes_import` events into `SessionState.notes` with the in-turn `InMemoryNotesStore` overlay; add local zero-cost command `skein: notes`.
- **Consequence:** Lists have one single source of truth (the ledger), fresh DBs never create `pa_notes`, and `skein: notes` displays every saved list instantly with zero model calls.

---

## ADR-022 — Conversational Retry by Deterministic YES Word List (No Buttons)
- **Date:** 2026-11-26
- **Status:** `Achieved` (updates ADR-007)
- **Context:** Technical error banners and extra UI retry buttons broke the calm conversational feel of the chat and duplicated logic with `message_id` deduplication.
- **Decision:** Serve `ui.retry_offer` from `GET /api/auth-config` (cached in `localStorage` with an offline fallback). On network or `500/502/503/504` errors, `web/index.html` retains `pending = {text, message_id}` and shows `retry_offer` as an assistant bubble (re-shown after history reload while `pending` exists). Replying with a normalized YES word resends `pending.text` with `pending.message_id` without sending the yes word to the server; any other input or `400`/`409` clears `pending`.
- **Consequence:** Failed sends recover naturally in conversation with zero extra buttons and zero risk of double-billing when combined with server-side `message_id` deduplication.
- **Status update (2026-12-01):** Clarified under P21: `message_id` deduplication guarantees no new seat call on a resend after commit and exactly one committed turn, but if the seat succeeds and the local save fails before commit, a client retry invokes the seat a second time and provider billing in that case is unmeasured ("zero risk of double-billing" above overstates the guarantee).

---

## ADR-023 — Lock-Free History Reads & Request-Scoped Seat Errors
- **Date:** 2026-11-26
- **Status:** `Achieved`
- **Context:** Acquiring `turn_lock` in `GET /api/history` stalled history loads whenever a slow model turn was in flight, and reading `seat.last_error` after releasing `turn_lock` risked cross-request error leakage.
- **Decision:** Remove `turn_lock` from `GET /api/history` (relying on SQLite WAL snapshot consistency), and capture `seat.last_error` into a local variable inside `turn_lock` immediately after `engine.run_turn`.
- **Consequence:** Opening or refreshing the app never blocks behind an active turn, and any seat error belongs strictly to its own HTTP response.
- **Status update (2026-11-26):** Hardened by ADR-025 on 2026-11-26 to clear `seat.last_error` under `turn_lock` before `engine.run_turn` and only report `api_error` when the model actually ran.

---

## ADR-024 — Defer Ledger-Check Efficiency to a Future SkeinCore ADR
- **Date:** 2026-11-26
- **Status:** `Active`
- **Context:** Full-chain verification (`verify_chain`) on every replay is linear in session length, which is fast for single-household SQLite ledgers (hundreds to low thousands of turns) but could eventually become noticeable at much larger scale.
- **Decision:** Defer incremental/checkpointed ledger verification to a future SkeinCore ADR. Do not introduce a heavier database engine, background indexer, or secondary cache table in SkeinLite just for speed.
- **Consequence:** SkeinLite stays simple, single-file SQLite, and fully verified on every replay until real measured latency justifies a SkeinCore design.

---

## ADR-025 — Multi-User Review Hardening (Safe Forget, Per-User Diagnostics, All-Session Startup Gate & Sign-In Cleanup)
- **Date:** 2026-11-26
- **Status:** `Achieved` (updates ADR-013, ADR-016, ADR-018, ADR-019, and ADR-023)
- **Context:** Post-Block 14 review identified five multi-user edge cases: (1) deleting a shared `raw_pile` row erased identical text in other users' sessions or other turns in the same session, (2) `skein: diagnostic` read shared `seat.last_usage`, (3) a dedup resend could inherit a stale `seat.last_error` from an earlier failed request, (4) startup version verification checked only `DEFAULT_SESSION` rather than existing `sess_u_...` sessions, and (5) `web/index.html` attached sign-in listeners after `getRedirectResult`, blanked redirect errors on `onAuthStateChanged(null)`, and kept previous `pending` / DOM bubbles after sign-out.
- **Decision:** Make `SQLiteLedger.remove_raw` and `skein/raw_pile.py` reference-counted and tombstone-aware (`entry_seq`-scoped `raw_removed` tombstones passed by `forget.py`; `DELETE FROM raw_pile` runs only when zero live references remain across all sessions, while tombstoned entries hydrate as `"[removed]"`). Read `skein: diagnostic` usage from the caller's own latest `turn_committed` `"usage"` block (`"none yet"` when absent). Clear `seat.last_error = None` inside `turn_lock` before `engine.run_turn` and only report `api_error` when `outcome.viewport is not None`. Run `ensure_startup_releases` at startup across every distinct `session_id` returned by `SQLiteLedger.list_sessions()` (plus `session_id`). In `web/index.html`, bind sign-in/sign-out click listeners before awaiting `getRedirectResult`, keep redirect/sign-in errors visible across `onAuthStateChanged(null)` until retry or sign-in, and clear `pending = null` and `messagesEl.innerHTML = ""` on sign-out.
- **Consequence:** Household users remain strictly isolated across forgetting, diagnostics, errors, and sign-out on shared devices, and unbumped cartridge or kernel edits are always caught at server startup regardless of which user sessions exist in SQLite.
- **Status update (2026-12-06):** `forget.py` refuses a turn whose forgetting would bring a removed note back and names the turn to forget first, and its dry run lists other turns that still mention the item (F19, 12-06 F19A, guarded by P43).

---

## ADR-026 — Cartridge Release Authorizes P1–P3 (SkeinLite Deviation from Viewport Rule 2)
- **Date:** 2026-11-29
- **Status:** `Active`
- **Context:** Viewport Layers Rule 2 says each frozen layer changes only on its own kind of event: `cartridge_release` → P1, `milestone` → P2, `scene_change` → P3. In `skein/ledger.py`, `_EVENT_AUTHORIZED_LAYERS` also lets `cartridge_release` change P2 and P3, so one new cartridge version can update its own gated-region text (P2) and time-band text (P3).
- **Decision:** Keep the behavior and record it as a SkeinLite deviation from Rule 2. P0 stays locked to `harness_release`. `EVENT_LAYER_AUTHORITY` still names P1 as the primary layer for `cartridge_release`.
- **Consequence:** A cartridge version bump re-caches P1–P3 in one logged event. The tripwire still halts on any unlogged change. A SkeinCore build that wants strict Rule 2 must split cartridge changes by layer or amend the Viewport Layers note.

---

## ADR-027 — Bounded Model Calls (Output Cap, Verbosity, Timeouts and No Timeout Retries)
- **Date:** 2026-11-30
- **Status:** `Achieved` (updates ADR-004)
- **Context:** Before Block 16a, OpenAI calls had no output cap, verbosity was fixed in code, the per-call timeout was 60 seconds, and any failure, including a timeout, was retried once. A timed-out request may already be running and billed, so a retry could bill twice.
- **Decision:** Every `/v1/responses` call carries `max_output_tokens` (default 2000, env `MAX_OUTPUT_TOKENS`; reasoning tokens count toward it), the verbosity from `MODEL_VERBOSITY` (`low` | `medium` | `high`, default `medium`) and a 120-second timeout (env `MODEL_TIMEOUT_S`). An invalid value for any of the three refuses startup. A reply that hits the cap keeps the text that arrived, drops an unclosed opening tag, ends with the harness-written line "(I stopped there — say "continue" for more.)" and is never re-sent for a missing closing tag; a capped reply with no text is a model error and commits nothing. Timeouts are never retried, whether they happen while connecting or while waiting for or reading the answer. The brief asked only for read timeouts; the Step 4 review accepted the stricter rule as the safe direction. Other connection errors and HTTP 429/500/502/503/504 keep their single retry. The last allowed tool round sends `tool_choice: "none"` with an unchanged tools list, so the model must answer and the cached prefix holds.
- **Consequence:** Every call is bounded in length and time, and a timed-out call is never paid for twice. A connect timeout that a retry might have rescued now shows the PWA's retry offer instead (ADR-022). Long answers need "continue", or `skein: long` once Block 16b lands. Guarded by P37 (`test_p37_every_model_call_is_bounded`). The code default model is unchanged (ADR-004).
- **Status update (2026-12-02):** A capped response never runs its tool calls (F2); when an `<emission>` or `<em>` tag has opened without closing, only the text after it is shown, and text before it is dropped, matching the tagged-reply contract (F3, decision E1A); no tag at all keeps the whole text; an empty result gives the length-limit error. Guarded by P40.
- **Status update (2026-12-04):** A cut-off reply keeps everything after the first opening tag, so a tag quoted inside the answer survives (F17); P41 also guards byte-identical tools lists, one-call failures and the per-exchange layout over a real lifecycle (F4, F5, F16).

---

## ADR-028 — Long Mode, Lock-Free Read-Only Commands and a Browser Wait Limit
- **Date:** 2026-12-01
- **Status:** `Achieved`
- **Context:** Block 16a capped every reply, so some answers need more room on request. Every `skein:` command waited behind the global `turn_lock`, so one member's slow reply also held up another member's instant readouts. The browser waited on a stuck request with no limit.
- **Decision:** `skein: long` raises the caller's cap to `LONG_OUTPUT_TOKENS` (default 6000) for their next chat turn only, restored whether the turn succeeds or fails; other members never see it. Commands marked `read_only` (they never write to the ledger or change shared state: `diagnostic`, `tools`, `notes`, `commands`) run before `turn_lock` on their own ledger connection; everything else stays inside the lock, and a command that starts writing must drop `read_only`. The PWA gives up on `/api/chat` after 150 seconds and shows the ADR-022 retry offer with the same `message_id`.
- **Consequence:** Readouts answer at once during another member's turn. A turn with several tool rounds can outlast the browser's wait; replying yes resends the same `message_id`, which waits for the running turn and returns its saved reply without a second model call. Guarded by P38.
- **Status update (2026-12-05):** Long mode is on the back burner until a parser seat can judge when a reply needs it (ADR-033).
- **Status update (2026-12-05):** Each server connection now has a 30-second limit for sending its request (`REQUEST_SOCKET_TIMEOUT_S`), and a browser that leaves before the reply is sent no longer prints an error report (F21, F12; guarded by P42). The limit applies to socket reads and writes, not to model time.

---

## ADR-029 — One User Message per Exchange So History Cache Reads Hit
- **Date:** 2026-12-01
- **Status:** `Achieved` (updates ADR-020)
- **Context:** F13 (2026-12-01, live v0.1.16 on gpt-6-luna): cached stayed at 2076 tokens (tools plus the developer message) on every turn, while about 6,800 history tokens were written to the cache each turn and never read. P4's bytes were proven identical across turns; all history blocks sat inside one user message with cache markers mid-message, and the provider's docs say reuse requires the whole rendered prefix to match without saying how parts inside one message are joined.
- **Decision:** Send each finished exchange as its own user message with one `input_text` block, and the live tail as a final, unmarked user message. Cache markers sit on the developer block and the last two exchange messages, always at a message end. The joined user texts must equal `moving_half` byte for byte. `skein/` is unchanged.
- **Consequence:** Each turn's request is the previous turn's request plus one exchange message and a new tail, so the next turn can read the cache at last turn's marker. The first exchange message changes when the history window drops 10 turns, causing one expected miss. Guarded by P39 (layout) and P31 (corrected). Closing receipt for F13: on pa_dev, cached reached 91–93% of input from the 3rd message on, with cache_write about one exchange, on both gpt-6.1-terra and gpt-6-luna (2026-12-01); the same check runs live after deploy.

---

## ADR-030 — Gated Regions Target P2 Only; P3 Holds the Active Time Band (SkeinLite Deviation)
- **Date:** 2026-12-04
- **Status:** `Decided` (enforcement planned for Block 19; not yet built)
- **Context:** The Viewport Layers note ("Where SkeinLite differs") gates content in P2 only and reserves P3 for the active time band (decision 11-26 G1A). The code does not enforce this yet: `skein/cartridge.py` accepts a gated region with `layer` "P2" or "P3", while `_EVENT_AUTHORIZED_LAYERS` in `skein/ledger.py` lets a `milestone` change only P2. Unlocking a P3-gated region would change P3 without an authorizing event, and the tripwire would halt the next turn. The live cartridge `pa_v1` has no gated regions, so the fault is latent. The Author flagged the missing ADR on 2026-12-03.
- **Decision:** SkeinLite reserves P3 for the active time band, changed only by `scene_change` (or by `cartridge_release`, per ADR-026). Gated regions must target P2, and milestones authorize P2 only. Block 19 makes the loader refuse a P3-gated region with a clear message. A future cartridge that needs P3 gates requires its own ADR.
- **Consequence:** Each frozen layer keeps one kind of content. Until Block 19 lands, a cartridge author could load a P3-gated region that halts on unlock; no shipped cartridge does.

---

## ADR-031 — Single-Seat Write Path: the Narrator Proposes Writes Through Tool Calls (SkeinLite Deviation from 2.1 Claim 4)
- **Date:** 2026-12-04
- **Status:** `Active` (the live write path)
- **Context:** The Skein 2.1 white paper's turn flow has a parser seat propose a structured change, a Schema Cage and validator commit, refuse or halt it, and the Narrator narrate only what already committed ("one door into state", Claim 4). SkeinLite has one model seat. The Narrator calls note tools (`save_note`, `remove_note`) that run in harness code, and the engine commits their events in the turn's atomic `append_batch` (ADR-017); lists replay from ledger events (ADR-021). There is no parser seat, Schema Cage, Insufficiency Gate or Escalation Ladder. Decision 11-27 L1A kept this write path and said it would be recorded as a deviation; checkpoint 3 tied that record to Block 17, which has not run. The Author flagged the missing ADR on 2026-12-03.
- **Decision:** Keep the Narrator-proposes-via-tools write path for SkeinLite. Writes still pass only through harness code and atomic commits, and a capped reply never runs its tools (ADR-027 status line, P40). Block 17 adds harness-owned receipts (decision 11-26 R1A), so the app shows what actually committed. The two-seat 2.1 flow stays the SkeinCore path.
- **Consequence:** Claim 4's liar test fails in SkeinLite by design: the model decides which writes to propose, and until Block 17's receipts land its prose can claim a change the ledger doesn't hold. This is the main reason SkeinLite is a practice deployment, not a Skein 2.1 Type A proof.
- **Status update (2026-12-05):** Under ADR-033, a parser seat may carry writes later; until one is built, this write path stands.
- **Status (2026-12-08, Block 17a, P45):** Receipts landed on the server: after each turn the harness reports what actually committed, computed from the ledger and sent in its own `receipts` field beside the reply, never inside model text; a reply that claims a change with nothing committed gets a harness-owned heads-up line. The page shows them in Block 17b.

---

## ADR-032 — This Project Stays SkeinLite: One Model Seat, No Parser Seat
- **Date:** 2026-12-04
- **Status:** `Active`
- **Context:** SkeinLite is the single-seat version of SkeinCore: one model seat, the Narrator, which also handles light non-narrative roles; SkeinCore runs two or more seats, including a parser (project instructions, section 0). ADR-031 records SkeinLite's single-seat write path as a deviation from 2.1 Claim 4, but no ADR said whether this project could grow a second seat. Decision 12-04 N1A settles that.
- **Decision:** This project stays SkeinLite. It keeps exactly one model seat, the Narrator, and adds no parser seat. SkeinCore remains a separate build; multi-seat work, including the 2.1 two-seat turn flow, belongs there.
- **Consequence:** ADR-031's write path is permanent for this project, and new features are designed for one seat, with code doing the rest. Claim 4's liar test and the parser and Schema Cage stay SkeinCore goals. Changing this needs a new ADR.
- **Status update (2026-12-04):** Decision 12-04 N3A: the one-seat rule also rules out background model calls; every model call happens inside a turn, through the Narrator seat. Tools stay Python-native where possible. Adding any other seat, including one for MCP work, needs a new ADR that changes this one.
- **Status update (2026-12-05):** Superseded by ADR-033 (decision 12-05 SL1A).

---

## ADR-033 — SkeinLite Allows a Second Seat, a Parser, Under Strict Limits (Supersedes ADR-032)
- **Date:** 2026-12-05
- **Status:** `Decided` (nothing built yet)
- **Context:** ADR-032 (2026-12-04) locked this project to one model seat. On 2026-12-05 PM reversed that (decision 12-05 SL1A): some jobs need a second, judging pass that one seat can't give cleanly, such as deciding when a reply should run long (long mode is shelved until then, ADR-028) and reading a person's profile. The Skein 2.1 white paper's turn flow already includes a parser seat (Claim 4); SkeinCore remains the separate multi-seat build.
- **Decision:** SkeinLite may run at most two model seats, the Narrator and a Parser; any further seat needs its own ADR. Only small or local models are used. Each turn runs one pass. The only model call outside a turn is `btw`: it runs after a commit, is read-only, has a daily cap, and its handoff is recorded in the ledger and removable by forget. The Parser comes after the Board (decision 12-05 SQ1A), and the Board's yes stays code-owned. Model rules (decision 12-05 MF1A): the code default becomes `gpt-6-luna`; startup refuses a model that isn't on a small-model list unless PM overrides it in `.env`; there is no per-household model setting. MF1A is built in its own slice, which adds ADR-004's status line and corrects the tests that pin the old default in their own commit.
- **Consequence:** SkeinLite now means small models and bounded passes, not one seat. Cost and latency stay bounded while the build gains a judging seat later. No code changes until the MF1A and parser slices land.
- **Status (2026-12-08):** `Decided`; "one pass per turn" settled (household contract C14): one pass means at most one Parser call, when that seat exists, then harness code and tools, then one Narrator reply, whose bounded tool rounds (ADR-027) are part of that one reply. A turn answered by harness-owned words alone (a gate reply or a command) makes no model call.

---

## ADR-034 — Household Content: Owned Lists and Notes, Live Shares and Expiring Board Snapshots
- **Date:** 2026-12-08. **Status:** `Decided` (nothing built yet).
- **Context:** Each signed-in person has a private thread and private lists (ADR-016, ADR-021). The household wants to pool information: lists and notes kept private, shared with named members, or committed to a board everyone sees (decisions 12-08 HC1A–HC5A, WK1A, NT1A, SH1A, RD1A, H5B). The Skein 2.1 white paper leaves shared worlds out; the Viewport Layers note says the board adds no layer.
- **Decision:** An item is a list or a note with one owner; only its owner changes it, and no one deletes another person's content. Its text lives only in the owner's `tool_call` events. Shares, board posts, pulls and confirmation gates are text-free events in the owner's ledger, holding sequence numbers, session ids as addresses and UTC times. A share shows the item as it is now; a board post shows it as it stood at the post's sequence number, rebuilt by replay; posts expire at 03:33 house time or after seven days, and reposting replaces the earlier post. Widening an audience needs the person's own yes, read by code against code-owned word lists; narrowing does not. Other people's items are read only on request: a read replays each member's verified ledger, keeps only what was shared with the reader or posted, and saves no copy of their words in the reader's ledger (this replaces decision 12-04 H6S-A); there is no automatic briefing. Forget removes text everywhere it was derived and refuses any turn whose forgetting would bring content back. No table or projection is added.
- **Consequence:** Each chain keeps one writer, and the ledger stays the only source of truth. Forget reaches shares and posts without copies to chase, and an expired post leaves the PA's context. Reading the board costs one replay per member, acceptable at household size (ADR-024). The model still proposes every write through a tool call (ADR-031); code owns confirmation, expiry and who may see what. What the PA already said to someone in its own reply stays in that person's history.

---

## ADR-035 — Public Release: The Whole History, Rewritten Once
- **Date:** 2026-12-25
- **Status:** `Decided` (the rewrite hasn't run yet)
- **Context:** The household PA goes public as a whole repo, history included (decisions 12-19 GM1B and GM3A; 12-25 CL1A). Some file versions, the commit metadata and one tag message carry the maintainer's personal details and place names from real use. None of that may reach the public copy, while the code, tests and decisions keep their meaning and the live server keeps running unchanged.
- **Decision:** The history is rewritten once, on a copy, from a swap list kept outside the repo. Personal names become "PM" in development text and "Fractal-Lens" in credits, household members become person1 and person2, and places become place1 and so on (decision 12-19 GM2A). Email addresses, account names, machine names, server addresses and cloud project IDs become neutral stand-ins. Every author, committer and tagger becomes Fractal-Lens with GitHub's no-reply address. Matches are whole words and never fall inside an IANA zone ID. `cartridges/pa_v1/blueprint.xml`, the P0 text in `skein/kernel.py` and LICENSE never change by one byte, so the cartridge hashes recorded in live ledgers keep verifying (P14). Only `main` and the release tags are published. The original history stays in a private, archived repo, and a commit map from old IDs to new ones is kept with the maintainer's records. A guard test fails if any tracked file holds a listed string; its list lives outside the repo too.
- **Consequence:** Every commit ID changes, but tag names don't. Some tests change wording but not meaning: P19 checks NOTICE for the new copyright name, and the sign-in fixtures use generic names. Checkouts made before the rewrite can't pull from the public repo, so the maintainer's PC clones it fresh. Deploys still ship a package built from a tag, so the server is untouched.

---

## ADR-036 — Outside Connectors Welcome; the Core Takes None
- **Date:** 2026-12-25
- **Status:** `Decided` (the contract tests ship before the public release)
- **Context:** Going public, the maintainer wants outside help with other model providers, local models included, and with other storage, without opening the core that keeps the app's guarantees (decision 12-18 EX1A, "with hard limit on core code"). ADR-001 and ADR-024 rule out other databases, ORMs and speed-only storage for SkeinLite; read alone, they would turn away any storage contribution.
- **Decision:** A pull request that adds a model connector (a new `NarratorSeat`, in `connectors/models/`) or a store (a new `LedgerStore`, in `connectors/stores/`) is welcome without asking first, if it passes the contract tests in `tests/contracts/` and keeps every promise in PROMISES.md. A connector may bring its own packages. The core in `skein/` takes no outside changes and stays the standard library plus `tzdata`. ADR-001 and ADR-024 still bind the core and the app as shipped: SQLite stays the reference store, and another store is something an operator opts into, never the default. CODEOWNERS and a check on pull requests hold the line around `skein/`.
- **Consequence:** CONTRIBUTING.md states these rules for contributors. The contract tests are the gate, so they must exist before the public release, and the store tests also cover the methods the app and `forget.py` call that `LedgerStore` doesn't list (`list_sessions`, `close`, `remove_raw`, `checkpoint_truncate`). `app.py` and `chat.py` build the OpenAI seat and the SQLite store directly, so the setting that picks a connector comes with the first one that passes. A connector that would weaken a promise fails its contract tests and is turned down, however useful it is.

---

## ADR-037 — Checks on Pull Requests Get No Secrets and No Write Access
- **Date:** 2026-12-25
- **Status:** `Active`
- **Context:** On a public repo, anyone can open a pull request, and the checks run on code that nobody has read yet. Contributors also sign a CLA (decision 12-22 CA1A). The usual way is a bot that answers strangers' pull requests and comments with a token that can write to the repo. The one planned here, CLA Assistant's GitHub action, was archived on 2026-03-23, and since 2026-12-02 GitHub blocks the trigger it needs, `pull_request_target`, in public repos unless the owner allows it.
- **Decision:** No workflow here gets write access, and none uses a trigger that gives a stranger's pull request or comment the repo's own rights (`pull_request_target`, `workflow_run`, `issue_comment`). One workflow, `checks.yml`, runs on ordinary pull requests with a token that can only read. It runs the tests. For everyone but the maintainer it also checks that nothing in `skein/` (ADR-036), nothing in `.github/` and not the guard's script changes, and that the CLA box in the description is ticked. That ticked line is the signature, one in each pull request, so there's no list to keep. The guard's private list (P49) is a secret that only a push to `main` can read. The guard's script alone runs with it, and Python's `-I` setting keeps that script from importing any other file in the repo.
- **Consequence:** A pull request runs its own copy of the workflow and of the tests, so one that edits `.github/`, `tests/` or `pyproject.toml` could turn its own checks green. That's why the maintainer reads the list of changed files before merging, and CODEOWNERS asks for the maintainer's review on everything. The repo is set to put a pull request's description into the merge commit, so each signature ends up in the history too.
