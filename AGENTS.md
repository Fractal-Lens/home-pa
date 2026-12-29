# For AI agents

You're probably here to review this repo, or to change it. This page has the map, the rules that must hold, and the odd-looking things that are on purpose. People can start with [README.md](README.md).

## What this is

A household assistant whose state all lives in one append-only SQLite ledger. For every message, plain Python replays that ledger, builds the whole prompt from it, calls a small model, and saves the turn in one transaction. The model writes the reply and asks for tools. The code decides what gets saved, and says so in a receipt.

The repo is `home-pa`, the app is Home Personal Assistant, and the package is `skein-harness`. The harness inside it is SkeinLite, or Skein for short.

## Run the checks

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m pytest -q
```

The tests need no API key and no network. `app.py` and `chat.py` call a paid model, so don't start them to try something. Give `SkeinEngine` a stand-in seat instead, as the tests do.

## Where things are

| Path | What's there |
| --- | --- |
| `skein/` | The harness: the ledger, the prompt, the turn. Standard library plus `tzdata`. It imports nothing from the rest of the repo. |
| `adapters/` | OpenAI, Google sign-in through Firebase, and `.env`. |
| `cartridges/pa_v1/blueprint.xml` | The persona, rules, tool list and times of day. |
| `app.py`, `web/` | The web server and its one page. |
| `chat.py` | The terminal chat. It uses its own database, `pa_dev.sqlite3`. |
| `forget.py`, `usage_report.py` | Erase a turn, and report the cost. |
| `tests/test_promises.py` | The tests for most of the promises, in number order. P21 is `test_p21…`. |
| `PROMISES.md` | Every guarantee, with the test that guards it. |
| `DECISIONS.md` | Every design decision. An entry's last dated status line is the one in force. |
| `README.md` | Settings, commands, what "private" means here, a word list, and the known gaps. |

## One turn, in the code

`POST /api/chat` in `app.py` checks the host, the origin and the sign-in, and answers read-only `skein:` commands on the spot. For anything else it takes that person's lock (`_lock_for`), gives the turn its own copy of the seat (`for_turn`), and calls `SkeinEngine.run_turn` in `skein/engine.py`:

1. `normalize` turns away bad text. Nothing is saved.
2. `replay_state` reads every entry of this session, checks the hash chain, and rebuilds the history and the lists. A `message_id` that's already saved returns its saved reply here, with no model call.
3. `resolve_band` finds the part of the day. If it moved on, a `scene_change` is staged in memory.
4. `_build_viewport` builds the five layers, and `assemble_viewport` checks the layer rules listed at the top of `skein/viewport.py`.
5. `verify_frozen_layers`, the tripwire, stops the turn if P0 to P3 changed and no logged event allows it.
6. `narrate_with_tools` calls the model. Tools run through a wrapper that holds their events, and any change to a list, in memory.
7. `append_batch` saves everything staged, plus the turn, in one transaction. `turn_receipts` then builds the receipts from what was saved.

## Rules that must hold

- **The ledger is append-only.** SQLite triggers refuse updates and deletes on it. Only text in `raw_pile` can be deleted, and the deletion is logged (P9, P27, P43).
- **A turn saves whole or not at all,** and a failed model call saves nothing (P1, P25).
- **The model never writes state.** Lists come from saved `tool_call` events, and receipts are built from the ledger, never from the model's words (P6, P45).
- **P0 to P3 change only with a logged event.** A changed cartridge or safety text also needs a new version number (P3, P14).
- **Finished turns in P4 are never rewritten,** and whatever changes each turn sits below them, or the provider's cache stops working (P29, P31, P39).
- **Nobody reaches another person's data.** Every request reads and writes one session's entries. Only the startup check and `forget.py`'s check for shared text look across sessions. With sign-in on, a session is an ID made from the person's account ID and `SESSION_SECRET`, and no email address is stored with it (P5, P34, P35). The text itself sits in `raw_pile`, which everyone shares. It's stored under its own hash, and read only through the hashes in one session's entries.
- **Every model call has limits:** output length, time, and four rounds of tools. A call that timed out isn't sent again (P12, P37).
- **Text from people, tools and the web can't change the rules.** It's passed along as data (P18).
- **`skein/` stays the standard library plus `tzdata`.**

## Code Review Rules

### Look hardest at

1. Ways for one person to read or change another's chat or lists.
2. State that's saved without an event, saved halfway, or shown in a receipt but never saved.
3. Races: the locks in `app.py` (one for each person, `turn_lock` for a seat without `for_turn`, and `session_init_lock`), the token cache, and the reads that skip the lock on purpose (`/api/history` and the read-only `skein:` commands).
4. Text that `forget.py` says it erased and that's still in the live database.
5. Secrets or tokens that reach a log, a reply, an error message or the ledger.
6. A change that moves something volatile above `</recent_turns>`.

### On purpose, so please don't report

- **One reply at a time for each person.** Two messages from the same person, say from a phone and a laptop, take turns, so the second one knows about the first (ADR-038).
- **Python's own `ThreadingHTTPServer`, with no framework.** It listens on `127.0.0.1` behind Caddy, and refuses any other address without a list of allowed accounts.
- **The hash chain has no key.** It catches damage, not forgery by someone who can write to the file, and the README says so.
- **The red "your lists didn't change" line goes by word rules** (`skein/claims.py`), so it misses some bluffs, and now and then it shows up when nobody claimed anything. It's only added to a turn in which no list changed, so what it says is true.
- **Every turn replays and checks the whole session.** That's linear in its length, and fine at household size (ADR-024).
- **No other database, no ORM and no cache tables in the core** (ADR-001, ADR-021, ADR-024).
- **`SKEIN_SPEC_VERSION` looks out of date.** It isn't the app's version. It names the design revision that the ledger format follows, and every entry is saved with it.
- **A reply that's missing its `<emission>` tags is still shown,** because asking again would cost a second paid call (ADR-014).

### Already known

README.md lists the known gaps, near its end. Report one only if it's worse than it says there.

### How to write it up

- Name the file and line, the rule or promise it breaks, and the steps or a failing test that shows it.
- Put anything that could lose data, leak data or cost money first. Skip style, naming and formatting.
- Never put a security problem in a public issue. [SECURITY.md](SECURITY.md) says where it goes.

## If you change code

- Outside pull requests don't change `skein/` or `.github/`. For a bug there, open an issue. [CONTRIBUTING.md](CONTRIBUTING.md) has the details, and says how to add a model or a store.
- Never edit a test that guards a promise just to make new code pass.
- Never commit `.env` or a `.sqlite3` file, and never try things out on `pa_chat.sqlite3`, the web app's database.
- Use made-up names in examples and test data: person1, person2, place1, and addresses at `example.com`.
- A new file goes on its folder's page too. `tests/test_docs.py` checks.
- Don't rewrite an entry in DECISIONS.md. Add a dated status line to it, or a new entry with the next number.
