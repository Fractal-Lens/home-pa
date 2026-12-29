# Home Personal Assistant

*Powered by Skein Harness*

**A small, text-only AI assistant for your household that you host yourself, where the code, not the model, keeps track of what happened.**

Everyone in the house signs in with Google and gets their own chat. It keeps your lists, checks the weather and the headlines, does date math, and every time it saves something, it shows you a receipt written by the app, not by the model.

My household has used it since late November 2026, on one small cloud server. It's young software, built test-first: every promise it makes has a test that can fail. Licensed under Apache-2.0.

<p><img src="web/sample-chat.png" width="560" alt="A sample chat. Under the first reply, two grey lines say what went on the list. The second reply says it crossed eggs off the list, and a red line under it says the lists didn't change."></p>

*A sample chat, with scripted replies. The small lines are receipts, written by the app and not the model. The grey ones say what happened on your lists. The red one usually shows up when you asked for a change, or the reply says there was one, and nothing changed.*

## What happens to one message

The yellow box is the model. Everything else is plain Python.

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 300, "rankSpacing": 26, "nodeSpacing": 26}}}%%
flowchart TD
    you(["You: add oat milk to groceries"])
    check["<b>Check it</b><br/>Is this person allowed in?<br/>Is the text clean?"]
    replay["<b>Replay the ledger</b><br/>It gives the chat so far,<br/>and the lists"]
    build["<b>Build the prompt</b><br/>Five layers. Stop if a fixed one<br/>changed for no logged reason"]
    model["<b>Ask the model</b><br/>It writes a reply,<br/>and can ask for tools"]
    tools["<b>Run the tools</b><br/>Lists, weather,<br/>headlines, dates"]
    save["<b>Save the turn</b><br/>All of it at once,<br/>or none of it"]
    reply(["The reply, with its receipt<br/>Added to groceries: oat milk"])
    you --> check --> replay --> build --> model --> save --> reply
    model <--> tools
    classDef model fill:#ffd866,stroke:#8a6d00,color:#1f1e1c
    class model model
```

The [`skein/`](skein/) page goes through it step by step, with the file that does each one.

## Where to look

| Click | What you'll find |
| --- | --- |
| [`skein/`](skein/) | **The harness.** It keeps the record, builds every prompt and checks every change. |
| [`cartridges/`](cartridges/) | **The assistant's character,** in one short file: persona, rules, tools and times of day. |
| [`adapters/`](adapters/) | **The plugs to the outside:** OpenAI and Google sign-in. |
| [`app.py`](app.py), [`web/`](web/) | **The web server and the page** people chat on. [`chat.py`](chat.py) is a chat in the terminal. |
| [`tests/`](tests/) | **More than 280 tests.** They need no key and no network. |
| [PROMISES.md](PROMISES.md) | **What it guarantees,** each with the test that guards it. |
| [DECISIONS.md](DECISIONS.md) | **Why it's built this way,** including what I tried and dropped. |
| [AGENTS.md](AGENTS.md) | **Pointing a review bot at this?** That page is for it: the map, the rules that must hold, and the odd-looking things that are on purpose. |

Each of those folders opens with a short page of its own. [Words this repo uses](#words-this-repo-uses) explains the names.

## Why I built it

I wanted to see what happens when the harness, not the model, holds the state.

In a lot of AI apps, the model carries the conversation and remembers things as best it can. Here the model owns nothing. Every turn, every saved item and every change is an event in a ledger the code keeps. Each turn, the harness rebuilds the conversation and the lists from that ledger and lays the prompt out in the same order every time. The idea in one line:

**The model proposes. The harness disposes.**

The model writes the replies and asks to use tools. Plain Python decides what gets saved, checks every change, and writes it down. If the model says "done!" and nothing changed, you'll know, because the receipt won't be there.

The rest follows from that one choice. The state is a single SQLite file, so it runs local-first: on your own computer or a small private server, with a record you can keep, inspect and erase. The prompt is laid out the same way every turn, so the provider can cache most of it, and small, inexpensive models are enough.

## Who it's for

- **A household, or just you,** who want an assistant that doesn't lose track, with its whole memory in one file you keep.
- **People who'd rather pay per use than per month.** It runs on small, inexpensive models, and a report script shows what each day cost.
- **Builders** curious how an AI app behaves when the harness, not the model, holds the state.

## What it does

- **A private chat for each person,** on a phone or a computer. Add it to your home screen and it works like an app.
- **Lists and notes.** Say "add oat milk to groceries" and it's saved. The reply carries the app's own receipt.
- **Weather, headlines, time and dates.** Current weather and the forecast, top headlines, "what day is the 3rd?", "how many days until…?"
- **Costs you can see.** A script reports tokens and estimated spend per day.
- **Forgetting.** The person running the server can erase what was said in any past turn without breaking the record.

It doesn't schedule events, set alarms or send reminders. That's on purpose: it does a few things and does them reliably.

Commands that start with `skein:` run without calling the model at all. Send `skein: commands` to see them.

## Try it on your computer in five minutes

You need Python 3.12 or newer and an [OpenAI API key](https://platform.openai.com/api-keys).

```bash
git clone https://github.com/Fractal-Lens/home-pa && cd home-pa
python3 -m venv .venv && source .venv/bin/activate && pip install -e .
echo "OPENAI_API_KEY=<your-openai-key>" > .env && python chat.py
```

Put your key in place of `<your-openai-key>` first. That opens a chat in your terminal, with its own test database, `pa_dev.sqlite3`. On Windows, run the same lines in Git Bash, with `python` in place of `python3` and `source .venv/Scripts/activate` in place of `source .venv/bin/activate`.

For the web version, run `python app.py` and open http://127.0.0.1:8000. On your own computer, sign-in is off, it runs as a single user, and it keeps its history in `pa_chat.sqlite3`.

**To use another OpenAI model,** put its exact name in both `OPENAI_MODEL` and `MODEL_OVERRIDE` in `.env`. The app refuses to start on a model that isn't on its small-model list unless you do.

**No key yet?** After the first two lines, run the tests instead. They need no key and call no model:

```bash
pip install -e ".[dev]" && python -m pytest -q
```

## Put it online for your household

Follow **[LAUNCH_GUIDE.md](LAUNCH_GUIDE.md)**. It's the setup my household runs: one small Linux server, Caddy for HTTPS, Google sign-in through Firebase, and a list of the email addresses allowed in. Every step tells you what to paste and what you should see.

## What "private" means here

- **Members can't see each other's chats or lists.** Each person's history is filed under an ID made from a secret only the server holds. No email address is stored with it.
- **Whoever runs the server can read the database.** It's a file on their machine. Run it for people who trust you, and tell them.
- **Messages go to the model provider** (OpenAI today) to get a reply.
- **Weather and headline lookups go out too.** Weather comes from Open-Meteo and headlines from Google News. They get the place or the search words, not your account or your chat.
- **Erasing is an admin step.** The person running the server uses `forget.py`. There's no delete button in the app yet, and backups taken earlier still hold what was erased. The record also keeps a fingerprint of the erased text, so someone with the file could test a guess at what it said.
- **The record catches corruption, not forgery.** A hash chain catches accidental damage and broken links. It won't stop someone with direct access to the file from rewriting it.

## How it works

- **The same well-ordered prompt every turn.** It's built in five layers. The stable part (rules, persona, user profile and part of the day) changes only through logged events, and finished turns are only ever added to, never rewritten, so the provider can cache both. Lately, 82 to 88% of the input comes from cache.
- **An append-only ledger.** Every turn is written to a hash-chained SQLite record. History and lists are rebuilt from it, so what the app knows is exactly what happened.
- **Small and plain.** The core is the Python standard library plus `tzdata`. No database server, no web framework, no other runtime packages. The web server is Python's own `ThreadingHTTPServer`, on purpose: it sits behind Caddy and serves one household.
- **Promises with tests.** Every guarantee is listed in [PROMISES.md](PROMISES.md) with the test that guards it. Every design decision, including the ones I reversed, is in [DECISIONS.md](DECISIONS.md).
- **Small models only.** It refuses to start on a model that isn't on its small-model list, unless you name one on purpose.

### Words this repo uses

The code has a few names of its own. This is what they mean.

| Word | What it means |
| --- | --- |
| **Harness** | The code in `skein/`. It keeps the record, builds every prompt and checks every change. |
| **App** | Everything around the harness: `app.py` (the web server), `chat.py` (the terminal chat), `adapters/` (OpenAI and Google sign-in), `web/` (the page) and the cartridge. |
| **Cartridge** | The one file that makes the harness this assistant: its persona, rules, tool list and times of day. It's `cartridges/pa_v1/blueprint.xml`. |
| **Seat** | A place where a model plugs in. This app has one, the **Narrator**, which writes the replies. |
| **Viewport** | The whole prompt for one turn, built fresh each time in five layers, P0 to P4: the harness's safety rules, the cartridge's persona and rules, the user profile, the part of the day, and last the conversation with the new message. |
| **Layer rules** | Eight rules every viewport follows. They're listed at the top of `skein/viewport.py`, and the code cites them by number. |
| **Frozen half, moving half** | P0 to P3, which stay the same to the byte until a logged event changes them, and P4, which grows with every turn. |
| **Tripwire** | The check that stops a turn if the frozen half changed without a logged event. |
| **Gated region** | A piece of a cartridge that stays out of the prompt until a logged event, a **milestone**, unlocks it. |
| **Time band** | A part of the day with its own tone. In the code, `Chronos` is the UTC clock and `Morpheus` is the schedule of bands. |
| **Ledger** | The append-only record in SQLite. Each entry carries the hash of the one before it. |
| **Raw pile** | The table that holds the words themselves, apart from the ledger, so that they can be erased without breaking the record. |
| **Receipt** | The line under a reply that says what happened on your lists. The harness writes it from the ledger. |
| **Emission** | The part of the model's answer that's meant for you. The model puts it inside `<emission>` tags. |
| **House XML** | The one strict way this code writes XML, so that the same content always gives the same bytes and the same fingerprint. |
| **P1 to P51** | The promises in PROMISES.md. (The layers P0 to P4 share the letter. "Layer" or "viewport" nearby means the layer.) |
| **ADR-001 and up** | The decisions in DECISIONS.md. |
| **Locked test** | A test that guards a promise. It's never edited just to make new code pass. |

## Bring your own model or storage

Today it talks to OpenAI and stores to SQLite. I'd love pull requests that add other model providers, local models included, or other storage, as connectors in `connectors/models/` and `connectors/stores/`. A model provider plugs in behind the `NarratorSeat` interface and a store behind `LedgerStore`. The core in `skein/` takes no outside changes and stays the standard library plus `tzdata`.

There's no setting that picks a connector yet, because the app builds the OpenAI seat and the SQLite store itself. I'll add one with the first connector that passes the contract tests in `tests/contracts/`, the same tests the OpenAI seat and the SQLite store pass. [CONTRIBUTING.md](CONTRIBUTING.md) has the details.

A local model behind a server that speaks OpenAI's Responses API may already work without a connector. Set `OPENAI_API_BASE` to its address, both `OPENAI_MODEL` and `MODEL_OVERRIDE` to its name, and `OPENAI_API_KEY` to any placeholder if the server doesn't check keys. I haven't tested it, so if you do, tell me how it went.

## Reference

### Settings

Settings go in `.env` in the app's folder, or in the environment. [`.env.example`](.env.example) is a template with all of them. On your own computer, `OPENAI_API_KEY` is the only one you need. Bad values for the token caps, the timeout, the verbosity, the cache markers and the cache lifetime are refused at startup.

| Setting | Default or example | Needed | What it does |
| --- | --- | --- | --- |
| `OPENAI_API_KEY` | `sk-...` | Always | Your OpenAI API key. |
| `OPENAI_MODEL` | `gpt-6-luna` | No | The model. It must be on the small-model list unless `MODEL_OVERRIDE` names it. |
| `MODEL_OVERRIDE` | unset | No | Allows one model that isn't on the small-model list. Must match `OPENAI_MODEL` exactly. |
| `OPENAI_API_BASE` | `https://api.openai.com/v1` | No | Another address that speaks OpenAI's Responses API. |
| `OPENAI_SERVICE_TIER` | `default` | No | OpenAI's speed tier. |
| `OPENAI_CACHE_MARKERS` | `auto` | No | Explicit prompt-cache markers: `auto`, `on` or `off`. |
| `OPENAI_CACHE_TTL` | `30m` | No | How long the prompt cache lives: `30m` or `12h`. |
| `MAX_OUTPUT_TOKENS` | `2000` | No | The output cap per call, reasoning included. |
| `LONG_OUTPUT_TOKENS` | `6000` | No | The cap for one reply after `skein: long`, in the web app. |
| `MODEL_VERBOSITY` | `medium` | No | `low`, `medium` or `high`. |
| `MODEL_TIMEOUT_S` | `120` | No | Seconds before a model call times out. Timeouts aren't retried. |
| `ALLOWED_EMAILS` | `you@example.com,them@example.com` | With sign-in | The Google accounts allowed in. Required for `--require-auth`, any bind that isn't local, or `ALLOWED_HOSTS`. |
| `ALLOWED_HOSTS` | `pa.example.com` | Behind a proxy | The hostnames the app answers to, besides localhost. Setting it requires `ALLOWED_EMAILS`, so sign-in is on. |
| `SESSION_SECRET` | a long random string | With sign-in | The key behind each person's private session ID. Never change it once the app is in use. |
| `AUTH_PROVIDER` | `firebase` | No | The sign-in provider. Firebase is the one that works today. |
| `FIREBASE_WEB_API_KEY` | from Firebase | With sign-in | The Firebase web app's API key. |
| `FIREBASE_PROJECT_ID` | `<project>` | With sign-in | The Firebase project. The sign-in page uses it. |
| `FIREBASE_APP_ID` | from Firebase | Recommended | The Firebase web app's App ID. |
| `FIREBASE_AUTH_DOMAIN` | `<project>.firebaseapp.com` | No | The sign-in domain. It defaults to `<project>.firebaseapp.com`. Set it to your own address for home-screen sign-in. |

**Time zone.** The house time zone lives in the cartridge, `cartridges/pa_v1/blueprint.xml`, and is `America/Los_Angeles` by default. If you change it after people have chatted, also raise the cartridge's `version` in the same file, or the app refuses to start. That check protects existing history.

### Chat commands

These never call the model.

- `skein: diagnostic` shows the model, the cartridge version and your private session ID, which starts `sess_u_` when sign-in is on.
- `skein: notes` shows your saved lists.
- `skein: tools` lists the tools the model can use.
- `skein: long` raises the output cap for your next reply in the web app.
- `skein: commands` lists them all.

### Admin scripts

Run these from the app's folder. Take the session ID from `skein: diagnostic`. With sign-in off, it's `sess_local_pa_default`.

```bash
python usage_report.py --db pa_chat.sqlite3 --session <session-id> --days 7
```

That reports tokens and estimated cost per day. Use `--days 0` for all time, and check the prices at the top of `usage_report.py` against your provider's current pricing.

```bash
python forget.py --db pa_chat.sqlite3 --session <session-id> --find "some phrase"
```

That finds the turn. Run it again with `--turn <n>` in place of `--find` to see what forgetting it would change, then add `--yes` to erase it. Erased text replays as `[removed]`, and the hash chain stays whole. It refuses a turn whose forgetting would bring back something you removed, and tells you which turn to forget first.

### Home-screen sign-in

Opened from a phone's home screen, Google sign-in uses a redirect instead of a pop-up. On your own address, that needs three things, and the launch guide's steps 7, 8 and 9 set them up:

1. `FIREBASE_AUTH_DOMAIN` (Firebase's `authDomain`) set to your own address.
2. Caddy proxying `/__/auth/*` to `https://<project>.firebaseapp.com`, with `header_up Host {upstream_hostport}`.
3. `https://<address>/__/auth/handler` added as an authorized redirect URI on the OAuth web client.

---

## Under the hood: a testbed for Skein

Home Personal Assistant is the first app built on **SkeinLite**, the light edition of **SkeinCore**, the full version, which isn't public. SkeinLite keeps the rules tight: at most two model seats, small or local models only, and one pass per turn. An app plugs in as a **cartridge**, a single file holding its persona, rules and tool list, and the harness checks that file's fingerprint every time it starts.

A household is a great proving ground. People come back every day, they notice when the assistant forgets or makes something up, and privacy between them matters. Memory, saving, time, who's talking: the harness has to get every one of those right, not the model. That's what Skein is built to show.

**Next for the assistant:** a shared household board, where anyone can post a list for everyone and posts expire on their own, and a second model seat that reads each request before the main one answers. Both are designed and not built yet.

---

## Where Skein came from: characters in games

Skein didn't start as a home assistant. I designed it to run **characters in games**, and that's still where it's headed.

You can see it in the names. The model's seat is the **Narrator**, your message is `<player_input>`, and an app is a **cartridge**. My plan for proving it out has three small builds: **one character, a small dungeon, and a classifier.** The assistant isn't one of them. It's a practice run of the same ideas, built first because people would use it every day.

Here's why the pattern fits game characters:

- **A secret the model never sees can't leak.** A character can't spoil the twist or hand over the password if the harness never put it in the prompt. Leaving it out entirely is stronger than telling a model "don't reveal this."
- **The model proposes, the game decides.** A character can offer to unlock the door. The game's code decides whether the door opens, and the ledger records that it did.
- **The ledger is a save file.** Every event can be replayed, so what a character remembers is exactly what happened. You can audit it, rewind it and pick up from any point.
- **Frozen layers don't drift.** The character sheet and the world's rules live in the frozen half of the prompt, so a personality doesn't wander after a hundred turns, and the cache keeps long sessions cheap.
- **Cartridges are game modules.** Swap one file and the same harness runs a different world.

**Where I want to take it:**

- **A three-room dungeon with backtracking,** where only the room you're standing in is loaded into the prompt, the way a game engine only draws what you can see.
- **A text RPG** whose party members and shopkeepers keep their stories straight across sessions.
- **A visual novel** whose cast runs headless on the harness, with the scenes drawn on top.
- **A point-and-click adventure in the old style,** where you can talk to anyone in plain language and the puzzle logic stays in code.

None of these are built yet. If any of them sound like your kind of project, open an issue and say hi.

## Known gaps

- **There's no one-click install yet.** Trying it takes a terminal and Python, and putting it online means following the [launch guide](LAUNCH_GUIDE.md) step by step. An easier setup is planned, once more of the features are in.
- **One reply at a time for the whole household.** If two people send a message at the same moment, the second waits for the first reply. Per-person queues are planned.
- **One sign-in problem isn't explained well yet.** If the server can't reach Google, the page says your sign-in is invalid or expired. Wait a minute, then try again. If an account is refused, the page says which one it was, so check that `ALLOWED_EMAILS` has its exact address.
- **The red "your lists didn't change" line goes by word rules.** It can miss a reply that only hints at a change, and now and then it shows up when nobody claimed one. Trust the receipt: if there isn't one, nothing changed.
- **Relative days in a note go stale.** A note that says "dentist tomorrow" still says tomorrow next week, because the assistant isn't told when it was saved. Put the date in the note.
- **Three checks for cartridge authors aren't finished.** The core doesn't yet refuse a region gated in layer P3, and unlocking one stops the next turn. The check that keeps a gated region's text out of the persona layer can miss text with `&`, `<` or `>`, and can wrongly refuse a very short region. And renaming a time band in a cartridge upgrade makes `skein: diagnostic` fail for each person until they send a message. The bundled cartridge has no gated regions and renames nothing, so this only matters if you write your own.

## License and credits

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

Contributions are welcome under a short [contributor license agreement](CLA.md): you keep your copyright. Start with [CONTRIBUTING.md](CONTRIBUTING.md). To report a security problem, see [SECURITY.md](SECURITY.md).

Weather data comes from [Open-Meteo](https://open-meteo.com/) (CC BY 4.0), whose free service is for non-commercial use. Headlines come from Google News's public feed, for personal reading. To run this for a business, swap in other sources.

Designed and specified by me, Fractal-Lens. AI coding models drafted the code under my direction, test-first, and every change was reviewed before it merged.
