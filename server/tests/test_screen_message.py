"""Tests for the message over every display (providers/screen_message.py)."""

import http.client
import json
import threading
import time
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from providers import screen_message
from providers.screen_message import (
    LEAD_SECONDS, STREAM_MAX_CHARS, MessageBoard, MessageGone, clean_text, whole_words)


@pytest.fixture
def board():
    out = []
    board = MessageBoard(out.append)
    board.out = out
    yield board
    board.clear()


class TestText:
    def test_keeps_the_words_and_the_lines(self):
        assert clean_text(" Do not seek blame, \r\n\n do  not seek\tanger\x00\n") == \
            "Do not seek blame,\ndo not seek anger"

    @pytest.mark.parametrize("text", ["", " \n ", None, 5, "x" * 201, "a\n" * 7])
    def test_nothing_or_too_much(self, text):
        with pytest.raises(ValueError):
            clean_text(text)


class TestBoard:
    def test_starts_empty_and_starts_late_enough_for_every_display(self, board):
        assert board.out == [None]
        before = time.time() * 1000
        shown = board.show("Hello", 30)
        assert board.out[-1] == shown and shown["text"] == "Hello"
        assert -1 <= shown["starts"] - before - LEAD_SECONDS * 1000 < 1000
        assert shown["until"] - shown["starts"] == 30_000

    def test_says_whose_words_they_are_only_when_told(self, board):
        assert "sender" not in board.show("Hello") and "sender" not in board.show("Hello", sender=" ")
        alex = board.show("Hello", sender=" Alex\n", person=True)
        assert alex["sender"] == "Alex" and alex["person"] is True
        assert board.show("Hello", sender="Assistant")["person"] is False

    @pytest.mark.parametrize("sender", [5, "x" * 25])
    def test_a_bad_sender_changes_nothing(self, board, sender):
        with pytest.raises(ValueError):
            board.show("Hello", sender=sender)
        assert board.out == [None]

    def test_the_same_words_again_are_a_new_message(self, board):
        assert board.show("Hello")["id"] != board.show("Hello")["id"]

    @pytest.mark.parametrize("seconds", [9, 3601, "60", 10.5, True, None])
    def test_bad_times_change_nothing(self, board, seconds):
        with pytest.raises(ValueError):
            board.show("Hello", seconds)
        assert board.out == [None]

    def test_goes_when_its_time_is_up_but_never_takes_a_newer_one(self, board, monkeypatch):
        monkeypatch.setattr(screen_message, "LEAD_SECONDS", 0.1)
        monkeypatch.setattr(screen_message, "SECONDS", (0, 3600))
        board.show("Short", 0)
        time.sleep(0.4)
        assert board.out[-1] is None
        board.show("One", 0)
        newer = board.show("Two", 60)
        time.sleep(0.4)
        assert board.out[-1] == newer
        board._expire("another")
        assert board.out[-1] == newer


class TestGrowing:
    """A message that is still being written."""

    def test_only_whole_words_go_out_and_nothing_before_the_first(self, board):
        message_id = board.start(20)
        board.more(message_id, "Expect da")
        assert board.out[-1]["text"] == "Expect" and board.out[-1]["streamed"] == "growing"
        board.more(message_id, "mp")
        assert len(board.out) == 2  # nothing new to see
        board.more(message_id, " paths,\n\n few")
        assert board.out[-1]["text"] == "Expect damp paths,"
        board.more(message_id, "er")
        whole = board.end(message_id)
        assert board.out[-1] == whole and whole["text"] == "Expect damp paths,\nfewer"
        assert whole["streamed"] == "done" and whole["until"] - whole["ended"] == 20_000
        assert {m["id"] for m in board.out[1:]} == {message_id}

    def test_the_displays_keep_what_they_have_until_the_first_word(self, board):
        shown = board.show("Hello")
        message_id = board.start()
        assert board.out[-1] == shown
        board.more(message_id, "New ")
        assert board.out[-1]["text"] == "New"
        assert board.end(board.start()) is None  # no words at all: nothing changes
        assert board.out[-1]["text"] == "New"

    def test_one_that_is_announced_is_there_before_its_first_word(self, board):
        message_id = board.start(20, sender="Assistant", announce=True)
        waiting = board.out[-1]
        assert waiting["streamed"] == "waiting" and waiting["text"] == "" and waiting["sender"] == "Assistant"
        assert waiting["until"] > time.time() * 1000 + screen_message.FIRST_WORD_SECONDS * 1000
        board.more(message_id, "Now ")
        assert board.out[-1]["text"] == "Now" and board.out[-1]["id"] == waiting["id"]
        assert board.end(message_id)["person"] is False

    def test_one_that_was_announced_and_never_came_says_so_and_goes(self, board, monkeypatch):
        monkeypatch.setattr(screen_message, "FIRST_WORD_SECONDS", 0.1)
        monkeypatch.setattr(screen_message, "FAILED_SECONDS", 0.2)
        board.start(announce=True)
        time.sleep(0.2)
        assert board.out[-1]["streamed"] == "broken" and board.out[-1]["text"] == ""
        time.sleep(0.3)
        assert board.out[-1] is None

    def test_taken_away_or_replaced_its_writer_hears_of_it(self, board):
        for stop, why in ((board.clear, "taken-away"), (lambda: board.show("Other"), "replaced"), (board.start, "replaced")):
            message_id = board.start()
            board.more(message_id, "One two ")
            stop()
            now = board.out[-1]
            for add in (lambda: board.more(message_id, "three "), lambda: board.end(message_id), lambda: board.check(message_id)):
                with pytest.raises(MessageGone) as gone:
                    add()
                assert gone.value.why == why
            assert board.out[-1] == now

    def test_a_writer_that_goes_quiet_is_given_up(self, board, monkeypatch):
        monkeypatch.setattr(screen_message, "STALL_SECONDS", 0.1)
        message_id = board.start(10)
        board.more(message_id, "The way round by the ")
        time.sleep(0.4)
        assert board.out[-1]["streamed"] == "broken" and board.out[-1]["text"] == "The way round by the"
        with pytest.raises(MessageGone):
            board.more(message_id, "lake ")

    def test_a_writer_that_never_starts_changes_nothing(self, board, monkeypatch):
        monkeypatch.setattr(screen_message, "FIRST_WORD_SECONDS", 0.1)
        message_id = board.start()
        time.sleep(0.3)
        assert board.out == [None]
        with pytest.raises(MessageGone):
            board.more(message_id, "Late ")

    def test_its_time_runs_from_its_last_word(self, board, monkeypatch):
        monkeypatch.setattr(screen_message, "SECONDS", (0, 3600))
        monkeypatch.setattr(screen_message, "READ_GRACE_SECONDS", 0)
        message_id = board.start(0)
        board.more(message_id, "One ")
        time.sleep(0.2)
        assert board.out[-1]["text"] == "One"
        board.end(message_id)
        time.sleep(0.3)
        assert board.out[-1] is None

    def test_a_long_one_stays_until_it_can_be_read(self, board):
        message_id = board.start(10)
        board.more(message_id, "word " * 320)
        shown = board.end(message_id)
        assert 100 <= (shown["until"] - shown["ended"]) / 1000 <= 112

    def test_too_much_ends_at_a_whole_word(self, board):
        message_id = board.start()
        with pytest.raises(MessageGone, match="full"):
            for _ in range(1000):
                board.more(message_id, "word and ")
        last = board.out[-1]
        assert last["streamed"] == "broken" and len(last["text"]) <= STREAM_MAX_CHARS
        assert set(last["text"].split()) == {"word", "and"}
        assert whole_words("x" * 3000, ended=True) == ("x" * STREAM_MAX_CHARS, False)

    def test_a_listener_wakes_at_each_change(self, board):
        seen = board.wait(None, 5)
        assert board.wait(seen, 0.05) == seen
        message_id = board.start()
        threading.Timer(0.1, board.more, [message_id, "Now "]).start()
        began = time.monotonic()
        assert board.wait(seen, 5) != seen and time.monotonic() - began < 1


class TestEndpoint:
    @pytest.fixture
    def post(self, monkeypatch, board):
        import dashboard_server as ds
        monkeypatch.setattr(ds, "message_board", board)
        monkeypatch.setattr(ds, "store", SimpleNamespace(read=lambda feed: {"feed": feed, "data": board.out[-1]}))
        monkeypatch.setattr(ds, "MESSAGE_EVENTS_IDLE_SECONDS", 0.3)
        server = ThreadingHTTPServer(("127.0.0.1", 0), ds.DashboardHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def post(body, action="message", path="/api/message"):
            connection = http.client.HTTPConnection(*server.server_address, timeout=5)
            connection.request("POST", path, body, {"X-Dashboard-Action": action})
            response = connection.getresponse()
            answer = json.loads(response.read())
            connection.close()
            return response.status, answer

        post.address = server.server_address
        yield post
        server.shutdown()
        server.server_close()

    def test_show_and_clear(self, post, board):
        status, answer = post(json.dumps({"text": "Do not seek blame,\ndo not seek anger", "seconds": 20}))
        assert status == 200 and board.out[-1] == answer["message"]
        assert post("")[0] == 200 and board.out[-1] is None

    def test_refusals(self, post, board):
        assert post(json.dumps({"text": "x"}), action="tv-input")[0] == 403
        for body in ("{", "[]", '{"text": ""}', '{"text": "x", "seconds": 1}', b"\xff"):
            assert post(body)[0] == 400
        assert post("x" * 5000)[0] == 413
        assert board.out == [None]

    def test_a_growing_message_reaches_a_page_that_listens(self, post, board):
        def stream(**body):
            return post(json.dumps(body), path="/api/message/stream")

        listening = http.client.HTTPConnection(*post.address, timeout=5)
        listening.request("GET", "/api/message/events")
        events = listening.getresponse()
        assert events.getheader("Content-Type") == "text/event-stream"
        assert events.getheader("X-Accel-Buffering") == "no"

        def heard():
            while True:
                line = events.readline()
                if line.startswith(b"data: "):
                    return json.loads(line[6:])["data"]

        assert heard() is None  # what there is now, at once
        assert events.readline() == b"\n" and events.readline() == b": still here\n"
        message_id = stream(seconds=30)[1]["id"]
        assert stream(id=message_id, more="Hello the")[0] == 200
        assert heard()["text"] == "Hello"
        assert stream(id=message_id, more="re", end=True)[0] == 200
        done = heard()
        assert done["text"] == "Hello there" and done["streamed"] == "done"
        events.close()
        listening.close()
        time.sleep(0.7)  # the server finds the page gone at its next word to it

    def test_refusals_of_a_growing_message(self, post, board):
        path = "/api/message/stream"
        assert post("{}", action="tv-input", path=path)[0] == 403
        assert post(json.dumps({"seconds": 1}), path=path)[0] == 400
        assert post(json.dumps({"id": "x", "more": "y"}), path=path)[0] == 410
        message_id = post("{}", path=path)[1]["id"]
        assert post(json.dumps({"id": message_id, "more": 5}), path=path)[0] == 400
        assert board.out == [None]
