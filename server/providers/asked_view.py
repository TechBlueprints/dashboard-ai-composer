"""
What a model is given of the feeds for a screen that was asked for, and what
that screen points at: one view for both, so a screen cannot show what a model
may not have.

    view(store, ["weather"])    {"weather": {...}, "feed_health": {...}, "now": {...}}
    notes(cards, ["weather"], view)   the fields in it, in words

The view has of each feed what its card gives a model (Card.for_model), with
the readings in the units people read, as the screens show them. "feed_health"
says how old each feed is, a line beginning with STALE for one that is older than
its card allows: the LCARS kit reads that line and says so on the screen.
"""

import time
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .cards import _CHANGED, STEPS, Card, _number, _unit

#: Beside the changes the page knows. They are for this view only: the page
#: shows no figure where it cannot change one, and that stays as it is.
_CHANGES = {**_CHANGED,
            ("km", "mi"): lambda v: v * 0.6214,
            ("m", "mi"): lambda v: v * 0.0006214,
            ("mm", "in"): lambda v: v / 25.4}
_PLACES = {"in": 2}


def _seen_unit(field: Dict, data: Any) -> Tuple[Optional[str], Any]:
    """The unit a field has in the view, and what changes it to that."""
    unit, shown = _unit(field, data), field.get("shown")
    change = _CHANGES.get((unit, shown)) if shown and shown != unit else None
    return (shown, change) if change else (unit, None)


def seen(card: Card, data: Any) -> Any:
    """A feed's data as a model and a composed screen have it."""
    def value_seen(field, value):
        unit, change = _seen_unit(field, data)
        return round(change(value), _PLACES.get(unit, 1)) if change and _number(value) else value
    return card.for_model(data, value_seen)


def _ago(seconds: float) -> str:
    for size, name in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = int(seconds // size)
            return f"{count} {name}{'' if count == 1 else 's'} ago"
    return "just now"


def health(card: Optional[Card], envelope: Dict, now: Optional[float] = None) -> str:
    """One line on how old a feed's readings are, by the rule the page goes by
    (frontend/src/lib/feedAge.ts)."""
    source = envelope.get("source") or {}
    if source.get("stand_in"):
        return "STALE: a stand-in from the settings, no reading"
    if card is None or card.old_after is None:
        return "does not age"
    read = source.get("read")
    try:
        at = datetime.fromisoformat(read if isinstance(read, str) else envelope["updated"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return "it is not known when it was read"
    age = max(0.0, (time.time() if now is None else now) - at)
    return f"STALE: last read {_ago(age)}" if age > card.old_after * 60 else f"read {_ago(age)}"


def offered(store) -> List[str]:
    """The feeds a screen can be composed from: those that have something now
    that a model may have, and whose card does not say they are for no screen."""
    out = []
    for feed in store.feeds():
        card = store.cards.of(feed)
        if card and card.for_screens and card.for_model(store.data(feed)):
            out.append(feed)
    return out


def view(store, feeds: Iterable[str], now: Optional[float] = None) -> Dict[str, Any]:
    """The named feeds as a model has them, how old each is, and the time."""
    now = time.time() if now is None else now
    out, ages = {}, {}
    for feed in feeds:
        card, envelope = store.cards.of(feed), store.read(feed)
        if card and envelope:
            out[feed] = seen(card, envelope["data"])
            ages[feed] = health(card, envelope, now)
    at = datetime.fromtimestamp(now)
    return {**out, "feed_health": ages,
            "now": {"day": at.strftime("%A"), "date": f"{at:%B} {at.day}, {at.year}",
                    "time": f"{at.hour % 12 or 12}:{at:%M %p}"}}


def _line_words(line: Dict) -> str:
    said = [f"{step} {line['steps'][step][0]} {line['steps'][step][1]}" for step in STEPS if step in line["steps"]]
    return ", ".join(said) + (f" {line['unit']}" if line.get("unit") else "")


def notes(store, feeds: Iterable[str]) -> str:
    """What each field in the view is, in words, with its unit there and its
    line in the one table (lines.json, or the deployment's own)."""
    said = []
    for feed in feeds:
        card, data = store.cards.of(feed), store.data(feed)
        if not card:
            continue
        there = set()
        card.for_model(data, lambda field, value: there.add(id(field)) or value)
        rows = []
        for path, field in card.fields.items():
            if id(field) not in there:
                continue
            unit, line = _seen_unit(field, data)[0], field.get("line")
            row = f"- {path}: {field['is']}{f' ({unit})' if unit else ''}"
            if isinstance(line, dict):
                picks = "; ".join(f"{line['by']} {words or 'any other'}: {_line_words(store.cards.lines[name])}"
                                  for words, name in line["pick"] if name)
                row += f". In trouble by its {picks}"
            elif line:
                row += f". In trouble: {_line_words(store.cards.lines[line])}"
            rows.append(row)
        said.append(f"{feed}: {card.about}\n" + "\n".join(rows))
    return "\n\n".join(said)
