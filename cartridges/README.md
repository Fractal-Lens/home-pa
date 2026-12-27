# Cartridges

A cartridge is the one file that turns the harness into a particular assistant. This repo has one, the household assistant: [`pa_v1/blueprint.xml`](pa_v1/blueprint.xml). It's short, so it's worth reading. Apart from the harness's own safety rules, it's everything the model is told about who it is.

| Part of the file | What it holds |
| --- | --- |
| `<p1>` | Who the assistant is, how it talks, what it can remember, its tools and its rules. |
| `<gated_regions>` | Text that stays out of the prompt until a logged event unlocks it. This cartridge has none. |
| `<timetable>` | The house time zone, and the parts of the day with the tone for each. |
| `<authored_lines>` | Lines the app says itself, word for word, like the offer to try again. |

**To change it,** edit the file and raise the `version` in its first line. If you forget, the app refuses to start on a record made with the old one. So an assistant never changes without a trace. The tools named here must also match the tools the app has, or it won't start.

**To make a different assistant,** write your own file and point `DEFAULT_CARTRIDGE` at it in [`app.py`](../app.py) and [`chat.py`](../chat.py). [`skein/cartridge.py`](../skein/cartridge.py) checks every cartridge it loads: it can't touch the harness's safety rules, and its parts of the day must cover all 24 hours.
