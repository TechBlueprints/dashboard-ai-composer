"""A word in the log about a source that fails, from whoever goes on without it."""

import threading
import time

#: Seconds before the same is said again
EVERY = 3600

_said = {}
_lock = threading.Lock()


def say(part: str, error: BaseException, then: str = "trying the next") -> None:
    """One line for each part and kind of error, at most once an hour.

    Whoever goes on without a word hides a source that never answers, for months if need be. An
    error's own words are left out where they may hold an address, in which a key can stand, or
    a header that could not be sent, which is quoted whole.
    """
    kind = (part, type(error).__name__, getattr(error, "code", None))
    now = time.monotonic()
    with _lock:
        if kind in _said and now - _said[kind] < EVERY:
            return
        _said[kind] = now
    words = str(error)
    if any(mark in words for mark in ("?", "://", "=", "header value")):
        words = "(its words may hold an address or a key)"
    print(f"[{part}] {type(error).__name__}: {words}; {then}", flush=True)
