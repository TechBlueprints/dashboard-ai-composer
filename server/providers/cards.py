"""
The card of every feed, and the one table of lines.

A card is one small file beside the feed's provider, ``<feed>.card.json``. It
says what each field of the feed is and in which unit, which unit people read,
how old the feed may be, which line of the table a reading is held against,
what a model is given of it and what a model may not be given
(docs/FEED_CARDS.md).

``Cards`` holds them for a running server. What the page needs of a card goes
out with the feed (``sent``, in the envelope as ``card``), so a reading carries
its own unit and its own line, and the page has neither written down.
"""

import json
import math
import re
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

#: Mildest first. "normal" is a reading that is on none of them.
STEPS = ("concern", "warning", "serious", "crisis")

#: After this many minutes nothing in a reading is worth acting on, where the
#: card does not say another time.
GONE_AFTER_MINUTES = 24 * 60

_HERE = Path(__file__).resolve().parent
_LINES = _HERE / "lines.json"
_STEP = re.compile(r"^(<=|>=|<|>)\s*(-?\d+(?:\.\d+)?)$")
_TESTS = {"<": lambda v, at: v < at, "<=": lambda v, at: v <= at,
          ">": lambda v, at: v > at, ">=": lambda v, at: v >= at}
#: The page has the same three (frontend/src/lib/feedCard.ts)
_CHANGED = {("°C", "°F"): lambda v: v * 9 / 5 + 32,
            ("m/s", "mph"): lambda v: v * 2.237,
            ("km/h", "mph"): lambda v: v * 0.6214}


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


# ---------------------------------------------------------------------- lines

def _line(steps: Dict[str, str], **rest) -> Dict:
    """{"unit", "round", "steps": {"concern": ["<", 50], ...}}. ValueError for
    what is no line."""
    out = {}
    for step, text in steps.items():
        found = _STEP.match(str(text).strip())
        if step not in STEPS or not found:
            raise ValueError(f"{step} {text}")
        at = float(found[2])
        out[step] = [found[1], int(at) if at.is_integer() else at]
    if not out:
        raise ValueError("no step")
    if len({test[0] for test, _ in out.values()}) > 1:
        raise ValueError("a line gets worse in one direction only")
    given = [out[step][1] for step in STEPS if step in out]
    if given != sorted(given, reverse=next(iter(out.values()))[0][0] == "<"):
        raise ValueError("the steps are not in order")
    return {**{key: value for key, value in rest.items() if value},
            "steps": {step: out[step] for step in STEPS if step in out}}


def load_lines(config=None, log=None) -> Dict[str, Dict]:
    """The table, with a deployment's own lines (``[lines]``) in place of the
    ones of the same name. One that cannot be read is said in the log, and the
    table's own stays."""
    table = {name: _line({step: line[step] for step in STEPS if step in line},
                         unit=line.get("unit"), round=line.get("round"))
             for name, line in json.loads(_LINES.read_text(encoding="utf-8")).items()
             if not name.startswith("_")}
    try:
        own = config.get_section("lines") if config else {}
    except Exception:
        own = {}
    for name, text in (own if isinstance(own, dict) else {}).items():
        try:
            if name not in table:
                raise ValueError("there is no such line")
            steps = {}
            for part in str(text).split(","):
                found = re.match(r"^\s*([a-z]+)\s*([<>]=?.*)$", part)
                if not found:
                    raise ValueError(part.strip())
                steps[found[1]] = found[2]
            table[name] = _line(steps, unit=table[name].get("unit"), round=table[name].get("round"))
        except ValueError as e:
            if log:
                log(f"[lines] {name} = {text} is not understood ({e}); the table's own is used")
    return table


def level(line: Dict, value: float) -> str:
    """The worst step a value is on, given in the line's own unit."""
    if line.get("round"):
        value = math.floor(value + 0.5)
    return next((step for step in reversed(STEPS)
                 if step in line["steps"] and _TESTS[line["steps"][step][0]](value, line["steps"][step][1])),
                "normal")


# ---------------------------------------------------------------------- cards

def _tokens(path: str) -> List[str]:
    """"tanks[].level" -> ["tanks", "[]", "level"]"""
    return [token for part in path.split(".") if part
            for token in re.findall(r"\[\]|[^\[\]]+", part)]


class Card:
    """One feed's card. ValueError for a file that does not hold together."""

    def __init__(self, card: Dict, where: str = ""):
        self.feed = card.get("feed")
        said = f"card of {self.feed or where}"
        for key in ("feed", "title", "about"):
            if not isinstance(card.get(key), str) or not card[key].strip():
                raise ValueError(f"{said}: no {key}")
        self.title, self.about = card["title"], card["about"]
        self.called = list(card.get("called") or [])
        #: Whether a screen can be composed from it (providers/asked_view.py)
        self.for_screens = card.get("for_screens") is not False
        self.old_after = card.get("old_after_minutes")
        self.gone_after = card.get("gone_after_minutes", GONE_AFTER_MINUTES)
        if self.old_after is None and not card.get("never_old_because"):
            raise ValueError(f"{said}: old_after_minutes, or never_old_because")
        if self.old_after is not None and (not _number(self.old_after) or self.old_after <= 0):
            raise ValueError(f"{said}: old_after_minutes is no number of minutes")
        #: Lines for what a page works out of the feed, which is no field of it
        self.more_lines = list(card.get("more_lines") or [])
        self.fields: Dict[str, Dict] = {}
        self._tree: Dict = {}
        for path, field in (card.get("fields") or {}).items():
            field = {"is": field} if isinstance(field, str) else dict(field)
            if not str(field.get("is") or "").strip():
                raise ValueError(f"{said}: {path} does not say what it is")
            self.fields[path] = field
            node = self._tree
            for token in _tokens(path):
                node = node.setdefault(token, {})
            node["/"] = field
        if not self.fields:
            raise ValueError(f"{said}: no fields")

    def lines(self) -> set:
        """The names of the lines it speaks of."""
        named = set(self.more_lines)
        for field in self.fields.values():
            line = field.get("line")
            named |= {line} if isinstance(line, str) else {pick[1] for pick in (line or {}).get("pick", [])}
        return named - {None}

    # -- the data against it

    def _walk(self, value: Any, node: Optional[Dict], path: str, held: Tuple) -> Iterator[Tuple]:
        """(path, value, its field or None, the fields it lies in) of every end."""
        field = (node or {}).get("/")
        inside = isinstance(value, (dict, list)) and not (field and field.get("open"))
        if not inside or not value:
            # Empty, or nothing there: what would be in it is named
            named = field or ({"is": "empty"} if node and value in (None, {}, []) else None)
            yield path, value, named, held
            return
        held = (*held, field) if field else held
        for key, item in (value.items() if isinstance(value, dict) else ((None, v) for v in value)):
            token = "[]" if key is None else str(key)
            at = f"{path}[]" if key is None else f"{path}.{key}".lstrip(".")
            below = (node or {}).get(token)
            if below is None and key is not None:
                below = (node or {}).get("*")
            if below is None and (node or {}).get("**"):
                yield at, item, node["**"]["/"], held
                continue
            yield from self._walk(item, below, at, held)

    def unnamed(self, data: Any) -> List[str]:
        """The fields of the data that the card says nothing of."""
        return sorted({path or "(the whole)" for path, _, field, _ in self._walk(data, self._tree, "", ())
                       if field is None})

    def for_model(self, data: Any, change=None) -> Any:
        """What a model is given of the data: the named fields, without those the
        card keeps back ("model": false: no use to it; "private": true: it may
        not have them) and without what is not ours to describe.
        ``change(field, value)`` gives a value as it is to be there."""
        def kept(field):
            return not (field.get("private") or field.get("open") or field.get("model") is False)

        def given(value, node):
            field = (node or {}).get("/")
            if node is None or (field and not kept(field)):
                return None, False
            if isinstance(value, dict):
                pairs = {key: given(item, node.get(str(key)) or node.get("*")) for key, item in value.items()}
                kept_here = {key: item for key, (item, ok) in pairs.items() if ok}
                # All of it held back: not even that there is such a thing
                return kept_here, bool(kept_here) or not value
            if isinstance(value, list):
                kept_here = [item for item, ok in (given(item, node.get("[]")) for item in value) if ok]
                return kept_here, bool(kept_here) or not value
            return (change(field, value) if change and field else value), bool(field) or value is None
        return given(data, self._tree)[0] if data else data


def _said_of(data: Any, name: str) -> Any:
    return data.get(name) if isinstance(data, dict) else None


def _unit(field: Dict, data: Any) -> Optional[str]:
    """A field's unit; where it is another one for every source, this source's."""
    unit = field.get("unit")
    return unit.get(str(_said_of(data, "source"))) if isinstance(unit, dict) else unit


def pick_line(line: Any, item: Any) -> Optional[str]:
    """The name of a reading's line. {"by": "type", "pick": [["lpg|fuel", "propane"],
    ...]}: the first whose words the item's own `type` holds."""
    if not isinstance(line, dict):
        return line
    said = str(_said_of(item, line["by"]) or "")
    return next((name for words, name in line["pick"] if re.search(words, said, re.I)), None)


class Cards:
    """The cards of this server's feeds, and the table with this deployment's lines."""

    def __init__(self, config=None, log=None):
        self._log = log or (lambda text: None)
        self.lines = load_lines(config, self._log)
        self._cards: Dict[str, Card] = {}
        for path in sorted([*_HERE.rglob("*.card.json"), *(_HERE.parent / "spool").rglob("*.card.json")]):
            try:
                self.add(json.loads(path.read_text(encoding="utf-8")), path.name)
            except (OSError, ValueError) as e:
                self._log(f"[cards] {path.name} left out: {e}")

    def add(self, card: Any, where: str = "", feed: Optional[str] = None) -> Card:
        """A card more: what a file has, or the path of one. ``feed``: the feed it
        has to be of. ValueError for one that is not right, and nothing changes."""
        if isinstance(card, (str, Path)):
            where, card = str(card), json.loads(Path(card).read_text(encoding="utf-8"))
        made = Card(card, where)
        if feed and made.feed != feed:
            raise ValueError(f"feed {feed!r}: the card is of {made.feed!r}")
        unknown = made.lines() - set(self.lines)
        if unknown:
            raise ValueError(f"card of {made.feed}: no line {', '.join(sorted(unknown))}")
        self._cards[made.feed] = made
        return made

    def of(self, feed: str) -> Optional[Card]:
        """A feed's card. The layouts of all shapes of screen share one."""
        return self._cards.get(feed) or self._cards.get(feed.split(".")[0])

    def names(self) -> List[str]:
        return sorted(self._cards)

    def line_of(self, feed: str, path: str, item: Any = None) -> Optional[str]:
        """The name of the line a reading of a feed is held against."""
        card = self.of(feed)
        return pick_line((card.fields.get(path) or {}).get("line"), item) if card else None

    def level(self, feed: str, path: str, value: Any, item: Any = None, data: Any = None) -> Optional[str]:
        """The level of one reading of a feed, by its card's unit and line. None
        for what is no number, or has no line."""
        name = self.line_of(feed, path, item)
        if name is None or not _number(value):
            return None
        line, unit = self.lines[name], _unit(self.of(feed).fields[path], data)
        if line.get("unit") and unit != line["unit"]:
            change = _CHANGED.get((unit, line["unit"]))
            if change is None:
                return None
            value = change(value)
        return level(line, value)

    def sent(self, feed: str, data: Any) -> Optional[Dict]:
        """What goes out with the feed's data: how old it may be, and the unit and
        line of each field that has one, with those lines. None where that is nothing."""
        card = self.of(feed)
        if card is None:
            return None
        fields = {}
        for path, field in card.fields.items():
            out = {"unit": _unit(field, data), "shown": field.get("shown"), "line": field.get("line")}
            out = {key: value for key, value in out.items() if value}
            if out:
                fields[path] = out
        if not fields and not card.lines() and card.old_after is None:
            return None
        return {"title": card.title,
                **({"old_after_minutes": card.old_after, "gone_after_minutes": card.gone_after}
                   if card.old_after is not None else {}),
                "fields": fields,
                "lines": {name: self.lines[name] for name in sorted(card.lines())}}
