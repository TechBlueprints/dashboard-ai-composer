"""
A message that the dashboard's own model writes while people watch.

The caller says what the text is about and gives the facts; the words are the
model's (`[message] llms` in dashboard.conf, else `[llm] providers`). The
message board (screen_message.py) shows them as they come:

    at once              the displays say that a message is being written, and from whom
    the first word       takes the place of that
    the last             the message stands for its time, like any other

write() returns when it is over, one way or another, and says which: OUTCOMES.
It never waits longer than WHOLE_SECONDS, so that whoever asked over HTTP is
still listening.
"""

import re
import threading
import time
from contextlib import closing

from .llm.base import LLMEmptyAnswer, LLMStreamError
from .screen_message import DEFAULT_SECONDS, MessageGone

MAX_ABOUT = 500
MAX_FACTS = 2500
# A caller's own patience is often 60 seconds
FIRST_WORD_SECONDS = 40  # a model thinks first, and may have others to answer before
WHOLE_SECONDS = 55
LOOK_SECONDS = 0.25  # how often it is seen that somebody took the message away

#: How it went
OUTCOMES = {
    "whole": "it is on the displays",
    "no-answer": "the model did not answer",
    "empty": "the model answered with nothing",
    "broken": "the model stopped before the end; what came is showing, marked as incomplete",
    "too-long": "the model wrote too much; what fitted is showing, marked as incomplete",
    "taken-away": "somebody took it away before it was whole",
    "replaced": "another message took its place before it was whole",
}
_GONE = {"full": "too-long", "quiet": "broken", "taken-away": "taken-away", "replaced": "replaced"}

SYSTEM = """\
You write one message for a wall display. People read it from across a room, in large capitals, while \
you are writing it.
Write only the message itself: no title, no markdown, no emoji, no quotation marks round it, nothing about \
yourself or about these rules.
Say it the way a person would say it aloud, in the tone that is asked for: sentences that follow from each \
other, short ones, the most important first. It is no list: do not give each fact a sentence or a line of its \
own. A line break at most once or twice, where a new thought begins.
Use only the facts you are given. What they do not say, leave out: never make up a time, a number, a name \
or a place.
About 50 words, unless another length is asked for, and never more than 250."""


class WriterUnavailable(Exception):
    """No message was begun; the text says why."""


class _Words:
    """The finished words of a text that comes in pieces, without markdown's marks."""

    _WORD = re.compile(r"(\s*)(\S+)(?=\s)")

    def __init__(self):
        self._raw = ""

    def add(self, piece, last=False):
        self._raw += piece + (" " if last else "")
        out, at = "", 0
        for word in self._WORD.finditer(self._raw):
            plain = re.sub(r"^#+$|^[*_`]+|[*_`]+(?=[.,;:!?]*$)", "", word.group(2))
            # The space after it says that the word is finished
            out += word.group(1) + plain + (" " if plain else "")
            at = word.end()
        self._raw = self._raw[at:]
        return out


def _checked(value, name, most, needed=False):
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    if needed and not value.strip():
        raise ValueError(f"{name} is empty")
    if len(value) > most:
        raise ValueError(f"{name} is too long: {most} characters at most")
    return value.strip()


class MessageWriter:
    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": "The words of the message are a model's: it is given only the subject and the facts.",
    }

    def __init__(self, board, llm, log=lambda text: None):
        self._board = board
        self._llm = llm  # an LLMProviderChain
        self._log = log

    def write(self, about, facts="", seconds=DEFAULT_SECONDS, sender=None):
        """Have a message written on the displays, and wait until it is over.

        Returns {"outcome": one of OUTCOMES, "text": what the displays show of
        it, "seconds": how long that stays, "first_word_after" and
        "written_after": seconds from the call, None where it did not come to that}.
        ValueError for a request it cannot take, WriterUnavailable where there
        is no model to ask; the displays are left alone then."""
        about = _checked(about, "about", MAX_ABOUT, needed=True)
        facts = _checked(facts, "facts", MAX_FACTS)
        if not self._llm.has_model:
            raise WriterUnavailable("this dashboard has no model set up to write messages")
        if not self._llm.is_available():
            raise WriterUnavailable("the model's server did not answer a moment ago; try again in a minute")
        prompt = f"The message: {about}\n\nThe facts:\n{facts or 'None. It needs none.'}"

        message_id = self._board.start(seconds, sender=sender, announce=True)
        job = _Job(message_id)
        threading.Thread(target=self._work, args=(job, prompt), daemon=True).start()
        while not job.over.wait(LOOK_SECONDS):
            try:
                if job.age() > (WHOLE_SECONDS if job.first else FIRST_WORD_SECONDS):
                    shown = self._board.end(message_id, broken=True)
                    job.end("broken" if shown else "no-answer", shown, "no word in time")
                else:
                    self._board.check(message_id)
            except MessageGone as gone:
                # Its own thread may be about to say the same, and more
                if not job.over.wait(1):
                    job.end(_GONE.get(gone.why, "broken"))
        result = job.result
        self._log(f"message: {result['outcome']}, first word after {result['first_word_after']} s, "
                  f"over after {job.age():.1f} s{': ' + job.why if job.why else ''}")
        return result

    def _work(self, job, prompt):
        board, message_id, words = self._board, job.id, _Words()
        try:
            with closing(self._llm.stream(prompt, system=SYSTEM, timeout=WHOLE_SECONDS)) as pieces:
                for piece in pieces:
                    board.check(message_id)  # while it thinks too: hanging up stops it
                    self._show(job, words.add(piece))
            self._show(job, words.add("", last=True))
            shown = board.end(message_id)
            job.end("empty" if not shown else "whole" if shown["streamed"] == "done" else "too-long", shown)
        except MessageGone as gone:
            job.end(_GONE.get(gone.why, "broken"))
        except Exception as e:
            why = str(e) if isinstance(e, LLMStreamError) else f"{type(e).__name__}: {e}"
            try:
                shown = board.end(message_id, broken=True)
            except MessageGone as gone:
                job.end(_GONE.get(gone.why, "broken"), why=why)
                return
            job.end("broken" if shown else "empty" if isinstance(e, LLMEmptyAnswer) else "no-answer", shown, why)

    def _show(self, job, text):
        if text.strip():
            self._board.more(job.id, text)
            job.showed(text)


class _Job:
    """One message being written: what its thread and its caller tell each other."""

    def __init__(self, message_id):
        self.id = message_id
        self.over = threading.Event()
        self.first = None  # seconds to the first word
        self.result = None
        self.why = None
        self._text = ""
        self._began = time.monotonic()
        self._lock = threading.Lock()

    def age(self):
        return time.monotonic() - self._began

    def showed(self, text):
        self.first = self.first or self.age()
        self._text += text

    def end(self, outcome, shown=None, why=None):
        """The first to say how it went is believed."""
        with self._lock:
            if self.result:
                return
            left = (shown["until"] - shown["ended"]) // 1000 if shown else None
            self.why = why
            self.result = {
                "outcome": outcome,
                "text": shown["text"] if shown else " ".join(self._text.split()),
                "seconds": left,
                "first_word_after": self.first and round(self.first, 1),
                "written_after": round(self.age(), 1) if outcome == "whole" else None,
            }
            self.over.set()
