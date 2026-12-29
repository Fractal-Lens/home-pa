"""P52: nobody waits for someone else's reply.

Every test here runs the real server with two people signed in. The first three use the real
OpenAI seat with a stand-in for OpenAI, which holds its answer to any message that says "take
your time" until the test lets it go.
"""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import threading
import time
from typing import Any
import urllib.error

from adapters.firebase_auth import FirebaseAuthGuard, FirebaseWebConfig
from adapters.openai_seat import DEFAULT_MAX_OUTPUT_TOKENS, OpenAINarratorSeat
import app

SOON = 5.0  # seconds: far longer than a reply takes here, so a longer wait means it's stuck
PEOPLE = {
    "token-1": {"uid": "uid-1", "email": "person1@example.com", "email_verified": True},
    "token-2": {"uid": "uid-2", "email": "person2@example.com", "email_verified": True},
}


class Model:
    """Stands in for OpenAI. It repeats what it was asked, and bills each person differently."""

    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []
        self.holding = threading.Event()
        self.let_go = threading.Event()

    def __call__(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        tail = payload["input"][-1]["content"][0]["text"]
        said = tail.split("<player_input>")[1].split("</player_input>")[0]
        self.asked.append({"said": said, "cap": payload["max_output_tokens"], "all": str(payload["input"])})
        if "take your time" in said:
            self.holding.set()
            assert self.let_go.wait(4 * SOON), "the test never let this answer go"
        if "break" in said:
            raise urllib.error.URLError(f"no answer for: {said}")
        tokens = 111 if "person1" in said else 222
        text = {"type": "output_text", "text": f"You said: {said}"}
        return {
            "output": [{"type": "message", "role": "assistant", "content": [text]}],
            "usage": {"input_tokens": tokens, "output_tokens": 5},
        }


class House:
    """The running server, and two people who can write to it at the same time."""

    def __init__(self, port: int, pool: ThreadPoolExecutor) -> None:
        self._port, self._pool = port, pool

    def ask(self, person: int, message: str, message_id: str | None = None) -> dict[str, Any]:
        body = {"message": message} | ({"message_id": message_id} if message_id else {})
        line = http.client.HTTPConnection("127.0.0.1", self._port, timeout=4 * SOON)
        head = {"Authorization": f"Bearer token-{person}", "Content-Type": "application/json"}
        line.request("POST", "/api/chat", json.dumps(body), head)
        answer = json.loads(line.getresponse().read())
        line.close()
        return answer

    def start(self, person: int, message: str, message_id: str | None = None) -> Future[dict[str, Any]]:
        return self._pool.submit(self.ask, person, message, message_id)


@contextmanager
def house(tmp_path: Path, seat: Any, model: Model | None = None) -> Iterator[House]:
    guard = FirebaseAuthGuard(
        allowed_emails=[who["email"] for who in PEOPLE.values()],
        web_config=FirebaseWebConfig(api_key="k", auth_domain="d", project_id="p", app_id="a"),
        token_verifier=PEOPLE.__getitem__,
    )
    server = app.create_server(
        host="127.0.0.1",
        port=0,
        db_path=tmp_path / "house.sqlite3",
        narrator_seat=seat,
        auth_guard=guard,
        session_secret="made-up-session-secret-0123456789",
    )
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    pool = ThreadPoolExecutor(8)
    try:
        yield House(server.server_port, pool)
    finally:
        if model is not None:
            model.let_go.set()
        pool.shutdown()
        server.shutdown()
        server.server_close()
        serving.join(SOON)


def openai_seat(model: Model) -> OpenAINarratorSeat:
    return OpenAINarratorSeat(
        api_key="sk-test-fake", allow_untagged_fallback=True, max_retries=0, transport=model
    )


def test_p52a_nobody_waits_for_someone_elses_reply(tmp_path: Path) -> None:
    model = Model()
    with house(tmp_path, openai_seat(model), model) as home:
        slow = home.start(1, "person1 here, take your time")
        assert model.holding.wait(SOON)
        quick = home.start(2, "person2 here, quick one").result(SOON)
        assert quick["reply"] == "You said: person2 here, quick one"
        assert not slow.done(), "person1 is still waiting for an answer of their own"
        model.let_go.set()
        assert slow.result(SOON)["reply"] == "You said: person1 here, take your time"


def test_p52b_a_turn_keeps_its_own_cap_error_and_usage(tmp_path: Path) -> None:
    model = Model()
    seat = openai_seat(model)
    with house(tmp_path, seat, model) as home:
        home.ask(1, "skein: long")
        slow = home.start(1, "person1 here, take your time")
        assert model.holding.wait(SOON)
        failed = home.start(2, "person2 here, break").result(SOON)
        assert "no answer for: person2" in failed["error"]
        assert home.start(2, "person2 again").result(SOON) == {"reply": "You said: person2 again"}
        model.let_go.set()
        assert slow.result(SOON) == {"reply": "You said: person1 here, take your time"}

        long_cap, *other_caps = [asked["cap"] for asked in model.asked]
        assert long_cap > DEFAULT_MAX_OUTPUT_TOKENS, "person1 asked for one long reply"
        assert set(other_caps) == {DEFAULT_MAX_OUTPUT_TOKENS}, "and nobody else got it"
        assert "input=111 " in home.ask(1, "skein: diagnostic")["reply"]
        assert "input=222 " in home.ask(2, "skein: diagnostic")["reply"]
        assert (seat.last_usage, seat.last_error) == (None, None), "nothing is left on the shared seat"
        assert seat.max_output_tokens == DEFAULT_MAX_OUTPUT_TOKENS


def test_p52c_one_persons_messages_still_take_turns(tmp_path: Path) -> None:
    model = Model()
    with house(tmp_path, openai_seat(model), model) as home:
        first = home.start(1, "person1 here, take your time", "message-1")
        assert model.holding.wait(SOON)
        again = home.start(1, "person1 here, take your time", "message-1")
        second = home.start(1, "person1 on a laptop", "message-2")
        time.sleep(0.3)
        assert len(model.asked) == 1, "the same person's other messages wait"
        model.let_go.set()
        assert first.result(SOON) == again.result(SOON), "a message sent twice gets its saved reply"
        assert second.result(SOON)["reply"] == "You said: person1 on a laptop"
        assert [asked["said"] for asked in model.asked] == [
            "person1 here, take your time",
            "person1 on a laptop",
        ]
        assert "You said: person1 here" in model.asked[1]["all"], "and each turn knows the one before"


def test_p52d_a_seat_without_for_turn_takes_one_turn_at_a_time(tmp_path: Path) -> None:
    class Plain:
        """Keeps its numbers on itself and can't give a turn a copy, so turns mustn't overlap."""

        busy = most = 0

        def narrate(self, viewport: Any) -> str:
            self.busy += 1
            self.most = max(self.most, self.busy)
            time.sleep(0.05)
            self.busy -= 1
            return "Hello."

    seat = Plain()
    with house(tmp_path, seat) as home:
        replies = [home.start(person, "hello") for person in (1, 2, 1, 2)]
        assert [reply.result(4 * SOON) for reply in replies] == [{"reply": "Hello."}] * 4
    assert seat.most == 1


def test_p52e_two_people_can_save_at_the_same_moment(tmp_path: Path) -> None:
    model = Model()
    with house(tmp_path, openai_seat(model), model) as home:
        sent = [home.start(who, f"person{who} says {n}") for n in range(10) for who in (1, 2)]
        for reply in sent:
            assert "error" not in reply.result(4 * SOON)
        for who in (1, 2):
            assert "Turns: 10" in home.ask(who, "skein: diagnostic")["reply"]
