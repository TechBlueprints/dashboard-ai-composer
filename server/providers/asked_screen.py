"""
A screen that somebody asked for in a sentence, in place of the home screens for
a while ("asked-screen" feed). Off unless `[asked-screen] enabled` is set.

    ask("Show me the forecast for the garden", minutes=20, by="Assistant")

    1. asked_route.py says what is to be done: a saved screen of the dashboard
       is shown; or a new one is composed from some of its feeds; or nothing
       here has it, and the displays say why.
    2. A new one is composed by the dashboard's own page, in the browser of a
       display it is for: the LCARS kit's steps run there, and there the drawing
       can be checked at its true size. The page has no way to a model of its own.
       It asks through model(), for this one job, so many times and no more.
    3. It stands until its time is up, somebody ends it, or another sentence
       takes its place. The displays then show their home screens again.

The feed's data is null, or:

    {"id", "state", "step", "sentence", "by", "asked", "until", "displays"}

    state      "working"   the displays say that a screen is being made
               "standing"  it is there; "since" says when it came, "minutes" for how long
               "failed"    it is not; "says" has why, for the displays, for a moment
    step       "route", "compose", "look" (it stands, and the model looks at it
               once more), or "done"
    displays   {"1" | "2" | "all": {"kind": "composed"} | {"kind": "saved", "screen": name}}
    until      in ms since 1970. A page draws nothing of it after that, so the
               displays go back also when this server is gone
    brief      of a composed one: the description the page draws
    feeds      and the view it points into (asked_view.py), kept up to date
    notes      that view's fields in words, for the model

Kept in memory only: a restart of the server ends it. What was asked and
answered is written down, one file for each sentence (records()).
"""

import json
import os
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from . import asked_route, asked_view
from .screen_message import _later, _tidy_lines, clean_sender

FEED = "asked-screen"
MAX_SENTENCE = 300
MINUTES = asked_route.MINUTES
DEFAULT_MINUTES = 60
MOST_WAIT = 50  # seconds a caller can be kept waiting: its own patience is often 60

#: How long each part may take, in seconds
LIMITS = {
    "route": 40,     # the small question, and once more
    "claim": 15,     # a page is to take the job up: it asks for its feeds every 3
    "compose": 150,  # the first screen, faults sent back and all
    "look": 120,     # the second look, while the first one stands
    "failed": 10,    # how long the displays say that none came
    "cannot": 20,    # and why there is none
}
#: How often a page may ask the model for one screen: to choose the widgets, for
#: the screen and twice more with its faults, to look at it and once more
CALLS = {"pick": 1, "screen": 3, "look": 2}
TEMPERATURE = 0.2
FRESH_SECONDS = 2  # how often it is seen that a feed on the screen has something new
KEEP_RECORDS = 200
NONE_CAME = "No screen came"


class AskUnavailable(Exception):
    """Nothing was begun; the text says why."""


class AskGone(Exception):
    """This is not, or no longer, the screen being made; or it is another page's to make."""


def _ms(seconds: float = 0) -> int:
    return int((time.time() + seconds) * 1000)


def _checked_minutes(minutes):
    if minutes is not None and (isinstance(minutes, bool) or not isinstance(minutes, int)
                                or not MINUTES[0] <= minutes <= MINUTES[1]):
        raise ValueError(f"minutes must be a whole number from {MINUTES[0]} to {MINUTES[1]}")
    return minutes


def _checked_sentence(sentence):
    if not isinstance(sentence, str):
        raise ValueError("sentence must be a string")
    said = " ".join(_tidy_lines(sentence))
    if not said:
        raise ValueError("sentence is empty")
    if len(said) > MAX_SENTENCE:
        raise ValueError(f"sentence is too long: {MAX_SENTENCE} characters at most")
    return said


class _Job:
    """One sentence, from its asking to its end."""

    def __init__(self, job_id, sentence, by, minutes, display):
        self.id, self.sentence, self.by = job_id, sentence, by
        self.minutes, self.display = minutes, display
        self.asked, self.began = _ms(), time.monotonic()
        self.state, self.step, self.says = "working", "route", None
        self.displays: Dict[str, Dict] = {str(display) if display else "all": {"kind": "working"}}
        self.since = self.until = None
        self.reads: List[str] = []   # the feeds of a composed one
        self.brief = self.view = self.notes = None
        self.page = None             # which page makes it
        self.calls: List[Dict] = []  # its requests to the model
        self.drawn: Dict[str, Any] = {}  # the title and the frames, as the page drew them
        self.settled = threading.Event()  # it stands, or there is none
        self.record: Dict[str, Any] = {}
        self.took: Dict[str, float] = {}

    def age(self) -> float:
        return round(time.monotonic() - self.began, 1)

    def data(self) -> Dict:
        out = {"id": self.id, "state": self.state, "step": self.step, "sentence": self.sentence, "by": self.by,
               "asked": self.asked, "until": self.until, "displays": self.displays}
        for key, value in (("since", self.since), ("minutes", self.minutes if self.since else None),
                           ("brief", self.brief), ("feeds", self.view), ("notes", self.notes), ("says", self.says)):
            if value is not None:
                out[key] = value
        return out


class AskedScreens:
    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": "What a sentence asks for, and what a new screen shows, is a model's choice. Only a saved "
               "screen's own name is found without one.",
    }

    def __init__(self, store, llm, screens: Callable[[], List[Dict]], minutes=DEFAULT_MINUTES,
                 records_dir=None, log=lambda text: None, limits=None):
        """``screens()``: the saved screens as they are now (asked_route.saved_screens)."""
        self._store, self._llm, self._screens = store, llm, screens
        self._minutes, self._records_dir, self._log = minutes, records_dir, log
        self._limits = {**LIMITS, **(limits or {})}
        self._lock = threading.RLock()
        self._job: Optional[_Job] = None
        self._timer = None
        self._count = 0
        self._store.write(FEED, None, persist=False)

    # --------------------------------------------------------------- the asker's

    def ask(self, sentence, minutes=None, by=None, display=None, wait=0) -> Dict:
        """Have a screen for a sentence. Returns how it is after `wait` seconds at
        most, or as soon as it stands or it is known that there is none. ValueError
        for a request it cannot take, AskUnavailable where there is no model to
        ask; the displays are left alone then."""
        sentence, minutes, by = _checked_sentence(sentence), _checked_minutes(minutes), clean_sender(by)
        if display is not None and (isinstance(display, bool) or not isinstance(display, int) or display < 1):
            raise ValueError("display must be the number of a display")
        screens = self._screens()
        name = asked_route.by_name(sentence, screens)
        if not name:
            if not self._llm.has_model:
                raise AskUnavailable("this dashboard has no model set up to make screens")
            if not self._llm.is_available():
                raise AskUnavailable("the model's server did not answer a moment ago; try again in a minute")
        with self._lock:
            self._close("replaced")
            self._count += 1
            job = self._job = _Job(f"{_ms()}-{self._count}", sentence, by, minutes, display)
            job.record = {"id": job.id, "sentence": sentence, "by": by, "display": display,
                          "asked": datetime.now().astimezone().isoformat(timespec="seconds"),
                          "minutes_asked_for": minutes}
            if name:
                self._routed(job, {"kind": "show", "value": name, "minutes": None, "by": "rule"}, screens)
            else:
                self._stage(job, "route", self._limits["route"])
        if not name:
            threading.Thread(target=self._route, args=(job, screens), daemon=True).start()
        job.settled.wait(max(0, min(wait, MOST_WAIT)))
        with self._lock:
            return self._how(job)

    def end(self, job_id=None, why="ended") -> bool:
        """End the screen, or the making of it; of one named by its id, only that
        one. Whether there was one."""
        with self._lock:
            if not self._job or (job_id is not None and self._job.id != job_id):
                return False
            self._over(why)
            return True

    # ---------------------------------------------------------------- the page's

    def claim(self, job_id, page) -> bool:
        """The first page to ask makes the screen."""
        with self._lock:
            job = self._job
            if not job or job.id != job_id or job.step != "compose" or not isinstance(page, str) or not page:
                raise AskGone("there is no such screen to make")
            if job.page is None:
                job.page = page
                job.took["claimed"] = job.age()
                self._stage(job, "compose", self._limits["compose"])
            return job.page == page

    def model(self, job_id, page, kind, system, user, turns, schema) -> int:
        """Ask the model for the screen being made. Returns the number of the
        request; answer() has what came of it."""
        with self._lock:
            job = self._mine(job_id, page)
            step = "look" if kind == "look" else "compose"
            if kind not in CALLS or job.step != step:
                raise AskGone("that is not what is being done now")
            if sum(call["kind"] == kind for call in job.calls) >= CALLS[kind]:
                raise ValueError(f"the model has been asked {CALLS[kind]} times for this: no more")
            if not (isinstance(system, str) and isinstance(user, str) and isinstance(schema, dict)
                    and isinstance(turns, list) and all(
                        isinstance(turn, dict) and turn.get("role") in ("user", "assistant")
                        and isinstance(turn.get("content"), str) for turn in turns)):
                raise ValueError("system and user must be strings, turns a list, schema an object")
            turns = [{"role": turn["role"], "content": turn["content"]} for turn in turns]
            call = {"kind": kind, "system": system, "user": user, "turns": turns, "answer": None, "seconds": None}
            job.calls.append(call)
            number = len(job.calls) - 1
            over = call["_over"] = threading.Event()
        def work():
            text = self._asked(system, user, turns, schema, call)
            with self._lock:
                call["answer"] = text
            over.set()
        threading.Thread(target=work, daemon=True).start()
        return number

    def answer(self, job_id, page, number, wait=0) -> Dict:
        """{"done": False}, or {"done": True, "text": the model's words, None where
        it gave none}, after `wait` seconds at most."""
        with self._lock:
            job = self._mine(job_id, page)
            if isinstance(number, bool) or not isinstance(number, int) or not 0 <= number < len(job.calls):
                raise ValueError("there is no such request")
            call = job.calls[number]
        call["_over"].wait(wait)
        with self._lock:
            self._mine(job_id, page)
            return {"done": True, "text": call["answer"]} if call["_over"].is_set() else {"done": False}

    def drawn(self, job_id, page, brief, report) -> None:
        """The screen is made: this is the brief, and the page's report of how it
        came to it (kept in the record). The displays draw it from now on."""
        if not isinstance(brief, dict) or not isinstance(brief.get("frames"), list) or not brief["frames"]:
            raise ValueError("a brief has frames")
        with self._lock:
            job = self._mine(job_id, page)
            if job.step != "compose":
                raise AskGone("this screen stands already")
            job.brief = brief
            job.displays = {place: {"kind": "composed"} for place in job.displays}
            job.record["first"] = {"brief": brief, "report": report}
            self._keep_said(job, report)
            job.step = "look"
            self._stand(job)

    def looked(self, job_id, page, brief, report) -> None:
        """The model has looked at the screen as drawn. `brief`: the second one,
        where it is the better one; None where the first stays."""
        with self._lock:
            job = self._mine(job_id, page)
            if job.step != "look":
                raise AskGone("nobody is looking at it now")
            job.record["look"] = {"brief": brief, "report": report}
            job.took["looked"] = job.age()
            if isinstance(brief, dict) and isinstance(brief.get("frames"), list) and brief["frames"]:
                job.brief = brief
                self._keep_said(job, report)
            job.step = "done"
            self._put(job)
            self._write_record(job)

    def failed(self, job_id, page, why) -> None:
        """The page could not make the screen. One that stands stays."""
        with self._lock:
            job = self._mine(job_id, page)
            if job.step == "look":
                job.record["look"] = {"failed": str(why)[:500]}
                job.step = "done"
                self._put(job)
                self._write_record(job)
            else:
                self._none(job, NONE_CAME, str(why)[:500])

    # ------------------------------------------------------------------ the work

    def _route(self, job, screens):
        """The small question, on a thread of its own."""
        calls = job.record["question"] = []

        def ask(system, user, turns, schema):
            call = {"system": system, "user": user, "turns": turns, "answer": None, "seconds": None}
            calls.append(call)
            call["answer"] = self._asked(system, user, turns, schema, call)
            return call["answer"]
        try:
            cards = {feed: self._store.cards.of(feed) for feed in asked_view.offered(self._store)}
            now = datetime.now()
            said = asked_route.decide(job.sentence, screens, cards, ask,
                                      f"{now:%A, %B} {now.day}, {now.hour % 12 or 12}:{now:%M %p}")
        except Exception as e:
            with self._lock:
                if self._job is job and job.step == "route":
                    self._none(job, NONE_CAME, str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}")
            return
        with self._lock:
            if self._job is job and job.step == "route":
                self._routed(job, said, screens)

    def _asked(self, system, user, turns, schema, call) -> Optional[str]:
        began = time.monotonic()
        try:
            return self._llm.complete(user, system=system, turns=turns, schema=schema, temperature=TEMPERATURE,
                                      web_search=False, timeout=self._limits["compose"])
        except Exception as e:
            self._log(f"asked screen: the model failed: {type(e).__name__}: {e}")
            return None
        finally:
            call["seconds"] = round(time.monotonic() - began, 1)

    # -------------------------------------------------- with the lock in hand

    def _mine(self, job_id, page) -> _Job:
        job = self._job
        if not job or job.id != job_id or job.page is None or job.page != page:
            raise AskGone("this screen is no longer being made here")
        return job

    def _routed(self, job, said, screens):
        """What the sentence asks for is known."""
        job.record["route"] = said
        job.took["routed"] = job.age()
        job.minutes = job.minutes or said["minutes"] or self._minutes
        self._log(f"asked screen: {job.sentence!r} -> {said['kind']} {said['value']} (by {said['by']}, {job.age()} s)")
        if said["kind"] == "cannot":
            self._none(job, said["value"], "nothing here has it", "cannot")
        elif said["kind"] == "show":
            screen = next(s for s in screens if s["name"] == said["value"])
            job.displays = {str(screen["display"]): {"kind": "saved", "screen": screen["name"]}}
            job.drawn = {"title": screen["name"], "frames": screen["frames"],
                         "only": sum(s["display"] == screen["display"] for s in screens) == 1}
            job.step = "done"
            self._stand(job)
        else:
            job.reads, job.step = said["value"], "compose"
            job.view = asked_view.view(self._store, job.reads)
            job.notes = asked_view.notes(self._store, job.reads)
            job.record["feeds"], job.record["notes"] = job.view, job.notes
            self._stage(job, "claim", self._limits["claim"])
            threading.Thread(target=self._keep_fresh, args=(job,), daemon=True).start()

    def _stage(self, job, stage, seconds):
        """The next part of the work has this long. The pages give it a little
        longer: they go by it only when this server is gone."""
        job.until = _ms(seconds + 10)
        self._put(job)
        self._set_timer(seconds, self._too_long, job, stage)

    def _stand(self, job):
        job.state, job.since, job.until = "standing", _ms(), _ms(job.minutes * 60)
        job.took["stands"] = job.age()
        self._put(job)
        self._set_timer(job.minutes * 60, self._time_is_up, job)
        if job.step == "look":
            _later(self._limits["look"], self._stop_looking, job)
        self._write_record(job)
        job.settled.set()

    def _none(self, job, says, why, stage="failed"):
        job.state, job.step, job.says = "failed", "done", says
        job.displays = {place: {"kind": "failed"} for place in job.displays}
        job.brief = job.view = job.notes = None
        job.record["failed"] = why
        seconds = self._limits[stage]
        job.until = _ms(seconds)
        self._put(job)
        self._set_timer(seconds, self._time_is_up, job)
        self._log(f"asked screen: none for {job.sentence!r}: {why}")
        self._write_record(job)
        job.settled.set()

    def _set_timer(self, seconds, what, *args):
        """The one thing that is waited for, in place of what was."""
        if self._timer:
            self._timer.cancel()
        self._timer = _later(seconds, what, *args) if what else None

    def _put(self, job):
        self._store.write(FEED, job.data() if job else None, persist=False, quiet=job is not None)

    def _close(self, why):
        """The screen there is, if any, is over."""
        job, self._job = self._job, None
        if not job:
            return
        self._set_timer(0, None)
        if "failed" not in job.record:
            job.record["ended"] = {"why": why, "after_seconds": job.age()}
            self._log(f"asked screen: {job.sentence!r} is over: {why}")
        self._write_record(job)
        job.settled.set()

    def _over(self, why):
        self._close(why)
        self._put(None)

    def _keep_said(self, job, report):
        said = report if isinstance(report, dict) else {}
        frames = said.get("frames")
        job.drawn = {"title": str(said.get("title") or "")[:80],
                     "frames": [str(f)[:80] for f in frames][:12] if isinstance(frames, list) else []}

    def _how(self, job) -> Dict:
        """How it is with a job, for whoever asked."""
        state = job.state if self._job is job else "failed" if "failed" in job.record else "over"
        out = {"id": job.id, "state": state, "seconds": job.age()}
        if state == "standing":
            place, what = next(iter(job.displays.items()))
            out.update(kind=what["kind"], display=place, minutes=job.minutes, until=job.until, **job.drawn)
        elif state == "failed":
            out.update(says=job.says, why=job.record["failed"])
        elif state == "over":
            out.update(why=job.record.get("ended", {}).get("why", "ended"))
        return out

    # --------------------------------------------------------------- the timers'

    def _too_long(self, job, stage):
        with self._lock:
            if self._job is job and job.state == "working" and (
                    stage == job.step or (stage == "claim" and job.step == "compose" and job.page is None)):
                self._none(job, NONE_CAME, {"route": "the model did not answer in time",
                                            "claim": "no display took it up: is the page open?"}
                           .get(stage, "it was not made in time"))

    def _stop_looking(self, job):
        with self._lock:
            if self._job is job and job.step == "look":
                job.record["look"] = {"failed": "not in time"}
                job.step = "done"
                self._put(job)
                self._write_record(job)

    def _time_is_up(self, job):
        with self._lock:
            if self._job is job:
                self._over("its time was up")

    def _keep_fresh(self, job):
        """The view of a composed screen follows its feeds: what is new in one within
        FRESH_SECONDS, and how old each is, and the time, every minute."""
        seen, minute = None, None
        while True:
            now = {feed: (self._store.read(feed) or {}).get("version") for feed in job.reads}
            at = int(time.time() // 60)
            fresh = asked_view.view(self._store, job.reads) if (now, at) != (seen, minute) else None
            with self._lock:
                if self._job is not job or job.view is None:
                    return
                if fresh and fresh != job.view:
                    job.view = fresh
                    self._store.write(FEED, job.data(), persist=False, quiet=True)
            seen, minute = now, at
            time.sleep(FRESH_SECONDS)

    # ---------------------------------------------------------------- the record

    def _write_record(self, job):
        if not self._records_dir:
            return
        record = {**job.record, "minutes": job.minutes, "displays": job.displays,
                  "model": [{key: value for key, value in call.items() if not key.startswith("_")}
                            for call in job.calls],
                  "seconds": {**job.took, "until_now": job.age()}}
        name = f"{datetime.fromtimestamp(job.asked / 1000):%Y-%m-%dT%H-%M-%S}-{job.id.rsplit('-', 1)[1]}.json"
        path = os.path.join(self._records_dir, name)
        try:
            os.makedirs(self._records_dir, exist_ok=True)
            with open(f"{path}.tmp", "w", encoding="utf-8") as f:
                json.dump(record, f, indent=1, ensure_ascii=False)
            os.replace(f"{path}.tmp", path)
            for old in sorted(n for n in os.listdir(self._records_dir) if n.endswith(".json"))[:-KEEP_RECORDS]:
                os.remove(os.path.join(self._records_dir, old))
        except (OSError, TypeError, ValueError) as e:
            self._log(f"asked screen: its record could not be written: {e}")
