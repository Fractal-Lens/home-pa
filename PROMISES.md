# Promise Index (P1–P43)

Every behavioral promise in SkeinLite is guarded by a real automated test in [`tests/test_promises.py`](tests/test_promises.py).

| ID | Promise | Guarding Test(s) in `tests/test_promises.py` |
| --- | --- | --- |
| P1 | A failed model call never becomes a saved reply or mutates notes/ledger | `test_p01_failed_model_call_never_becomes_saved_reply` |
| P2 | Normal conversation can never lock a session; startup refuses session IDs appearing in frozen P0–P3 | `test_p02_normal_conversation_containing_session_id_never_locks_session` |
| P3 | Upgrading the harness kernel logs `harness_release` automatically and never locks existing sessions | `test_p03_upgrading_harness_kernel_logs_harness_release_and_keeps_working` |
| P4 | Every new session records initial `harness_release` and `cartridge_release` at the start | `test_p04_new_session_records_harness_and_cartridge_releases_at_start` |
| P5 | Only allowed household accounts and permitted hosts/origins/JSON requests can talk to the server | `test_p05_server_rejects_non_json_foreign_host_and_unauthenticated_public_bind` |
| P6 | Lists come strictly from the ledger per session with one Unicode/whitespace matching rule | `test_p06_tool_calls_recorded_in_ledger_and_notes_rebuild_from_ledger` |
| P7 | Errors shown match reality; retries clear stale errors and integrity errors exit/respond cleanly | `test_p07_retry_clears_last_error_and_integrity_error_returns_clear_http_response`, `test_p07_chat_cli_startup_integrity_error_exits_cleanly` |
| P8 | Bad input is rejected cleanly (16 KB limit in ingress and HTTP body) without touching the ledger | `test_p08_bad_input_rejected_cleanly_and_16kb_limit_enforced_both_places` |
| P9 | The SQLite ledger stays append-only, safe under concurrency, idempotent, and cleanly backup-verifiable | `test_p09_sqlite_ledger_durability_concurrency_idempotency_and_online_backup` |
| P10 | Ledger tamper claims in docs and code stay honest (catches corruption, not unkeyed recomputation) | `test_p10_tamper_claims_in_docs_and_ledger_are_honest` |
| P11 | P4 exposes exact history window counts below `</recent_turns>` and P1 forbids bluffing about omitted history | `test_p11_viewport_exposes_exact_history_window_metadata_and_memory_guidance` |
| P12 | Tool loops are bounded by a hard round cap and return an honest message on cap hit | `test_p12_runaway_tool_loop_hits_hard_cap_and_returns_honest_message` |
| P13 | World time requires `tzdata` and handles Southern Hemisphere DST and unlisted IANA zones | `test_p13_world_time_requires_tzdata_and_handles_southern_hemisphere_dst_and_unlisted_zones` |
| P14 | Editing the cartridge or kernel without a version bump is caught at startup, never mid-chat | `test_p14_startup_catches_unbumped_cartridge_and_kernel_edits_and_allows_bumped_and_band_shifts` |
| P15 | The server refuses to serve any non-loopback `ALLOWED_HOSTS` without `ALLOWED_EMAILS` | `test_p15_server_refuses_public_allowed_hosts_without_email_allowlist` |
| P16 | Refusals and empty replies are never retried or replaced with offline text; 429/5xx back off; 500s return clean JSON | `test_p16_refusal_empty_reply_service_tier_retry_backoff_and_server_500` |
| P17 | Local time, calendar dates, and Morpheus tone bands follow the cartridge's IANA timezone and DST with full 24h coverage | `test_p17_household_timezone_dst_and_band_coverage` |
| P18 | Tool results and web text are untrusted data, live cartridge has no test markers, snapshot exporter blocks secrets, and HTTP 409 stays friendly | `test_p18_kernel_trust_boundary_live_cartridge_clean_secret_export_and_friendly_409` |
| P19 | The repo ships the complete unmodified Apache 2.0 `LICENSE`, `NOTICE`, and `pyproject.toml` license-files | `test_p19_full_apache_license_and_notice_files` |
| P20 | PWA static routes serve safely, `/api/*` sends `Cache-Control: no-store`, history paginates, and `sw.js` never caches `/api/` | `test_p20_pwa_assets_headers_no_store_and_history_pagination` |
| P21 | A resend with the same `message_id` after commit returns the saved reply with no new seat call, and exactly one turn commits (provider billing when the seat succeeds but the save fails is unmeasured) | `test_p21_resend_after_commit_returns_saved_reply_and_commits_once` |
| P22 | Webpage fetching blocks SSRF redirects, non-global and IPv4-mapped IPv6 targets, and fails closed on DNS errors | `test_p22_webpage_ssrf_blocks_redirects_and_ipv4_mapped_ipv6` |
| P23 | Missing emission tags never trigger a second paid call when fallback is on; `skein:` commands are case-insensitive and handle unknowns locally | `test_p23_no_second_call_for_untagged_fallback_and_forgiving_commands` |
| P24 | `GET /api/history` never waits behind an in-flight turn, and seat errors remain scoped to their own request | `test_p24_history_never_waits_for_slow_turn_and_errors_stay_scoped` |
| P25 | Multi-event turns commit atomically via `append_batch` or roll back completely with zero partial entries | `test_p25_turn_commits_atomically_via_append_batch_or_rolls_back_completely` |
| P26 | Lists live solely in the ledger (no `pa_notes` table created in fresh DBs) and `skein: notes` prints them locally with zero model calls | `test_p26_notes_live_only_in_ledger_and_skein_notes_prints_them_locally` |
| P27 | Sensitive chat/tool text lives in content-addressed `raw_pile` so `forget.py` erases turns cleanly with tombstones and an unbroken chain | `test_p27_raw_pile_removable_text_unbroken_chain_and_forget_cli` |
| P28 | Every committed turn records inline numeric token usage (including `cache_write_tokens`), and `usage_report.py` totals daily tokens and cost | `test_p28_every_turn_records_usage_and_usage_report_totals_correctly` |
| P29 | P4 carries local date, weekday, time, timezone, and `since_last_message` below `</recent_turns>`, and past turns keep immutable `at=` timestamps | `test_p29_p4_clock_fields_elapsed_time_and_timestamped_turns` |
| P30 | Active history holds up to 30 turns, evicts 10 turns at a time (`T=31`, `T=41`) or earlier under the 30k-token cap, with single-turn fallback | `test_p30_chunked_history_eviction_size_cap_and_giant_turn_fallback` |
| P31 | OpenAI requests send P0–P3 in a developer message, history as one user message per finished exchange with the live tail last, and explicit cache markers on the developer block and the last two exchanges | `test_p31_openai_developer_packaging_turn_blocks_and_cache_markers` |
| P32 | Live cartridge v1.9.0 includes `r_plain_text`, `r_time`, updated window rules, and `retry_offer`, upgrading cleanly from v1.8.0 ledgers | `test_p32_cartridge_v190_rules_retry_offer_and_clean_upgrade_from_v180` |
| P33 | Failed messages offer conversational yes-to-retry with no buttons, caching `ui.retry_offer` offline and deduplicating resends by `message_id` | `test_p33_yes_to_retry_no_buttons_and_idempotent_resend` |
| P34 | Auth derives a private HMAC-SHA256 session per signed-in user (requiring `SESSION_SECRET`), isolates threads/lists/commands, and uses `pa_dev.sqlite3` in `chat.py` | `test_p34_per_user_private_sessions_isolation_session_secret_and_chat_dev_db` |
| P35 | Auth runs behind a plug-in interface (`firebase` + `internet_identity` placeholder) with a SHA-256 `TokenCache`, live `ALLOWED_EMAILS` gate, and standalone redirect sign-in | `test_p35_pluggable_auth_token_cache_and_homescreen_signin` |
| P36 | Review hardening: dedup resends never show stale errors, `skein: diagnostic` reads caller's own ledger usage, `remove_raw` is reference-counted, startup checks every session, JWT `exp` parses on identity-toolkit fallback, and sign-in/sign-out UI cleans up safely | `test_p36_review_fixes_stale_error_per_user_diag_safe_forget_startup_and_jwt_exp` |
| P37 | Every model call is bounded (output token cap, verbosity/timeout env validation, capped-reply formatting, no retry on timeout, and `tool_choice="none"` on final tool round) | `test_p37_every_model_call_is_bounded` |
| P38 | Long mode is per person and lasts one reply; read-only commands never wait; a resend never runs a turn twice; browser aborts `/api/chat` after 150 s into the retry flow | `test_p38_long_mode_and_read_only_commands_never_wait` |
| P39 | History is sent as one user message per finished exchange, append-only across turns, with every cache marker at the end of its message and the live tail alone and unmarked, so the next turn can read the cache | `test_p39_history_is_sent_one_message_per_exchange_so_cache_reads_hit` |
| P40 | A reply cut off at the length limit never runs a tool, and never shows a raw `<emission>` tag or the text before it | `test_p40_capped_replies_never_run_tools_or_show_raw_tags` |
| P41 | A cut-off reply drops only the text before its first opening tag; tools lists stay byte-identical across rounds; a non-network error or a capped untagged reply makes one call; the per-exchange layout holds over a real lifecycle | `test_p41_cutoff_tags_and_test_strength` |
| P42 | A browser that hangs up before the reply is sent causes no error report; a client that stalls while sending its request is dropped after a time limit; the page gives up after 150 s and offers to resend the same message | `test_p42a_client_hangup_is_quiet`, `test_p42b_stalled_client_is_dropped`, `test_p42c_page_gives_up_and_resends_same_message` |
| P43 | Forgetting a turn leaves its text in neither the database file nor its `-wal` file; forget refuses a turn whose forgetting would bring a removed note back and says which turn to forget first; and the dry run lists other turns that still mention the forgotten item | `test_p43a_forget_leaves_no_text_on_disk`, `test_p43b_forget_refuses_to_bring_removed_item_back`, `test_p43c_dry_run_lists_other_turns_mentioning_the_item` |
