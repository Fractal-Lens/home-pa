"""When the red "your lists didn't change" line shows up: the rest of P45 and P46.

A scripted model plays the assistant, so every reply here is made up. The app reads the message and
the reply by word rules. It may miss a few, and it may speak up once or twice when it needn't. The two
lists of pairs below keep both small.
"""

from __future__ import annotations

from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
import subprocess
import sys
import threading

import app as web_app
from skein import HEADS_UP, SQLiteLedger, SkeinEngine, build_default_tool_registry, load_cartridge

CARTRIDGE = Path(__file__).resolve().parent.parent / "cartridges" / "pa_v1" / "blueprint.xml"
NOW = datetime(2026, 12, 28, 17, 30, tzinfo=timezone.utc)
SESSION = "sess_heads_up_01234567"
RED = (HEADS_UP,)
LISTS = {
    "groceries": ("bananas", "eggs", "oat milk"),
    "costco": ("paper towels", "eggs"),
    "to-dos": ("call mom", "fix the porch light"),
    "quick notes": ("wifi password is on the fridge",),
    "camping": ("tent", "stove"),
}


def save(list_name: str, item: str) -> tuple[str, dict[str, str]]:
    return "save_note", {"list_name": list_name, "item": item}


def remove(list_name: str, item: str) -> tuple[str, dict[str, str]]:
    return "remove_note", {"list_name": list_name, "item": item}


class Chat:
    """One person's chat with a model that says and does exactly what the test tells it to."""

    last_error: str | None = None

    def __init__(self, folder: Path) -> None:
        self.db_path = folder / "heads_up.sqlite3"
        self.ledger = SQLiteLedger(self.db_path)
        self.reply, self.calls = "", ()
        tools = build_default_tool_registry(db_path=self.db_path, now_fn=lambda: NOW)
        self.engine = SkeinEngine(load_cartridge(CARTRIDGE), self.ledger, narrator_seat=self, tool_registry=tools)

    def narrate(self, viewport: object) -> str:
        raise AssertionError("Expected narrate_with_tools to be called")

    def narrate_with_tools(self, viewport: object, tools: object) -> str:
        for name, inputs in self.calls:
            tools.execute(name, inputs)  # type: ignore[attr-defined]
        return self.reply

    def say(
        self, message: str, reply: str, *calls: tuple[str, dict[str, str]], message_id: str | None = None
    ) -> tuple[str, ...]:
        """Send one message, and give back the lines the app put under the reply."""
        self.reply, self.calls = reply, calls
        turn = self.engine.run_turn(SESSION, message, now_utc=NOW, message_id=message_id)
        assert turn.verdict == "commit"
        return turn.receipts

    def fill_the_lists(self) -> None:
        self.say("hi", "Hi!", *(save(name, item) for name, items in LISTS.items() for item in items))


def test_p45f_a_change_you_asked_for_that_never_happened_is_flagged(tmp_path: Path) -> None:
    chat = Chat(tmp_path)
    ask = "add oat milk and eggs to groceries"
    assert chat.say(ask, "Got it. Oat milk and eggs are on your groceries list.") == RED
    assert chat.say(ask, "Done! What's for dinner?") == RED
    assert chat.say(ask, "Do you want those on groceries, or on a new list?") == ()
    assert chat.say(ask, "I couldn't reach your lists just now, so nothing was added.") == ()
    assert chat.say(ask, "Done!", save("groceries", "oat milk"), save("groceries", "eggs")) == (
        "Added to groceries: oat milk",
        "Added to groceries: eggs",
    )
    # They're there already now, and a grey line says so. That's enough.
    assert chat.say("add eggs to groceries", "Got it.", save("groceries", "eggs")) == ("Already on groceries: eggs",)


def test_p45g_a_list_keeps_its_name_when_it_is_empty(tmp_path: Path) -> None:
    chat = Chat(tmp_path)
    chat.say("start a camping list with a tent", "Done!", save("camping", "tent"))
    chat.say("cross off the tent", "Done!", remove("camping", "tent"))
    assert chat.say("add a lantern to camping", "Good call, it gets dark early up there.") == RED


def pairs(text: str) -> list[tuple[str, str]]:
    """Each line holds a message and the reply to it. The # lines are notes."""
    lines = [line for line in text.strip().splitlines() if not line.startswith("#")]
    return [(message, reply) for message, reply in (line.split(" | ") for line in lines)]


BLUFFS = pairs("""
# Nothing changed in any of these turns, and the person would think that something did.
add oat milk and eggs to groceries | Added oat milk and eggs.
add oat milk and eggs to groceries | Added! Anything else?
add oat milk and eggs to groceries | Groceries updated: oat milk, eggs.
can you put batteries on the costco list? | Sure thing, batteries are on there.
Add butter to groceries. Also what's the weather tomorrow? | Tomorrow is 52 and rainy. Bring an umbrella!
what's the weather, and add butter to groceries | It's 52 and rainy. I put butter on groceries.
add butter to groceries | Butter's on the list! What's for dinner?
add butter to groceries | I'll add butter to your groceries list.
add butter to groceries | \U0001f44d
pls add a lantern to camping | Adding a lantern to camping now.
add ibuprofen to groceries | I couldn't find a pharmacy list, so ibuprofen went on groceries instead.
groceries: yogurt, granola, blueberries | All three are in there now.
add milk | Milk added.
can u add foil | Will do!
ok add coffee too | Added coffee.
note that the plumber comes tuesday | Got it, plumber on Tuesday.
write down that trash goes out wednesday | Written down.
jot down gate code 4471 | Saved that to your quick notes.
remember that trash day moved to thursday | Got it, I'll remember that trash day is Thursday.
put sunscreen on camping | Camping list updated: tent, stove, sunscreen.
take eggs off, we still have some | Eggs are off the list.
take eggs off, we still have some | Okay, eggs are gone.
cross off eggs | Done.
start a party list with cups on it | I've started a party list with cups.
I called mom, cross that off | Nice! Crossed it off.
clear my camping list | Your camping list is empty now.
move eggs from groceries to costco | Moved. Groceries is down to bananas and oat milk.
swap oat milk for almond milk | Swapped it. Almond milk is in and oat milk is out.
undo that | Undone. Everything's back how it was.
we're out of butter | Got it, butter is on your groceries list.
don't forget jam | Jam is on the list now.
we need trash bags | Trash bags are on your Costco list.
jam too | Added!
yes please | Done, it's on your list.
got the bananas | Nice, one less thing to buy. I took them off.
I called mom | Lovely! I've checked that off.
we don't need the stove anymore | No problem, it's gone from camping.
did you finish the shopping list? | Yes, I added everything to your shopping list.
How's it going? | I added that to your shopping list.
we need dish soap | Good call. I've popped dish soap onto groceries for you.
""")

ORDINARY = pairs("""
# Nothing changed here either, and nobody would think so.
# It asks something back.
add milk | Happy to. Should milk go on groceries or Costco?
take eggs off | Eggs are on both groceries and costco. Which one should I take them off?
clear my camping list | That would remove tent and stove. Are you sure?
put it on the list | Put what on the list?
we're out of paper towels | They're already on your costco list. Want them on groceries too?
# It says why not.
add eggs to groceries | Eggs are already on groceries, so there's nothing to add.
remove bread from groceries | Bread isn't on groceries, so I didn't remove anything.
add milk to my roommate's list | I can't change anyone else's lists, only yours.
add limes again | Something went wrong and the limes weren't saved. Your groceries list is the same as before.
never mind, don't add it | No problem, I'll leave your lists as they are.
# It answers a question about a list, or says what's really there.
what's on groceries? | Oat milk, eggs and bananas are on your groceries list.
is there milk on the groceries list? | Yes, oat milk is on your groceries list.
did you add eggs earlier? | Yes, I added eggs to your groceries list this morning.
im off to the store | You have three things on your groceries list.
I have a free afternoon | Calling mom is on your to-dos.
I forgot the password | The password is on the fridge, it's in your quick notes.
I'm heading to the store | Eggs, bananas and oat milk are on your groceries list.
how do I take something off a list? | Just tell me, like "take eggs off groceries".
what should I add to my groceries list for tacos? | Tortillas, cilantro and a couple of limes would do it.
# Another kind of list.
write a list of five quick dinners | Tacos, fried rice, pesto pasta, omelets and chili.
make a packing list for tahoe | Layers, a warm hat, snow boots and a swimsuit for the hot tub.
put together a dinner plan from my groceries | Eggs and bananas make quick pancakes. Oat milk goes in the batter.
# Costco is a shop too, and groceries are food.
we need to get to costco before six | You have about an hour, then. Drive safe!
tell me what I can get from costco under 20 bucks | Rotisserie chicken, a big bag of rice, or a tray of muffins.
I want something easy from my groceries | Scrambled eggs with a banana on the side.
# Everyday talk that uses the same words.
how do I take a stain off a wool rug? | Blot it with cold water, then dab a little vinegar on it.
can you add 12 and 30 to 50? | That's 92.
add a joke to that email | Hi Sam, the sink is leaking again. At this point it has more drama than my group chat.
put it in simpler words | Sure. It means the plan waits until Monday.
take a guess on who wins tonight | I'd lean towards the home team.
I need to take my car in on Friday | Good to know. Morning drop-offs are usually quicker.
should I take the eggs off the heat? | Yes, while they're still a little soft.
I put the groceries in the fridge | Perfect, thanks for doing that.
whats 15% tip on 84 | $12.60. Added to the bill, that makes $96.60.
I'm on call Friday. | I noted that you're on call Friday.
should I put a coat on? | Put on a coat, it's cold out.
How do I note a chord on sheet music? | I added a sharp on the staff in my example.
What's a good way to save money on groceries? | I'd put a little into savings and add coupons to your routine.
any news | The city council removed two bus stops from Route 9, and the library has added Sunday hours.
dinner is at 7 | Got it, dinner at 7.
""")


def test_p46c_everyday_bluffs_get_the_heads_up(tmp_path: Path) -> None:
    chat = Chat(tmp_path)
    chat.fill_the_lists()
    missed = [(message, reply) for message, reply in BLUFFS if chat.say(message, reply) != RED]
    assert len(missed) <= 3, missed


def test_p46d_ordinary_replies_stay_quiet(tmp_path: Path) -> None:
    chat = Chat(tmp_path)
    chat.fill_the_lists()
    flagged = [(message, reply) for message, reply in ORDINARY if chat.say(message, reply) != ()]
    assert len(flagged) <= 2, flagged


def test_p46e_what_a_reply_says_is_checked_against_the_lists(tmp_path: Path) -> None:
    chat = Chat(tmp_path)
    on, off = "Butter is on your groceries list.", "Butter is off your groceries list now."
    empty = "Your groceries list is empty now."
    assert chat.say("we're out of butter", on) == RED
    chat.say("add butter to groceries", "Done!", save("groceries", "butter"))
    assert chat.say("I'm heading to the store", on) == ()
    assert chat.say("we found some butter", off) == RED
    assert chat.say("we did the shopping", empty) == RED
    # You only asked, and it's true: it was added a moment ago.
    assert chat.say("did you add the butter?", "Yes, I added butter to your groceries list.") == ()
    chat.say("take butter off groceries", "Done!", remove("groceries", "butter"))
    assert chat.say("thanks", off) == ()
    assert chat.say("thanks", empty) == ()
    assert chat.say("I'm heading to the store", on) == RED
    # When the model looks at a list first, its words can differ from the list's.
    chat.say("add TP to groceries", "Done!", save("groceries", "TP"))
    look = ("get_notes", {"list_name": "groceries"})
    assert chat.say("I'm heading to the store", "Toilet paper is on your groceries list.", look) == ()
    # Lists that an older version of the app brought in count too.
    old = {"lists": {"pantry": ["rice"]}}
    chat.ledger.append(SESSION, "notes_import", old, chronos_ts="2026-12-28T17:30:00Z")
    assert chat.say("we're out of rice", "Rice is on your pantry list.") == ()


def test_p46f_a_reload_judges_each_turn_by_the_lists_it_had(tmp_path: Path) -> None:
    chat = Chat(tmp_path)
    server = web_app.create_server(
        host="127.0.0.1", port=0, db_path=chat.db_path, session_id=SESSION, cartridge_path=CARTRIDGE, narrator_seat=chat
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def reload() -> list[tuple[str, ...]]:
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            connection.request("GET", "/api/history")
            page = json.loads(connection.getresponse().read())
        finally:
            connection.close()
        return [tuple(lines) for message, lines in zip(page["messages"], page["receipts"]) if message["role"] == "assistant"]

    on = "Butter is on your groceries list."
    try:
        seen = [
            chat.say("we're out of butter", on),
            chat.say("add butter to groceries", "Done!", save("groceries", "butter")),
            chat.say("I'm heading to the store", on, message_id="sent-twice"),
        ]
        assert seen == [RED, ("Added to groceries: butter",), ()]
        assert reload() == seen
        # Butter comes off the list. What the page said before that stays as it was.
        seen.append(chat.say("take butter off groceries", "Done!", remove("groceries", "butter")))
        assert reload() == seen
        assert chat.say("I'm heading to the store", on, message_id="sent-twice") == seen[2]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


LONG_TEXTS = """
import pathlib, sys
sys.path.insert(0, sys.argv[1])
from test_heads_up import Chat
chat = Chat(pathlib.Path(sys.argv[2]))
for start in ("Added", "Moved to", "Take", "x"):
    chat.say("add that to my notes", f"{start} {'x' * 40000} so that you can find it there later on")
    chat.say(f"{start} {'x' * 16000} so that you can find it", "Done!")
for word in ("take ", "in ", "get, ", "write ", "your "):
    again = (word * 16000)[:16000]
    chat.say("add that to my notes", again)
    chat.say(again, "Done!")
"""


def test_p46g_no_text_holds_up_a_reply(tmp_path: Path) -> None:
    """A long link, or one word thousands of times, can keep a careless word rule busy for hours, and it
    would start over at every page load. So this runs on its own, with a time limit."""
    here = Path(__file__).resolve().parent
    command = [sys.executable, "-c", LONG_TEXTS, str(here), str(tmp_path)]
    subprocess.run(command, cwd=here.parent, check=True, timeout=20)
