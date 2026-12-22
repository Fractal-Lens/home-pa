# SkeinLite Home PA

**A small AI assistant for your household that you host yourself, where the code, not the model, keeps track of what happened.**

Everyone in the house signs in with Google and gets their own chat. It keeps your lists, checks the weather and the headlines, does date math, and every time it saves something, it shows you a receipt written by the app, not by the model.

My household has used it since late November 2026, on one small cloud server. It's young software, built test-first: every promise it makes has a test that can fail. Licensed under Apache-2.0.

## Why I built it

I wanted to see what happens when the harness, not the model, holds the state.

In a lot of AI apps, the model carries the conversation and remembers things as best it can. Here the model owns nothing. Every turn, every saved item and every change is an event in a ledger the code keeps. Each turn, the harness rebuilds the conversation and the lists from that ledger and lays the prompt out in the same order every time. The idea in one line:

**The model proposes. The harness disposes.**

The model writes the replies and asks to use tools. Plain Python decides what gets saved, checks every change, and writes it down. If the model says "saved!" and nothing was saved, you'll know, because the receipt won't be there.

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
git clone https://github.com/fractal-lens/skein && cd skein
python -m venv .venv && source .venv/bin/activate && pip install -e .
echo "OPENAI_API_KEY=sk-your-key-here" > .env && python chat.py
```

That opens a chat in your terminal. On Windows, activate with `.venv\Scripts\activate` instead of the `source` command.

For the web version, run `python app.py` and open http://127.0.0.1:8000. On your own computer, sign-in is off and it runs as a single user.

## Put it online for your household

Follow **[LAUNCH_GUIDE.md](LAUNCH_GUIDE.md)**. It's the setup my household runs: one small Linux server, Caddy for HTTPS, Google sign-in through Firebase, and a list of the email addresses allowed in. Every step tells you what to paste and what you should see.

## What "private" means here

- **Members can't see each other's chats or lists.** Each person's history is filed under an ID made from a secret only the server holds. No email address is stored with it.
- **Whoever runs the server can read the database.** It's a file on their machine. Run it for people who trust you, and tell them.
- **Messages go to the model provider** (OpenAI today) to get a reply.
- **Erasing is an admin step.** The person running the server uses `forget.py`. There's no delete button in the app yet.
- **The record catches corruption, not forgery.** A hash chain catches accidental damage and broken links. It won't stop someone with direct access to the file from rewriting it.

## How it works

- **The same well-ordered prompt every turn.** It's built in five layers. The stable part (rules, persona, the person, the time of day) changes only through logged events, so the provider can cache it. Lately, 82 to 88% of the input comes from cache.
- **An append-only ledger.** Every turn is written to a hash-chained SQLite record. History and lists are rebuilt from it, so what the app knows is exactly what happened.
- **Small and plain.** The core is the Python standard library plus `tzdata`. No database server, no web framework, no other packages.
- **Promises with tests.** Every guarantee is listed in [PROMISES.md](PROMISES.md) with the test that guards it. Every design decision, including the ones I reversed, is in [DECISIONS.md](DECISIONS.md).
- **Small models only.** It refuses to start on a model that isn't on its small-model list, unless you name one on purpose.
- **Design notes stay internal.** Comments in the code cite my design notes by number ("Claim 3", "Rule 2" and so on). Those notes aren't published. The code, the tests, PROMISES.md and DECISIONS.md are the public record.

## Bring your own model or storage

Today it talks to OpenAI and stores to SQLite. I'd love pull requests that add other model providers, local models included, or other storage, as connectors in `connectors/models/` and `connectors/stores/`. The core in `skein/` stays dependency-free and doesn't take connectors itself.

A local model behind an OpenAI-compatible server (set `OPENAI_API_BASE` and `MODEL_OVERRIDE`) may already work. I haven't tested it, so if you do, tell me how it went.

## Reference

### Settings

Settings go in `.env` in the app's folder, or in the environment. On your own computer, `OPENAI_API_KEY` is the only one you need. Number and choice settings with a bad value are refused at startup.

| Setting | Default or example | Needed | What it does |
| --- | --- | --- | --- |
| `OPENAI_API_KEY` | `sk-...` | Always | Your OpenAI API key. |
| `OPENAI_MODEL` | `gpt-6-luna` | No | The model. It must be on the small-model list unless `MODEL_OVERRIDE` names it. |
| `MODEL_OVERRIDE` | unset | No | Allows one model that isn't on the small-model list. Must match `OPENAI_MODEL` exactly. |
| `OPENAI_API_BASE` | `https://api.openai.com/v1` | No | Another OpenAI-compatible address. |
| `OPENAI_SERVICE_TIER` | `default` | No | OpenAI's speed tier. |
| `OPENAI_CACHE_MARKERS` | `auto` | No | Explicit prompt-cache markers: `auto`, `on` or `off`. |
| `OPENAI_CACHE_TTL` | `30m` | No | How long the prompt cache lives: `30m` or `12h`. |
| `MAX_OUTPUT_TOKENS` | `2000` | No | The output cap per call, reasoning included. |
| `LONG_OUTPUT_TOKENS` | `6000` | No | The cap for one reply after `skein: long`. |
| `MODEL_VERBOSITY` | `medium` | No | `low`, `medium` or `high`. |
| `MODEL_TIMEOUT_S` | `120` | No | Seconds before a model call times out. Timeouts aren't retried. |
| `ALLOWED_EMAILS` | `you@example.com,them@example.com` | With sign-in | The Google accounts allowed in. Required for `--require-auth`, any bind that isn't local, or `ALLOWED_HOSTS`. |
| `ALLOWED_HOSTS` | `pa.example.com` | Behind a proxy | The hostnames the app answers to. Setting it turns sign-in on. |
| `SESSION_SECRET` | a long random string | With sign-in | The key behind each person's private session ID. Never change it once the app is in use. |
| `AUTH_PROVIDER` | `firebase` | No | The sign-in provider. Firebase is the one that works today. |
| `FIREBASE_WEB_API_KEY` | from Firebase | With sign-in | The Firebase web app's API key. |
| `FIREBASE_PROJECT_ID` | `<project>` | With sign-in | The Firebase project, used to check sign-ins. |
| `FIREBASE_APP_ID` | from Firebase | Recommended | The Firebase web app's App ID. |
| `FIREBASE_AUTH_DOMAIN` | `<project>.firebaseapp.com` | No | The sign-in domain. It defaults to `<project>.firebaseapp.com`. Set it to your own address for home-screen sign-in. |

### Chat commands

These never call the model.

- `skein: diagnostic` shows the model, the cartridge version and your private session ID, which starts `sess_u_` when sign-in is on.
- `skein: notes` shows your saved lists.
- `skein: tools` lists the tools the model can use.
- `skein: long` raises the output cap for your next reply in the web app.
- `skein: commands` lists them all.

### Admin scripts

Run these from the app's folder. Take the session ID from `skein: diagnostic`.

```bash
python usage_report.py --db pa_chat.sqlite3 --session <session-id> --days 7
```

That reports tokens and estimated cost per day. Use `--days 0` for all time, and check the prices at the top of `usage_report.py` against your provider's current pricing.

```bash
python forget.py --db pa_chat.sqlite3 --session <session-id> --find "some phrase"
```

That finds the turn. Then `--turn <n>` shows what forgetting it would change, and `--turn <n> --yes` erases it. Erased text replays as `[removed]`, and the hash chain stays whole.

### Home-screen sign-in

Opened from a phone's home screen, Google sign-in uses a redirect instead of a pop-up. On your own address, that needs three things, and the launch guide's steps 7 and 9 set them up:

1. `FIREBASE_AUTH_DOMAIN` (Firebase's `authDomain`) set to your own address.
2. Caddy proxying `/__/auth/*` to `https://<project>.firebaseapp.com`, with `header_up Host {upstream_hostport}`.
3. `https://<your-address>/__/auth/handler` added as an authorized redirect URI on the OAuth web client.

---

## Under the hood: a testbed for Skein

The home PA is the first app built on **SkeinLite**, the light edition of a harness I call **Skein**. SkeinLite keeps the rules tight: at most two model seats, small or local models only, and one pass per turn. An app plugs in as a **cartridge**, a single file holding its persona, rules and tool list, and the harness checks that file's fingerprint every time it starts.

A household is a great proving ground. People come back every day, they notice when the assistant forgets or makes something up, and privacy between them matters. Memory, saving, time, who's talking: the harness has to get every one of those right, not the model. That's what Skein is built to show.

**Next for the PA:** a shared household board, where anyone can post a list for everyone and posts expire on their own, and a second model seat that reads each request before the main one answers. Both are designed and not built yet.

---

## Where Skein came from: characters in games

Skein didn't start as a home assistant. I designed it to run **characters in games**, and that's still where it's headed.

You can see it in the names. The model's seat is the **Narrator**, your message is `<player_input>`, and an app is a **cartridge**. My plan for proving it out has three small builds: **one character, a small dungeon, and a classifier.** The home PA isn't one of them. It's a practice run of the same ideas, built first because people would use it every day.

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

## License and credits

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

Designed and specified by Fractal-Lens. The code was drafted by AI coding models under my direction, test-first, and every change was reviewed before it merged.
