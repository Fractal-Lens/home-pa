# Architectural Decision Ledger (SkeinLite)

> **Ledger Rules**
> - **Append-only:** Never delete historical entries.
> - **Status updates:** Only append new numbered decisions (`ADR-NNN`) or append a dated status update line to an existing entry.
> - **Allowed statuses:** `Achieved`, `Active`, `Rejected`, `Superseded`, `Pending`.
> - **Read-before-change:** Always read `DECISIONS.md` before changing storage, hosting, auth, model configuration, or viewport layer behavior.

---

## ADR-001 — Firestore Ledger & Serverless Hosting (Cloud Run / Cloud Functions)
- **Date:** 2026-11-23
- **Status:** `Rejected` (superseded by ADR-002)
- **Summary:** Early plan to move the ledger into Firebase Firestore (`adapters/firestore_ledger.py`, `firestore.rules`) on a serverless host. Dropped because single-household SQLite is simpler, avoids per-read replay billing, eliminates Firestore security-rule exposure, and requires a persistent local disk. Never re-introduce Firestore, another database, an ORM, Cloud Run, Cloud Functions, or container setups without asking first.

---

## ADR-002 — SQLite on a Single Compute Engine e2-micro VM
- **Date:** 2026-11-23
- **Status:** `Active` (code achieved; VM deploy & backups pending in ADR-011)
- **Summary:** *(Preserves original `2026-11-23 — SQLite on a Compute Engine e2-micro` decision.)* SkeinLite stays on a single local SQLite file (`pa_chat.sqlite3`) holding both the append-only hash-chained ledger (`ledger_entries`, `ledger_idempotency`) and the disposable, per-session `pa_notes` projection (rebuilt from the ledger on startup and synced on commit, with atomic in-memory staging so failed turns never mutate history or notes). Hosted on a single always-on Google Compute Engine `e2-micro` VM (`region`, Oregon) binding `127.0.0.1:8000` behind Caddy (HTTPS) and managed by `systemd`. App code stays portable to any small Linux server; only `deploy/` and backup upload scripts may reference Google services.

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

---

## ADR-007 — Native PWA Served Directly by SkeinLite
- **Date:** 2026-11-23
- **Status:** `Achieved`
- **Summary:** SkeinLite serves its own minimal installable PWA (`web/index.html`, `manifest.webmanifest`, `sw.js`, allow-listed icons) on a single origin behind Caddy, with an explicit static offline shell, `Cache-Control: no-store` on all `/api/` routes, strict `Host` and `Origin` checks, paginated history (`50` default / `200` max), and `message_id` retry deduplication. A separate multi-bot PWA shell is deferred unless multiple independent SkeinBots need one launcher later.

---

## ADR-008 — Household Authentication Provider (Keep Firebase Auth vs. Remove Firebase Completely)
- **Date:** 2026-11-23
- **Status:** `Pending` (currently implemented with Firebase Authentication + `ALLOWED_EMAILS`)
- **Summary:** Today Firebase is used strictly for Google Sign-In token verification (`adapters/firebase_auth.py`), with startup guards refusing to boot without `ALLOWED_EMAILS` whenever `--require-auth`, `ALLOWED_HOSTS`, or a non-loopback bind host is configured. Pending decision: confirm keeping Firebase Authentication strictly for sign-in, or replace it with direct Google OAuth / non-Firebase auth to remove Firebase from the stack completely.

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

---

## ADR-011 — Compute Engine VM Deployment & Nightly Verified SQLite Backups
- **Date:** 2026-11-23
- **Status:** `Pending`
- **Summary:** Create `deploy/` assets for the `e2-micro` VM: Caddy HTTPS reverse proxy configuration, `systemd` service unit running `app.py --require-auth` on `127.0.0.1:8000`, 1 GB swap setup, and a nightly backup script using SQLite's online backup API (`sqlite3.Connection.backup()`) that runs `verify_chain` on the backup before uploading to Cloud Storage (Block 9).
