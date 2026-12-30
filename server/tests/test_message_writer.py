"""Tests for the message the dashboard's own model writes (providers/message_writer.py), from the
model's stream (providers/llm/) to the MCP tool. The model is a pretend one that streams over HTTP."""

import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

import dashboard_mcp as mcp
from providers import message_writer, screen_message
from providers.config import DefaultsConfigProvider
from providers.llm.base import AnswerOnly, LLMEmptyAnswer, LLMProviderChain, LLMStreamError
from providers.llm.openwebui import OpenWebUIProvider
from providers.message_writer import MAX_FACTS, OUTCOMES, MessageWriter, WriterUnavailable, _Words
from providers.screen_message import FAILED_SECONDS, STREAM_MAX_CHARS, MessageBoard


def said(text):
    return {"choices": [{"delta": {"content": text}}]}


def thought(text):
    return {"choices": [{"delta": {"reasoning_content": text}}]}


END = {"choices": [{"delta": {}, "finish_reason": "stop"}]}
DONE = "[DONE]"
HANG_UP = "hang up"


class PretendModel:
    """Streams `steps`, one after another: an object or DONE to send, seconds to wait, HANG_UP."""

    def __init__(self):
        self.steps, self.status, self.whole = [], 200, None
        self.asked = []
        self.stopped = threading.Event()  # its caller hung up before the end
        model = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                model.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(model.status)
                if model.whole is not None:
                    body = json.dumps(model.whole).encode()
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                try:
                    self.wfile.write(b": hello\n\n")
                    for step in list(model.steps):
                        if step == HANG_UP:
                            return
                        if isinstance(step, (int, float)):
                            time.sleep(step)
                            continue
                        text = step if isinstance(step, str) else json.dumps(step)
                        self.wfile.write(f"data: {text}\n\n".encode())
                except OSError:
                    model.stopped.set()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1/chat/completions"


@pytest.fixture
def model():
    model = PretendModel()
    yield model
    model.server.shutdown()
    model.server.server_close()


@pytest.fixture
def provider(model):
    return OpenWebUIProvider(endpoint=model.url, token="made-up", model="pretend")


@pytest.fixture
def board():
    out = []
    board = MessageBoard(out.append)
    board.out = out
    yield board
    board.clear()


def chain_of(*providers):
    chain = LLMProviderChain(DefaultsConfigProvider({"llm.providers": ""}), None)
    chain._providers = [(provider, None, {}) for provider in providers]
    return chain


@pytest.fixture
def writer(board, provider):
    return MessageWriter(board, chain_of(provider))


def answer(*pieces):
    return [thought("Three facts, "), thought("two sentences."), *map(said, pieces), END, DONE]


class TestThinking:
    @pytest.mark.parametrize("pieces,answer", [
        (["Rain ", "at three"], "Rain at three"),
        (["<think>who is it for</think>Rain"], "Rain"),
        (["<th", "ink", "ing>hm</thin", "king>", "Rain"], "Rain"),
        (["<think>a < b", "</", "think>1 <", " 2"], "1 < 2"),
        (["One <think>and"], "One "),
        (["Less than <"], "Less than <"),
        (["<think>never closed <"], ""),
    ])
    def test_only_the_answer_comes_through(self, pieces, answer):
        only = AnswerOnly()
        assert "".join(map(only.add, pieces)) + only.rest() == answer

    def test_thinking_that_was_not_marked_is_no_answer(self):
        only = AnswerOnly()
        only.add("They want two sentences.")
        with pytest.raises(LLMStreamError, match="thinking"):
            only.add("</think>Rain")


class TestStream:
    def test_pieces_come_as_they_are_written_and_thinking_is_empty(self, model, provider):
        model.steps = [thought("hm"), 0.3, said("Rain"), 0.3, said(" at three"), END, DONE]
        began, came = time.monotonic(), []
        for piece in provider.stream("What of the rain?", system="Be short", reasoning_effort="low"):
            came.append((piece, time.monotonic() - began))
        assert [piece for piece, _ in came] == ["", "Rain", " at three", ""]
        assert came[0][1] < 0.2 and 0.25 < came[1][1] < 0.5 and came[2][1] > 0.55
        asked = model.asked[0]
        assert asked["stream"] is True and asked["reasoning_effort"] == "low" and "chat_id" not in asked
        assert [m["content"] for m in asked["messages"]] == ["Be short", "What of the rain?"]

    @pytest.mark.parametrize("steps,error,why", [
        ([said("Rain at"), HANG_UP], LLMStreamError, "ended in the middle"),
        ([said("Rain at"), {"choices": [{"delta": {}, "finish_reason": "length"}]}, DONE], LLMStreamError, "limit"),
        ([thought("hm"), {"choices": [{"delta": {}, "finish_reason": "length"}]}, DONE], LLMEmptyAnswer, "limit"),
        ([thought("hm"), END, DONE], LLMEmptyAnswer, "nothing"),
        ([said("Rain"), {"error": {"message": "out of memory"}}], LLMStreamError, "out of memory"),
    ])
    def test_an_answer_that_is_not_whole_says_so(self, model, provider, steps, error, why):
        model.steps = steps
        with pytest.raises(error, match=why):
            list(provider.stream("x"))

    def test_a_server_that_does_not_stream(self, model, provider):
        model.whole = {"choices": [{"message": {"content": "<think>hm</think>Rain", "reasoning_content": "x"},
                                    "finish_reason": "stop"}]}
        assert list(provider.stream("x")) == ["Rain"]

    def test_a_refusal_and_a_server_that_is_not_there(self, model, provider):
        model.status, model.whole = 404, {"detail": "no such thing"}
        with pytest.raises(LLMStreamError, match="404"):
            list(provider.stream("x"))
        assert provider.is_available()
        model.server.shutdown()
        model.server.server_close()
        with pytest.raises(LLMStreamError):
            list(provider.stream("x"))
        assert not provider.is_available()  # for a minute, as after complete()

    def test_closing_it_stops_the_model(self, model, provider):
        model.steps = [said("word "), 0.05] * 100
        pieces = provider.stream("x")
        assert next(pieces) == "word "
        pieces.close()
        assert model.stopped.wait(3)


class TestChain:
    def test_the_next_one_is_asked_only_before_the_first_word(self, model, provider):
        plain = SimpleNamespace(name="plain", complete=lambda prompt, **_: "Sun at noon")
        model.steps = [thought("hm"), HANG_UP]
        assert "".join(chain_of(provider, plain).stream("x")) == "Sun at noon"
        model.steps = [said("Rain at"), HANG_UP]
        came = []
        with pytest.raises(LLMStreamError):
            for piece in chain_of(provider, plain).stream("x"):
                came.append(piece)
        assert came == ["Rain at"]

    def test_no_model_or_none_that_answers(self):
        silent = SimpleNamespace(name="silent", complete=lambda prompt, **_: None)
        for chain in (chain_of(), chain_of(silent)):
            with pytest.raises(LLMStreamError):
                list(chain.stream("x"))
        assert not chain_of().has_model and chain_of(silent).has_model


class TestWords:
    def test_marks_go_and_words_come_when_they_are_finished(self):
        words = _Words()
        assert words.add("## **Rai").split() == []
        assert words.add("n** at `thr").split() == ["Rain", "at"]
        assert words.add("ee`.\n\nThen *sun").split() == ["three.", "Then"]
        assert words.add("*", last=True).split() == ["sun"]

    def test_a_line_break_stays(self):
        words = _Words()
        text = words.add("Rain.\nSu") + words.add("n.", last=True)
        assert screen_message.whole_words(text, ended=True)[0] == "Rain.\nSun."


class TestWriter:
    def test_the_displays_from_the_call_to_the_last_word(self, model, writer, board):
        model.steps = [0.3, *answer("Rain rea", "ches the la", "ke at three", ". Bring", " a coat.")]
        result = writer.write("The weather, in two sentences", "Rain at the lake: 3 PM", 30, "Assistant")
        waiting, *growing, done = board.out[1:]
        assert waiting["streamed"] == "waiting" and waiting["text"] == ""
        assert [m["text"] for m in growing] == [
            "Rain", "Rain reaches the", "Rain reaches the lake at", "Rain reaches the lake at three.",
            "Rain reaches the lake at three. Bring a", done["text"]] and {m["streamed"] for m in growing} == {"growing"}
        assert done["streamed"] == "done" and done["text"] == "Rain reaches the lake at three. Bring a coat."
        for message in board.out[1:]:
            assert message["sender"] == "Assistant" and message["person"] is False
            assert message["id"] == waiting["id"]
        assert result["outcome"] == "whole" and result["text"] == done["text"] and result["seconds"] == 30
        assert 0.3 <= result["first_word_after"] <= result["written_after"] < 2
        assert "Rain at the lake: 3 PM" in model.asked[0]["messages"][1]["content"]

    def test_no_word_is_ever_changed_once_it_is_shown(self, model, writer, board):
        text = "Fog lifts by ten, then sun until evening.\nThe path round the lake is open again."
        model.steps = answer(*(text[i:i + 3] for i in range(0, len(text), 3)))
        writer.write("The day")
        shown = [m["text"].split() for m in board.out[2:]]
        assert shown[-1] == text.split()
        for before, after in zip(shown, shown[1:]):
            assert after[:len(before)] == before

    def test_thinking_never_reaches_the_displays(self, model, writer, board):
        model.steps = [thought("SECRET"), said("<thi"), said("nk>SECRET </think>Rain "), said("later."), END, DONE]
        assert writer.write("The weather")["text"] == "Rain later."
        assert "SECRET" not in json.dumps(board.out)

    @pytest.mark.parametrize("steps,outcome", [
        ([HANG_UP], "no-answer"),
        ([thought("hm"), {"error": "gone"}], "no-answer"),
        ([thought("hm"), END, DONE], "empty"),
        ([said(" \n"), END, DONE], "empty"),
    ])
    def test_no_words_at_all(self, model, writer, board, steps, outcome):
        model.steps = steps
        result = writer.write("The weather", sender="Assistant")
        assert result["outcome"] == outcome and result["text"] == "" and result["seconds"] is None
        last = board.out[-1]
        assert last["text"] == "" and last["streamed"] == "broken" and last["sender"] == "Assistant"
        assert last["until"] - last["ended"] == FAILED_SECONDS * 1000

    def test_that_none_came_is_not_said_for_ever(self, model, writer, board, monkeypatch):
        monkeypatch.setattr(screen_message, "FAILED_SECONDS", 0.1)
        model.steps = [HANG_UP]
        writer.write("The weather")
        time.sleep(0.4)
        assert board.out[-1] is None

    def test_it_stops_half_way(self, model, writer, board):
        model.steps = [said("Rain reaches the la"), HANG_UP]
        result = writer.write("The weather")
        assert result["outcome"] == "broken" and result["text"] == "Rain reaches the" and result["seconds"] == 60
        assert board.out[-1]["streamed"] == "broken" and board.out[-1]["text"] == "Rain reaches the"

    def test_it_never_begins(self, model, writer, board, monkeypatch):
        monkeypatch.setattr(message_writer, "FIRST_WORD_SECONDS", 0.4)
        model.steps = [thought("hm"), 0.1] * 50
        began = time.monotonic()
        assert writer.write("The weather")["outcome"] == "no-answer"
        assert time.monotonic() - began < 1.5 and board.out[-1]["streamed"] == "broken"
        assert model.stopped.wait(3)

    def test_it_never_ends(self, model, writer, board, monkeypatch):
        monkeypatch.setattr(message_writer, "FIRST_WORD_SECONDS", 0.2)
        monkeypatch.setattr(message_writer, "WHOLE_SECONDS", 0.8)
        model.steps = [said("Rain and "), 0.1] * 50
        result = writer.write("The weather")
        assert result["outcome"] == "broken" and result["text"].startswith("Rain and Rain")
        assert board.out[-1]["streamed"] == "broken" and model.stopped.wait(3)

    def test_it_goes_quiet_in_the_middle(self, model, writer, board, monkeypatch):
        monkeypatch.setattr(screen_message, "STALL_SECONDS", 0.2)
        model.steps = [said("Rain and "), 1.5, said("sun."), END, DONE]
        began = time.monotonic()
        result = writer.write("The weather")
        assert result["outcome"] == "broken" and result["text"] == "Rain and" and time.monotonic() - began < 1.4

    def test_it_writes_too_much(self, model, writer, board):
        model.steps = answer(*["word and "] * 400)
        assert writer.write("A story")["outcome"] == "too-long"
        assert board.out[-1]["streamed"] == "broken" and len(board.out[-1]["text"]) <= STREAM_MAX_CHARS

    @pytest.mark.parametrize("thinking", [True, False])
    def test_taken_away_the_model_is_stopped(self, model, writer, board, thinking):
        model.steps = [thought("hm") if thinking else said("Rain and "), 0.1] * 50
        threading.Timer(0.4, board.clear).start()
        result = writer.write("The weather")
        assert result["outcome"] == "taken-away" and board.out[-1] is None
        assert model.stopped.wait(3) and board.out[-1] is None

    def test_a_second_one_takes_the_first_ones_place(self, model, writer, board):
        model.steps = [said("Rain and "), 0.1] * 50
        first = []
        thread = threading.Thread(target=lambda: first.append(writer.write("The weather")))
        thread.start()
        time.sleep(0.4)
        model.steps = answer("Supper is at six.")
        second = writer.write("Supper")
        thread.join(3)
        assert first[0]["outcome"] == "replaced" and second["outcome"] == "whole"
        assert board.out[-1]["text"] == "Supper is at six." and model.stopped.wait(3)
        ids = [m["id"] for m in board.out[1:]]
        assert ids == sorted(ids, key=ids.index) and len(set(ids)) == 2  # the first one's words never come back

    def test_a_message_that_was_sent_whole_takes_its_place(self, model, writer, board):
        model.steps = [thought("hm"), 0.1] * 50
        threading.Timer(0.3, board.show, ["Supper"]).start()
        assert writer.write("The weather")["outcome"] == "replaced"
        assert board.out[-1]["text"] == "Supper"

    @pytest.mark.parametrize("request_", [
        {"about": ""}, {"about": None}, {"about": "x" * 501}, {"about": "x", "facts": 5},
        {"about": "x", "facts": "y" * (MAX_FACTS + 1)}, {"about": "x", "seconds": 5}, {"about": "x", "sender": "y" * 25}])
    def test_a_request_it_cannot_take_changes_nothing(self, model, writer, board, request_):
        with pytest.raises(ValueError):
            writer.write(**request_)
        assert board.out == [None] and not model.asked

    def test_with_no_model_to_ask_nothing_is_announced(self, provider, board):
        provider._down_until = time.time() + 60
        for chain in (chain_of(), chain_of(provider)):
            with pytest.raises(WriterUnavailable):
                MessageWriter(board, chain).write("The weather")
        assert board.out == [None]


class TestFromTheTool:
    """The MCP tool, the dashboard server and the pretend model, over HTTP."""

    @pytest.fixture
    def dash(self, monkeypatch, board, writer):
        import dashboard_server as ds
        monkeypatch.setattr(ds, "message_board", board)
        monkeypatch.setattr(ds, "message_writer", writer)
        monkeypatch.setattr(ds, "store", SimpleNamespace(
            read=lambda feed: {"feed": feed, "version": "1", "data": board.out[-1]},
            manifest_etag=lambda: "1", manifest=lambda: {"message": {"updated": "now"}}))
        server = ThreadingHTTPServer(("127.0.0.1", 0), ds.DashboardHandler)
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        yield mcp.Dashboard(DefaultsConfigProvider({"dashboard.name": "example"}),
                            api_url="http://127.0.0.1:%d" % server.server_address[1])
        server.shutdown()
        server.server_close()

    def call(self, dash, **arguments):
        reply = mcp.answer(dash, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "write_message", "arguments": arguments}}, "assistant")["result"]
        return reply["isError"], reply["content"][0]["text"]

    def test_a_message(self, dash, model, board):
        model.steps = answer("Rain at three.")
        failed, text = self.call(dash, about="The weather", facts="Rain, 3 PM", seconds=20)
        assert not failed and json.loads(text)["showing"] == "Rain at three."
        assert board.out[-1]["sender"] == "Assistant" and board.out[-1]["person"] is False

    @pytest.mark.parametrize("steps,says", [
        ([HANG_UP], "did not answer"), ([END, DONE], "nothing"), ([said("Rain at"), HANG_UP], "reads: 'Rain'")])
    def test_a_failure_is_an_error_that_says_which(self, dash, model, steps, says):
        model.steps = steps
        failed, text = self.call(dash, about="The weather", facts="")
        assert failed and says in text and "show_message" in text

    def test_dismissed_is_no_error_and_the_status_says_one_is_coming(self, dash, model, board):
        model.steps = [thought("hm"), 0.1] * 50
        seen = []

        def dismiss():
            seen.append(dash.get_status("assistant")["message_on_screen"])
            dash.clear_message("assistant")

        threading.Timer(0.3, dismiss).start()
        failed, text = self.call(dash, about="The weather", facts="")
        assert not failed and "took it away" in text and seen == ["(one is being written)"]

    def test_what_it_cannot_take(self, dash, model, writer):
        assert "about is empty" in self.call(dash, about=" ", facts="")[1]
        assert "facts is required" in self.call(dash, about="x")[1]
        writer._llm = chain_of()
        failed, text = self.call(dash, about="x", facts="")
        assert failed and "no model" in text
        assert not model.asked

    def test_only_with_the_header(self, dash):
        connection = http.client.HTTPConnection(dash._api.removeprefix("http://"), timeout=5)
        connection.request("POST", "/api/message/write", '{"about": "x"}')
        assert connection.getresponse().status == 403
        connection.close()

    def test_every_outcome_is_answered(self, dash, monkeypatch):
        for outcome in OUTCOMES:
            monkeypatch.setattr(dash, "_call", lambda *_, **__: (200, {
                "outcome": outcome, "text": "Rain", "seconds": 60, "first_word_after": 7.0}))
            failed, text = self.call(dash, about="x", facts="")
            assert failed is (outcome in ("no-answer", "empty", "broken", "too-long"))
            assert outcome == "whole" or OUTCOMES[outcome] in text
