"""A screen asked for in a sentence (providers/asked_screen.py): who wins, how long
it stands, how it ends, how often the model may be asked, what is written down,
and that nothing of it is there where the settings do not turn it on. The model
and the page that makes the screen are made up here."""

import json
import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

import dashboard_mcp as mcp
import dashboard_server as ds
from providers.asked_screen import AskedScreens, AskGone, AskUnavailable
from providers.cards import Cards
from providers.config import DefaultsConfigProvider
from spool.store import SpoolStore

SCREENS = [
    {"name": "kitchen", "display": 1, "for": "What is cooking.", "frames": ["Oven"], "reads": ["oven"], "called": ["the oven"]},
    {"name": "garden", "display": 1, "for": "What grows.", "frames": ["Beds"], "reads": [], "called": []},
    {"name": "pictures", "display": 2, "for": "Pictures.", "frames": [], "reads": [], "called": []}]
OVEN = {"feed": "oven", "title": "Oven", "about": "The oven.", "old_after_minutes": 5, "fields": {
    "temperature": {"is": "How hot it is", "unit": "°C", "shown": "°F"}, "cook": {"is": "Who cooks", "private": True}}}
BRIEF = {"title": "Oven", "frames": [{"title": "Heat", "widgets": []}]}
REPORT = {"title": "Oven", "frames": ["Heat"], "sent_back": [], "faults": []}


class Model:
    """Answers in turn; an Event among the answers is waited for first."""
    has_model = True

    def __init__(self, *answers):
        self.answers, self.asked, self.there = list(answers), [], True

    def is_available(self):
        return self.there

    def complete(self, prompt, **how):
        self.asked.append((prompt, how))
        answer = self.answers.pop(0) if self.answers else None
        if isinstance(answer, threading.Event):
            answer.wait(5)
            answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def make(tmp_path):
    made = []

    def _make(*answers, minutes=60, **limits):
        cards = Cards()
        cards.add(OVEN)
        store = SpoolStore(str(tmp_path / "spool"), cards=cards)
        store.write("oven", {"temperature": 200, "cook": "Somebody"})
        model = Model(*answers)
        board = AskedScreens(store, model, lambda: SCREENS, minutes, str(tmp_path / "records"), limits=limits)
        made.append(board)
        return SimpleNamespace(board=board, model=model, store=store, feed=lambda: store.data("asked-screen"),
                               records=lambda: [json.loads(p.read_text())
                                                for p in sorted((tmp_path / "records").glob("*.json"))])
    yield _make
    for board in made:
        board.end()


def until(condition, seconds=5):
    end = time.time() + seconds
    while not condition() and time.time() < end:
        time.sleep(0.01)
    assert condition()


def composing(it, sentence="How hot is it?"):
    """Ask, and take the making of it up as the page does."""
    asked = it.board.ask(sentence)
    until(lambda: it.feed() and it.feed()["step"] != "route")
    assert it.board.claim(asked["id"], "page") is True
    return asked["id"]


COMPOSE = '{"compose": ["oven"]}'


# ------------------------------------------------------------------ the ways

def test_a_saved_screen_by_its_name_stands_at_once_and_no_model_is_asked(make):
    it = make()
    how = it.board.ask("Show me the oven", by="Assistant")
    assert (how["state"], how["kind"], how["title"], how["display"]) == ("standing", "saved", "kitchen", "1")
    assert it.model.asked == []
    data = it.feed()
    assert data["displays"] == {"1": {"kind": "saved", "screen": "kitchen"}} and data["by"] == "Assistant"
    assert data["until"] - data["since"] == 60 * 60_000


def test_a_saved_screen_needs_no_model_to_be_there(make):
    it = make()
    it.model.there = False
    assert it.board.ask("the oven")["state"] == "standing"
    with pytest.raises(AskUnavailable, match="did not answer"):
        it.board.ask("Something else")
    it.model.has_model = False
    with pytest.raises(AskUnavailable, match="no model"):
        it.board.ask("Something else")
    assert it.feed()["sentence"] == "the oven", "the displays are left alone"


def test_the_model_can_name_a_saved_screen(make):
    it = make('{"show": "pictures", "minutes": 5}')
    how = it.board.ask("What did it look like last summer?", wait=5)
    assert (how["state"], how["display"], how["minutes"], how["only"]) == ("standing", "2", 5, True)


def test_nothing_here_has_it(make):
    it = make('{"cannot": "No feed knows the bus times"}', cannot=0.2)
    how = it.board.ask("When does the bus go?", wait=5)
    assert (how["state"], how["says"]) == ("failed", "No feed knows the bus times")
    assert it.feed()["displays"] == {"all": {"kind": "failed"}}
    until(lambda: it.feed() is None)


def test_a_composed_screen_from_the_sentence_to_the_look(make):
    it = make(COMPOSE, "chosen", "a brief", "looked")
    asked = it.board.ask("How hot is it?", minutes=30)
    assert asked["state"] == "working" and it.feed()["displays"] == {"all": {"kind": "working"}}
    until(lambda: it.feed()["step"] == "compose")
    data = it.feed()
    assert data["feeds"]["oven"] == {"temperature": 392.0}, "in the unit people read, and nothing private"
    assert "°F" in data["notes"] and "Somebody" not in json.dumps(data)

    assert it.board.claim(asked["id"], "page") is True
    assert it.board.claim(asked["id"], "another") is False, "one page makes it"
    number = it.board.model(asked["id"], "page", "pick", "rules", "data", [], {"type": "object"})
    assert it.board.answer(asked["id"], "page", number, 5) == {"done": True, "text": "chosen"}
    prompt, how = it.model.asked[-1]
    assert (prompt, how["system"], how["schema"], how["web_search"]) == ("data", "rules", {"type": "object"}, False)

    it.board.drawn(asked["id"], "page", BRIEF, REPORT)
    data = it.feed()
    assert (data["state"], data["step"], data["brief"]) == ("standing", "look", BRIEF)
    assert data["displays"] == {"all": {"kind": "composed"}} and data["minutes"] == 30
    second = {**BRIEF, "title": "Second"}
    it.board.looked(asked["id"], "page", second, {**REPORT, "title": "Second"})
    after = it.feed()
    assert (after["step"], after["brief"], after["until"]) == ("done", second, data["until"])


def test_the_first_screen_stays_where_the_look_brings_none(make):
    it = make(COMPOSE)
    job = composing(it)
    it.board.drawn(job, "page", BRIEF, REPORT)
    it.board.looked(job, "page", None, {"took": "first"})
    assert it.feed()["brief"] == BRIEF and it.feed()["step"] == "done"


def test_a_look_that_fails_or_never_ends_leaves_the_screen(make):
    it = make(COMPOSE, COMPOSE, look=0.1)
    job = composing(it)
    it.board.drawn(job, "page", BRIEF, REPORT)
    it.board.failed(job, "page", "no answer")
    assert (it.feed()["state"], it.feed()["step"]) == ("standing", "done")
    job = composing(it)
    it.board.drawn(job, "page", BRIEF, REPORT)
    until(lambda: it.feed()["step"] == "done")
    assert it.feed()["state"] == "standing" and it.feed()["brief"] == BRIEF


# --------------------------------------------------------------- the minutes

@pytest.mark.parametrize("asked, said, minutes", [(7, 20, 7), (None, 20, 20), (None, None, 45)])
def test_how_long_the_caller_then_the_sentence_then_the_settings(make, asked, said, minutes):
    it = make(json.dumps({"show": "garden", **({"minutes": said} if said else {})}), minutes=45)
    assert it.board.ask("Something for a while", minutes=asked, wait=5)["minutes"] == minutes


def test_it_goes_by_itself(make, monkeypatch):
    it = make(COMPOSE, minutes=0.002)
    it.board.ask("the oven")
    until(lambda: it.feed() is None)
    job = composing(it)
    it.board.drawn(job, "page", BRIEF, REPORT)
    until(lambda: it.feed() is None)
    assert [r["ended"]["why"] for r in it.records()] == ["its time was up"] * 2


# ------------------------------------------------------------------ who wins

def test_a_newer_sentence_takes_the_place_of_the_older(make):
    late = threading.Event()
    it = make(late, COMPOSE)
    first = it.board.ask("How hot is it?")
    it.board.ask("the oven")
    late.set()
    time.sleep(0.1)
    assert it.feed()["sentence"] == "the oven", "the older one's late answer changes nothing"
    for act in (lambda: it.board.claim(first["id"], "page"),
                lambda: it.board.drawn(first["id"], "page", BRIEF, REPORT)):
        with pytest.raises(AskGone):
            act()


def test_the_time_of_the_older_does_not_end_the_newer(make):
    it = make(minutes=0.002)
    it.board.ask("the oven")
    it.board.ask("the oven", minutes=30)
    time.sleep(0.3)
    assert it.feed()["minutes"] == 30


def test_a_key_ends_only_the_screen_it_is_on(make):
    it = make()
    old = it.board.ask("the oven")["id"]
    new = it.board.ask("garden")["id"]
    assert it.board.end(old) is False and it.feed()["id"] == new
    assert it.board.end(new) is True and it.feed() is None
    assert it.board.end() is False


def test_whoever_waits_hears_that_it_was_ended(make):
    it = make(threading.Event(), COMPOSE)
    threading.Timer(0.1, it.board.end).start()
    how = it.board.ask("How hot is it?", wait=5)
    assert (how["state"], how["why"]) == ("over", "ended") and how["seconds"] < 2


# ----------------------------------------------------------- when it goes wrong

@pytest.mark.parametrize("answers, limits, why", [
    ((None,), {}, "did not answer"),
    (('{"show": "nowhere"}', '{"show": "nowhere"}'), {}, "cannot be used"),
    ((RuntimeError("broken"),), {}, "did not answer"),
    ((threading.Event(), COMPOSE), {"route": 0.1}, "in time"),
    ((COMPOSE,), {"claim": 0.1}, "no display took it up"),
])
def test_no_screen_comes(make, answers, limits, why):
    it = make(*answers, **limits)
    how = it.board.ask("How hot is it?", wait=5)
    assert how["state"] == "failed" and how["says"] == "No screen came" and why in how["why"]
    assert it.feed()["displays"] == {"all": {"kind": "failed"}} and "brief" not in it.feed()


def test_a_page_that_never_finishes_or_gives_up(make):
    it = make(COMPOSE, COMPOSE, compose=0.1)
    composing(it)
    until(lambda: it.feed()["state"] == "failed")
    job = composing(it)
    it.board.failed(job, "page", "three briefs with faults")
    assert it.records()[-1]["failed"] == "three briefs with faults"


def test_the_model_is_asked_for_a_screen_three_times_at_most(make):
    """So a fault goes back twice at most, whatever the page does."""
    it = make(COMPOSE, *"abcdefgh")
    job = composing(it)
    def ask(kind, page="page"):
        return it.board.model(job, page, kind, "s", "u", [], {})
    ask("pick")
    with pytest.raises(ValueError, match="1 times"):
        ask("pick")
    for _ in range(3):
        ask("screen")
    with pytest.raises(ValueError, match="3 times"):
        ask("screen")
    for wrong in (lambda: ask("look"), lambda: ask("anything"), lambda: ask("screen", "another")):
        with pytest.raises(AskGone):
            wrong()
    it.board.drawn(job, "page", BRIEF, REPORT)
    with pytest.raises(AskGone):
        ask("screen")
    ask("look"), ask("look")
    with pytest.raises(ValueError, match="2 times"):
        ask("look")
    until(lambda: len(it.model.asked) == 7)


@pytest.mark.parametrize("wrong", [
    {"sentence": " \n "}, {"sentence": 5}, {"sentence": "x" * 301}, {"sentence": "the oven", "minutes": 0},
    {"sentence": "the oven", "minutes": 721}, {"sentence": "the oven", "minutes": True},
    {"sentence": "the oven", "minutes": 1.5}, {"sentence": "the oven", "display": 0},
])
def test_a_request_it_cannot_take(make, wrong):
    it = make()
    with pytest.raises(ValueError):
        it.board.ask(**wrong)
    assert it.feed() is None


# ------------------------------------------------------- the data, the record

def test_the_view_follows_the_feeds(make, monkeypatch):
    monkeypatch.setattr("providers.asked_screen.FRESH_SECONDS", 0.05)
    it = make(COMPOSE)
    it.board.drawn(composing(it), "page", BRIEF, REPORT)
    it.store.write("oven", {"temperature": 100, "cook": "Somebody"})
    until(lambda: it.feed()["feeds"]["oven"] == {"temperature": 212.0})
    it.board.ask("the oven")
    assert "feeds" not in it.feed()


def test_everything_is_written_down(make):
    it = make('{"compose": ["nothing"]}', COMPOSE, "chosen", "a brief")
    job = composing(it, "How hot is it?")
    for kind in ("pick", "screen"):
        it.board.answer(job, "page", it.board.model(job, "page", kind, "s", "u", [], {}), 5)
    it.board.drawn(job, "page", BRIEF, {**REPORT, "sent_back": ["no such widget"]})
    it.board.looked(job, "page", None, {"took": "first", "why": "nothing to change"})
    it.board.end()
    record, = it.records()
    assert record["sentence"] == "How hot is it?"
    assert [q["answer"] for q in record["question"]] == ['{"compose": ["nothing"]}', COMPOSE]
    assert "no feed nothing" in record["question"][1]["turns"][1]["content"], "what went back"
    assert [(c["kind"], c["answer"]) for c in record["model"]] == [("pick", "chosen"), ("screen", "a brief")]
    assert all(c["seconds"] is not None for c in record["question"] + record["model"])
    assert record["first"] == {"brief": BRIEF, "report": {**REPORT, "sent_back": ["no such widget"]}}
    assert record["look"]["report"]["why"] == "nothing to change" and record["ended"]["why"] == "ended"
    assert {"routed", "claimed", "stands", "looked"} <= set(record["seconds"])


def test_only_the_newest_records_are_kept(make, monkeypatch):
    monkeypatch.setattr("providers.asked_screen.KEEP_RECORDS", 3)
    it = make()
    for _ in range(5):
        it.board.ask("the oven")
    assert len(it.records()) == 3


# ------------------------------------------------------ over HTTP, on and off

@pytest.fixture
def serve(make, monkeypatch):
    servers = []

    def _serve(*answers, on=True):
        it = make(*answers)
        monkeypatch.setattr(ds, "store", it.store)
        monkeypatch.setattr(ds, "scheduler", None)
        monkeypatch.setattr(ds, "asked_screens", it.board if on else None)
        server = ds.ThreadingHTTPServer(("127.0.0.1", 0), ds.DashboardHandler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()

        def post(path, body=None, action="screen", method="POST"):
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}{path}", method=method,
                data=json.dumps(body or {}).encode() if method == "POST" else None,
                headers={"X-Dashboard-Action": action} if action else {})
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as e:
                return e.code, json.load(e)
        it.post, it.port = post, server.server_port
        return it
    yield _serve
    for server in servers:
        server.shutdown()
        server.server_close()


def test_the_whole_way_over_http(serve):
    it = serve(COMPOSE, "a brief")
    status, how = it.post("/api/screen", {"sentence": "How hot is it?", "minutes": 5, "by": "Assistant"})
    assert (status, how["state"]) == (200, "working")
    until(lambda: it.feed()["step"] == "compose")
    mine = {"id": how["id"], "page": "p"}
    assert it.post("/api/screen/job", {**mine, "claim": True}) == (200, {"ok": True, "yours": True})
    status, asked = it.post("/api/screen/model", {**mine, "kind": "screen", "system": "s", "user": "u", "turns": [], "schema": {}})
    assert it.post("/api/screen/model", {**mine, "number": asked["number"]}) == (200, {"ok": True, "done": True, "text": "a brief"})
    assert it.post("/api/screen/job", {**mine, "first": {"brief": BRIEF, "report": REPORT}})[0] == 200
    assert it.post("/api/screen/job", {**mine, "look": {"brief": None, "report": {}}})[0] == 200
    assert it.feed()["state"] == "standing"
    assert it.post("/api/screen", {"id": how["id"]}) == (200, {"ok": True, "ended": True})
    assert it.feed() is None
    assert it.post("/api/screen/job", {**mine, "claim": True})[0] == 410


def test_what_is_refused_over_http(serve):
    it = serve()
    assert it.post("/api/screen", {"sentence": "the oven"}, action=None)[0] == 403
    assert it.post("/api/screen", {"sentence": "the oven"}, action="message")[0] == 403
    assert it.post("/api/screen", {"sentence": "x" * 5000})[0] == 413
    assert it.post("/api/screen", {"sentence": ""})[0] == 400
    assert it.post("/api/screen", method="GET")[0] == 404
    it.model.has_model = False
    assert it.post("/api/screen", {"sentence": "Something else"})[0] == 503


@pytest.mark.parametrize("path", ["/api/screen", "/api/screen/job", "/api/screen/model"])
def test_off_there_is_no_such_address(serve, path):
    assert serve(on=False).post(path, {"sentence": "the oven"}) == (404, {"error": "Not found"})


@pytest.mark.parametrize("settings, on", [({}, False), ({"asked-screen.enabled": "false"}, False),
                                          ({"asked-screen.enabled": "true"}, True)])
def test_only_the_settings_turn_it_on(monkeypatch, tmp_path, settings, on):
    store = SpoolStore(str(tmp_path / "spool"), cards=Cards())
    monkeypatch.setattr(ds, "store", store)
    monkeypatch.setattr(ds, "config", DefaultsConfigProvider({
        "paths.cache_dir": str(tmp_path), "layout.layouts_dir": str(tmp_path), **settings}))
    monkeypatch.setattr(ds, "secrets", SimpleNamespace(get=lambda key, default=None: default))
    made = ds.asked_screens_from_config()
    assert (made is not None) is on
    assert ("asked-screen" in store.manifest()) is on, "off, no page hears of such a feed"


# ------------------------------------------------------- through the MCP server

@pytest.fixture
def assistant(serve, tmp_path):
    def _assistant(*answers, on=True, settings=True):
        it = serve(*answers, on=on)
        url = f"http://127.0.0.1:{it.port}"
        it.mcp = mcp.Dashboard(DefaultsConfigProvider({
            "dashboard.name": "sample", "layout.form_factors": "landscape",
            **({"asked-screen.enabled": "true"} if settings else {})}), api_url=url)

        def call(name, **arguments):
            said = mcp.answer(it.mcp, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                       "params": {"name": name, "arguments": arguments}}, "assistant")
            if "error" in said:
                return said["error"]["message"], True
            result = said["result"]
            text = result["content"][0]["text"]
            return (text if result["isError"] else json.loads(text)), result["isError"]
        it.call = call
        return it
    return _assistant


def listed(dashboard, method):
    return mcp.answer(dashboard, {"jsonrpc": "2.0", "id": 1, "method": method}, "assistant")["result"]


def test_an_assistant_asks_for_a_saved_screen_and_ends_it(assistant):
    it = assistant()
    said, failed = it.call("ask_screen", sentence="Show me the oven", minutes=20)
    assert not failed and said["showing"] == "the saved screen 'kitchen'" and said["on"] == "display 1"
    assert it.feed()["by"] == "Assistant"
    status = it.call("get_status")[0]["asked_screen"]
    assert status["sentence"] == "Show me the oven" and status["until"] == said["until"]
    assert it.call("end_screen") == ({"ended": True}, False)
    assert it.call("end_screen")[0]["ended"] is False
    assert it.call("get_status")[0]["asked_screen"] is None


def test_an_assistant_hears_what_was_made(assistant):
    it = assistant(COMPOSE)

    def page():
        until(lambda: it.feed() and it.feed()["step"] == "compose")
        it.board.claim(it.feed()["id"], "p")
        it.board.drawn(it.feed()["id"], "p", BRIEF, REPORT)
    threading.Thread(target=page, daemon=True).start()
    said, failed = it.call("ask_screen", sentence="How hot is it?")
    assert not failed and said["showing"] == "a new screen, 'Oven'" and said["frames"] == ["Heat"]
    assert said["on"] == "every display"


def test_an_assistant_hears_what_went_wrong(assistant, monkeypatch):
    it = assistant('{"cannot": "No feed knows the bus times"}')
    said, failed = it.call("ask_screen", sentence="When does the bus go?")
    assert failed and "No feed knows the bus times" in said
    assert it.call("ask_screen", sentence="the oven", minutes=0)[1]
    it.model.there = False
    said, failed = it.call("ask_screen", sentence="Something else")
    assert failed and "Nothing was begun" in said
    it.model.there, it.model.answers = True, [threading.Event(), None]
    monkeypatch.setattr(mcp, "MOST_WAIT", 0)
    said, failed = it.call("ask_screen", sentence="Something else")
    assert not failed and "still being made" in said["note"]


def test_off_an_assistant_is_told_of_no_such_tool(assistant):
    it = assistant(on=False, settings=False)
    tools = [tool["name"] for tool in listed(it.mcp, "tools/list")["tools"]]
    assert "write_message" in tools and not {"ask_screen", "end_screen"} & set(tools)
    looks = it.mcp.looks()
    assert listed(it.mcp, "initialize")["instructions"] == mcp.instructions_for(looks)
    assert "ask_screen" not in mcp.instructions_for(looks) and mcp.tools_for(looks) == listed(it.mcp, "tools/list")["tools"]
    assert "asked_screen" not in it.call("get_status")[0]
    assert it.call("ask_screen", sentence="the oven") == ("Unknown tool: ask_screen", True)


def test_on_an_assistant_is_told_of_two_more(assistant):
    it = assistant()
    tools = {tool["name"]: tool for tool in listed(it.mcp, "tools/list")["tools"]}
    assert set(tools) == {tool["name"] for tool in mcp.tools_for([])} | {"ask_screen", "end_screen"}
    assert "ask_screen" in listed(it.mcp, "initialize")["instructions"]


def test_a_server_that_was_not_restarted_since(assistant):
    said, failed = assistant(on=False).call("ask_screen", sentence="the oven")
    assert failed and "not restarted" in said
