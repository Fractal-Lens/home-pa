# The harness

This folder keeps the record, builds every prompt and checks every change. It's plain Python, with no package besides `tzdata`, and it never talks to a model itself. It hands the finished prompt to a **seat** (see [`adapters/`](../adapters/)) and checks what comes back.

**New here? Read [`engine.py`](engine.py) first.** Its `run_turn` is one message's whole trip.

## One message, seven steps

| Step | What happens | Where |
| --- | --- | --- |
| 1 | **Check the message.** Text that's too long or has illegal characters is turned away, and nothing is saved. | [`ingress.py`](ingress.py) |
| 2 | **Replay the ledger.** Every saved entry is checked and played back in order. That gives the chat so far and the lists. | [`ledger.py`](ledger.py), [`raw_pile.py`](raw_pile.py) |
| 3 | **Look at the clock.** Each part of the day has its own tone. | [`clocks.py`](clocks.py) |
| 4 | **Build the prompt.** Five layers, always in the same order and always written the same way. | [`viewport.py`](viewport.py), [`kernel.py`](kernel.py), [`cartridge.py`](cartridge.py), [`canon.py`](canon.py) |
| 5 | **Compare it with last time.** If one of the four fixed layers changed and no logged event explains it, the turn stops before the model is called. | [`viewport.py`](viewport.py) |
| 6 | **Ask the model.** It writes a reply, and it can ask for tools. The tools run here, in plain Python, and nothing is saved yet. | [`engine.py`](engine.py), [`tools/`](tools/) |
| 7 | **Save the turn,** all of it in one go or none of it. Then the receipt is written from what was saved. | [`ledger.py`](ledger.py), [`receipts.py`](receipts.py) |

If the model fails at step 6, nothing has been written yet, so there's nothing to undo.

## The five layers

| Layer | What's in it | What may change it |
| --- | --- | --- |
| **P0** | The harness's own safety rules | A new version of the harness |
| **P1** | The assistant's persona, rules and tools, from the [cartridge](../cartridges/) | A new version of the cartridge |
| **P2** | The user profile. It's empty in this repo for now, and an example is planned | An unlocked **milestone**, or a new version of the cartridge |
| **P3** | The part of the day, with a note on the tone that suits it. Later it may also hold cues for the whole house, like a holiday or guests staying | The clock moving on, or a new version of the cartridge |
| **P4** | The chat so far, the date and time, and last of all the new message | Every turn |

P0 to P3 are the **frozen half**: byte for byte the same from one turn to the next, until one of those events is logged. Finished turns in P4 are never rewritten either. That's why the model's provider can reuse most of each prompt from its cache.

## The other files

| File | What it's for |
| --- | --- |
| [`commands.py`](commands.py) | The `skein:` commands, like `skein: notes`. They never call the model. |
| [`claims.py`](claims.py) | The word rules that decide when a reply gets the red "your lists didn't change" line. |
| [`layers.py`](layers.py) | The names of the five layers. |
| [`errors.py`](errors.py) | The two kinds of error: bad input, which is turned away, and a broken record or rule, which stops the turn. |

Every guarantee is in [PROMISES.md](../PROMISES.md), with the test that guards it. The [front page](../README.md#words-this-repo-uses) explains the words.
