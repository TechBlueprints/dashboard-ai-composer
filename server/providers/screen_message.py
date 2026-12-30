"""
A message over the whole of every display, for a while ("message" feed).

The feed's data is null, or one message:

    {"id", "text", "starts", "until"}     times in milliseconds since 1970

and, when it is known who it is from, "sender", their name, and "person": true
when that is a person and not an LLM.

The page draws it and types it out word by word (frontend/src/ScreenMessage.tsx).
It starts a few seconds after it was sent: every display has asked for its
feeds once more by then, so they all type the same word at the same time.

A message can also grow while someone is still writing it: start(), more() for
each piece as it comes, end(). It then carries "streamed" as well,

    "growing"   more is coming; "until" is when a page gives it up if it hears no more
    "done"      it is whole; its time runs from "ended", the last word
    "broken"    it stopped before its end: the writer failed, went quiet, or wrote too much

and is on the displays from its first word, with no wait: they hear of each
change over a connection they hold open (wait(), /api/message/events). Only
whole words go out, so no word is seen half written.

One that was announced is there before its first word too, with no text yet:

    "waiting"   it is being written; the page says so, and from whom
    "broken"    with no text: it never came; the page says that for FAILED_SECONDS

Kept in memory only: a restart of the server takes a message away.
"""

import re
import threading
import time

FEED = "message"
MAX_CHARS = 200
MAX_LINES = 6
MAX_SENDER = 24
SECONDS = (10, 3600)
DEFAULT_SECONDS = 60
LEAD_SECONDS = 5  # the page asks every 3

# A message that grows
STREAM_MAX_CHARS = 2000  # the page scrolls; this ends a writer that never stops
FIRST_WORD_SECONDS = 120  # a model may think first; nothing is on the displays until it writes
READ_PER_SECOND = 16  # characters: what the page moves the lines up by (RunningText.tsx)
READ_GRACE_SECONDS = 10  # and a last look
STALL_SECONDS = 20  # no new word for this long: the writer is gone
FAILED_SECONDS = 10  # how long the displays say that an announced message never came

KEEP_GONE = 20  # of so many growing messages it is known how they went

#: Why a growing message is no longer there to be added to
GONE = {
    "taken-away": "it was taken away",
    "replaced": "another message took its place",
    "full": f"it is full: {STREAM_MAX_CHARS} characters at most. What fitted is showing",
    "quiet": "nothing was added for too long",
    "ended": "it had ended",
}


class MessageGone(Exception):
    """The growing message is no longer there to be added to; `why` is one of GONE."""

    def __init__(self, why):
        super().__init__(GONE.get(why, "there is no such message"))
        self.why = why


def _tidy_lines(text):
    lines = ["".join(c if c.isprintable() else " " for c in line).split()
             for line in text.strip().splitlines()]
    return [" ".join(words) for words in lines if words]


def _check_seconds(seconds):
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not SECONDS[0] <= seconds <= SECONDS[1]:
        raise ValueError(f"seconds must be a whole number from {SECONDS[0]} to {SECONDS[1]}")


def clean_text(text):
    """The text with tidy lines. ValueError when there is nothing to show, or too much."""
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    lines = _tidy_lines(text)
    if not lines:
        raise ValueError("text is empty")
    if len(lines) > MAX_LINES or sum(map(len, lines)) > MAX_CHARS:
        raise ValueError(f"text is too long: {MAX_CHARS} characters on {MAX_LINES} lines at most")
    return "\n".join(lines)


def clean_sender(sender):
    """The name on one line, None for none. ValueError when it is no name, or too long."""
    if sender is None:
        return None
    if not isinstance(sender, str):
        raise ValueError("sender must be a string")
    name = " ".join(_tidy_lines(sender))
    if len(name) > MAX_SENDER:
        raise ValueError(f"sender is too long: {MAX_SENDER} characters at most")
    return name or None


def whole_words(text, ended=False):
    """(what of a growing text can be shown, whether it is all of it so far):
    its finished words, tidied, STREAM_MAX_CHARS of them at most."""
    if not ended:
        # The last word may still grow: it waits for the space after it
        text = text[:max((i + 1 for i, c in enumerate(text) if c.isspace()), default=0)]
    text = "\n".join(_tidy_lines(text))
    if len(text) <= STREAM_MAX_CHARS:
        return text, True
    whole = re.match(rf"(?s).{{0,{STREAM_MAX_CHARS}}}(?=\s)", text)
    return (whole.group().rstrip() if whole else text[:STREAM_MAX_CHARS]), False


class MessageBoard:
    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It holds the message it is given and counts down its time. Whose words "
            "they are is the caller's affair."
        ),
    }
    def __init__(self, write):
        self._write = write  # write(data) puts the feed out
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._revision = 0
        self._timer = None  # takes the message on the displays away
        self._on_display = None  # its id
        self._count = 0
        self._stream = None  # the message being written, if any
        self._stream_timer = None  # gives its writer up
        self._gone = {}  # why the last few of them are no longer being written, by id
        write(None)

    def show(self, text, seconds=DEFAULT_SECONDS, sender=None, person=False):
        """Show a message in place of any other. `seconds` counts from its first word;
        `sender` is the name of whose words they are, and `person` whether that is a person or an LLM."""
        text = clean_text(text)
        sender = clean_sender(sender)
        _check_seconds(seconds)
        with self._lock:
            starts = int((time.time() + LEAD_SECONDS) * 1000)
            message = {"id": self._new_id(starts), "text": text,
                       "starts": starts, "until": starts + seconds * 1000}
            message.update(_head(sender, person))
            self._drop_stream("replaced")
            self._put(message, LEAD_SECONDS + seconds)
        return message

    def clear(self):
        with self._lock:
            self._drop_stream("taken-away")
            self._put(None)

    # ---------------------------------------------------- a message that grows

    def start(self, seconds=DEFAULT_SECONDS, sender=None, person=False, announce=False):
        """Begin a message whose words are still to come; returns its id. The
        displays stay as they are until its first word, unless it is to be
        announced: then they say at once that it is coming. `seconds` counts from
        its last word, and is made longer where reading it all takes longer.
        `sender` and `person` as for show()."""
        _check_seconds(seconds)
        head = _head(clean_sender(sender), person)
        with self._lock:
            self._drop_stream("replaced")
            now = int(time.time() * 1000)
            self._stream = {"id": self._new_id(now), "raw": "", "shown": "", "seconds": seconds,
                            "starts": None, "head": head, "announced": announce}
            if announce:
                self._put({"id": self._stream["id"], "text": "", "starts": now,
                           "until": now + (FIRST_WORD_SECONDS + 5) * 1000, "streamed": "waiting", **head})
            self._wait_for_writer(FIRST_WORD_SECONDS)
            return self._stream["id"]

    def check(self, message_id):
        """MessageGone when this one is no longer being written."""
        with self._lock:
            self._writing(message_id)

    def more(self, message_id, text):
        """Add a piece, cut anywhere, spaces and line breaks included."""
        if not isinstance(text, str):
            raise ValueError("text must be a string")
        with self._lock:
            stream = self._writing(message_id)
            stream["raw"] += text
            shown, fits = whole_words(stream["raw"])
            if not fits:
                self._finish(shown, broken=True, why="full")
                raise MessageGone("full")
            if shown == stream["shown"]:
                return
            now = int(time.time() * 1000)
            stream["shown"] = shown
            stream["starts"] = stream["starts"] or now
            # A page that hears no more, for instance because this server is
            # gone, gives it up a little after the server would have
            self._put({"id": stream["id"], "text": shown, "starts": stream["starts"],
                       "until": now + (STALL_SECONDS + 5) * 1000, "streamed": "growing", **stream["head"]})
            self._wait_for_writer(STALL_SECONDS)

    def end(self, message_id, broken=False):
        """The last word has come, or (`broken`) no more will. Returns the message, None if it had no words."""
        with self._lock:
            shown, fits = whole_words(self._writing(message_id)["raw"], ended=not broken)
            return self._finish(shown, broken or not fits)

    def wait(self, revision, timeout):
        """The board's revision, as soon as it is another than `revision`, or after `timeout` seconds."""
        with self._changed:
            self._changed.wait_for(lambda: self._revision != revision, timeout)
            return self._revision

    # -------------------------------------------------- with the lock in hand

    def _new_id(self, starts):
        self._count += 1
        return f"{starts}-{self._count}"

    def _put(self, message, lasts=None):
        """Put a message, or None, on the displays; it goes by itself after `lasts` seconds."""
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if lasts is not None:
            self._timer = _later(lasts, self._expire, message["id"])
        self._on_display = message["id"] if message else None
        self._write(message)
        self._revision += 1
        self._changed.notify_all()

    def _writing(self, message_id):
        if not self._stream or self._stream["id"] != message_id:
            raise MessageGone(self._gone.get(message_id))
        return self._stream

    def _finish(self, shown, broken, why="ended"):
        stream = self._stream
        self._drop_stream(why)
        now = int(time.time() * 1000)
        if not shown:
            if stream["announced"]:
                self._put({"id": stream["id"], "text": "", "starts": now, "ended": now,
                           "until": now + FAILED_SECONDS * 1000, "streamed": "broken", **stream["head"]},
                          FAILED_SECONDS)
            return None
        starts = stream["starts"] or now
        read = starts / 1000 + len(shown) / READ_PER_SECOND + READ_GRACE_SECONDS
        lasts = max(stream["seconds"], round(read - now / 1000))
        message = {"id": stream["id"], "text": shown, "starts": starts, "ended": now,
                   "until": now + lasts * 1000, "streamed": "broken" if broken else "done", **stream["head"]}
        self._put(message, lasts)
        return message

    def _drop_stream(self, why):
        if self._stream_timer:
            self._stream_timer.cancel()
        if self._stream:
            self._gone[self._stream["id"]] = why
            while len(self._gone) > KEEP_GONE:
                del self._gone[next(iter(self._gone))]
        self._stream = self._stream_timer = None

    def _wait_for_writer(self, seconds):
        if self._stream_timer:
            self._stream_timer.cancel()
        self._stream_timer = _later(seconds, self._give_up, self._stream["id"], self._stream["shown"])

    # ----------------------------------------------------------- the timers'

    def _expire(self, message_id):
        with self._lock:
            if message_id == self._on_display:  # not one that came just as this ran out
                self._put(None)

    def _give_up(self, message_id, shown):
        with self._lock:
            stream = self._stream
            # not when a word came just as this ran out
            if stream and stream["id"] == message_id and stream["shown"] == shown:
                self._finish(shown, broken=True, why="quiet")


def _head(sender, person):
    """What a message says of whose words it is: nothing where that is not known."""
    return {"sender": sender, "person": person is True} if sender else {}


def _later(seconds, what, *args):
    timer = threading.Timer(seconds, what, args)
    timer.daemon = True
    timer.start()
    return timer
