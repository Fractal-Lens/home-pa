# Tests

More than 300 tests. They need no key, no network and no model, and they take under a minute.

```bash
pip install -e ".[dev]"
python -m pytest -q
```

**Start with [`test_promises.py`](test_promises.py).** It's long because it guards nearly every promise in [PROMISES.md](../PROMISES.md), in number order. To see how P21 is guarded, search it for `test_p21`.

| File | What it checks |
| --- | --- |
| [`test_promises.py`](test_promises.py) | The promises, from P1 to P48. |
| [`test_stray_tags.py`](test_stray_tags.py) | The rest of P47: a damaged tag never shows up in a reply. |
| [`test_private_names.py`](test_private_names.py), [`private_names.py`](private_names.py) | P49: the maintainer's private details aren't in any version of any file. Without the maintainer's list, one test skips. That's normal. |
| [`contracts/`](contracts/) | P50: what a new model or storage connector must do. `example_seat.py` and `example_store.py` are small ones to start from. |
| [`test_engine.py`](test_engine.py) | Whole turns, from the message to the saved reply. |
| [`test_ledger.py`](test_ledger.py) | The record: saving it, replaying it, and catching damage. |
| [`test_viewport.py`](test_viewport.py), [`test_p4_prefix_stability.py`](test_p4_prefix_stability.py) | The five layers and their rules, and that finished turns never change. |
| [`test_canon.py`](test_canon.py) | The one strict way XML is written. |
| [`test_clocks.py`](test_clocks.py) | The parts of the day. |
| [`test_ingress.py`](test_ingress.py) | The check on every incoming message. |
| [`test_commands.py`](test_commands.py) | The `skein:` commands. |
| [`test_tools.py`](test_tools.py) | The tools, with made-up answers from the weather and news services. |
| [`test_openai_seat.py`](test_openai_seat.py) | The connection to OpenAI, with a stand-in for OpenAI. |
| [`test_firebase_auth.py`](test_firebase_auth.py), [`test_web_app.py`](test_web_app.py) | Sign-in, and the web server. |
| [`test_hardening.py`](test_hardening.py) | The kinds of error, and fingerprints that never change by accident. |
| [`test_export_codebase.py`](test_export_codebase.py) | The rest of P18: the code snapshot never includes real settings. |
| [`test_docs.py`](test_docs.py) | The pages you're reading: their links work, and no file is missing from its folder's page. |
| [`fixtures/`](fixtures/) | A small made-up cartridge that some tests load. |

A test that guards a promise is **locked**. It's never edited just to make new code pass. When a promise itself changes, its test changes with it, and a dated line in [DECISIONS.md](../DECISIONS.md) says why.
