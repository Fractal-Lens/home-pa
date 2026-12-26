# Contributing

Thanks for looking. Here's what I'm after and how to send it, so your time isn't wasted.

New to the code? The [front page](README.md) has the picture, and [AGENTS.md](AGENTS.md) has the map and the rules that must hold, for you and your coding agent.

## What I'd love

- **Model connectors.** Other providers and local models, behind the `NarratorSeat` interface in `skein/engine.py`.
- **Storage connectors.** Other stores, behind the `LedgerStore` interface in `skein/ledger.py`.
- **Bug reports** with the steps to reproduce them.
- **Fixes to the docs.**

## How connectors work

- **Where they go.** A model connector goes in `connectors/models/` and a store in `connectors/stores/`. The first pull request creates the folder. Nothing in `skein/` changes.
- **What they may use.** A connector may bring its own packages. The core may not.
- **What they need beyond the interface.** The app and `forget.py` call a few store methods that `LedgerStore` doesn't list, and a model seat with only `narrate` gets no lists, weather or other tools. `store_contract.py` and `seat_contract.py`, both in `tests/contracts/`, list everything at the top.
- **What they must pass.** Those same contract tests, which the SQLite store and the OpenAI seat pass too. To test yours, add it to the list in `test_store_contract.py` or `test_seat_contract.py`. `example_store.py` and `example_seat.py` are small connectors to start from.
- **Turning one on.** There's no setting that picks a connector yet, because the app builds the OpenAI seat and the SQLite store itself. I'll add one with the first connector that passes, so your pull request only needs the connector and its tests.

[ADR-036](DECISIONS.md) has the full rule.

## What I won't take

- **Changes to the core in `skein/`.** The app's guarantees rest on it. It stays the Python standard library plus `tzdata`, and every change to it starts with a decision record and a failing test. If you think the core has a bug, open an issue, and I'll fix it that way.
- **Changes to `.github/` or `tests/private_names.py`.** The checks on pull requests live there. If one is wrong, open an issue.
- **Features the decisions already turned down.** Read [DECISIONS.md](DECISIONS.md) first, the rejected ones included. Calendar scheduling and reminders are out (ADR-003). So are other databases, ORMs and speed-only cache tables inside the core (ADR-001, ADR-024). A store connector outside the core is different, and welcome.

## How to send a change

1. A connector needs no issue first. For anything else bigger than a typo, open an issue and say what you have in mind.
2. Fork the repo, make a branch, and keep the change small.
3. Set up a virtual environment the way the [README](README.md) does, with Python 3.12 or newer. Then install the test tools and run the tests. Every test must pass.

   ```bash
   pip install -e ".[dev]"
   python -m pytest -q
   ```

4. Use made-up names in examples and test data: person1, person2, place1, and addresses at `example.com`. Never use real people, places, addresses or chat text.
5. Open the pull request, and tick the box in its description that signs the [CLA](CLA.md). If someone else wrote part of it, say so there, with its source and license.
6. The checks run by themselves. On your first pull request they may wait until I start them. One stays red until the CLA box is ticked, and while anything I won't take changes.

## The CLA, in short

You keep the copyright in your work. You give me a permanent license to use it, change it and relicense it under any terms, commercial ones included, so the project can change its license later without chasing every contributor. The full text is [CLA.md](CLA.md).

## Security problems

Please don't open a public issue. See [SECURITY.md](SECURITY.md).
