"""
From a sentence to what is to be done about it: show one of the dashboard's
saved screens, have a new one composed from some of its feeds, or say that
nothing here has it.

A sentence that is what people call a saved screen ("show me the weather") goes
to it by a rule, with no model. Any other is one small question to the model: it
is given the saved screens and what each feed is about, and no data. Its answer
is checked here, and one that names what is not there goes back once.

The saved screens are the states of the dashboard's layouts that take turns.
What each is for, its frames and what people call it are in the deployment's
descriptions of its home screens, beside the layouts:
home/<dashboard>.<display>[.<state>].json (frontend/src/deployment/README.md). A
state without one is known by its name and its panes.
"""

import json
import os
import re
from typing import Any, Callable, Dict, List, Optional

MOST_FEEDS = 4
MINUTES = (1, 720)
MAX_WHY = 80
FIXES = 1  # how often an answer that cannot be used goes back

#: What a person says before the thing itself
_OPENING = re.compile(
    r"^(?:show (?:me|us)|show|let (?:me|us) see|(?:can|could|may) (?:i|we) see|(?:i|we) (?:want|would like) to see|"
    r"put up|put on|display|go to|open|switch to|bring up)\s+")


def plain(sentence: str) -> str:
    """"Show me the weather, please." -> "weather"."""
    said = " ".join(sentence.lower().split())
    said = re.sub(r"[\s.!?,]+$", "", said)
    said = re.sub(r"^please,? |,? please$", "", said)
    said = _OPENING.sub("", said)
    said = re.sub(r" (?:screen|page|view)$", "", said)
    return re.sub(r"^the ", "", said)


# -------------------------------------------------------------- saved screens

def _read(path: str) -> Optional[Dict]:
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return None


def _frames(doc: Dict) -> List[str]:
    """The titles of a description's frames, those that are words and no pointer."""
    columns = (doc.get("set") or {}).get("columns") or []
    titles = [frame.get("title") for column in columns for frame in column.get("frames") or []]
    return [title for title in titles if isinstance(title, str) and title and "{" not in title]


def _reads(value: Any, feeds) -> set:
    """The feeds a description points at: "{weather.current.temperature}", or
    a feed's bare name where a widget is given one to read."""
    if isinstance(value, dict):
        return {feed for item in value.values() for feed in _reads(item, feeds)}
    if isinstance(value, list):
        return {feed for item in value for feed in _reads(item, feeds)}
    if not isinstance(value, str):
        return set()
    return {name for name in [value, *re.findall(r"\{([a-z][\w-]*)\.", value), value.split(".")[0]] if name in feeds}


def _panes(slots) -> List[str]:
    out = []
    for slot in slots or []:
        if isinstance(slot, str):
            out.append(slot)
        elif isinstance(slot, dict):
            out += ([slot["pane"]] if "pane" in slot else
                    _panes(slot["group"]) if "group" in slot else
                    _panes((slot.get("rotation") or {}).get("members")))
    return out


def saved_screens(layouts: List[Dict], home_dir: str, dashboard: str, feeds, catalog=()) -> List[Dict]:
    """The screens that can be shown by name, each {"name", "display", "for",
    "frames", "reads", "called"}. A state with a `when` shows by itself, under
    its condition, and is not among them. ``feeds``: the names of all feeds."""
    needs = {pane["name"]: pane.get("feeds", []) for pane in catalog}
    out, plainer_used = {}, set()
    for layout in layouts:
        for name, state in ((layout or {}).get("states") or {}).items():
            if name in out or not isinstance(state, dict) or state.get("when"):
                continue
            display = state.get("display") or 1
            base = os.path.join(home_dir, f"{dashboard}.{display}")
            doc = _read(f"{base}.{name}.json")
            if doc is None and display not in plainer_used:
                # The display's plainer description is of its first state without one
                doc = _read(f"{base}.json")
                plainer_used.add(display)
            panes = _panes(state.get("slots"))
            out[name] = {
                "name": name, "display": display,
                "for": str((doc or {}).get("ask") or ""),
                "frames": _frames(doc) if doc else panes,
                "reads": sorted(_reads(doc.get("set"), feeds) if doc else
                                {feed for pane in panes for feed in needs.get(pane, []) if feed in feeds}),
                "called": [said for said in (doc or {}).get("called") or [] if isinstance(said, str)],
            }
    return list(out.values())


def by_name(sentence: str, screens: List[Dict]) -> Optional[str]:
    """The saved screen that the whole sentence is the name of, if just one is:
    by what people call it, then its own name, then the title of one of its frames."""
    said = plain(sentence)
    for names in (lambda s: s["called"], lambda s: [s["name"].replace("-", " ")], lambda s: s["frames"]):
        found = [s["name"] for s in screens if said and said in {plain(name) for name in names(s)}]
        if found:
            return found[0] if len(found) == 1 else None
    return None


# --------------------------------------------------------- the small question

SYSTEM = """\
You decide what a wall dashboard shows when a person asks for something in one sentence.
The dashboard has saved screens, made by a person, and feeds of data. Answer with one JSON object and nothing else:
{"show": "<name of a saved screen>"} when one saved screen shows what is asked for. Prefer this: a saved screen is \
always right.
{"compose": ["<feed>", ...]} when no saved screen shows it: a choice from a list, a comparison, a question about the \
data. Name the feeds a new screen needs, four at most, the fewest that do it.
{"cannot": "<why, in a few words>"} when no feed here has it.
Add "minutes": <number> only where the sentence says how long the screen is to stay."""


def question(sentence: str, screens: List[Dict], cards: Dict[str, Any], now: str = "") -> str:
    """The user's turn: the saved screens and the feeds in words, and the
    sentence. No data. ``cards``: the card of each feed to compose from."""
    def screen(s):
        said = [f'- "{s["name"]}" (display {s["display"]}): {s["for"]}'.rstrip()]
        said += [f"People call it: {'; '.join(s['called'])}."] if s["called"] else []
        said += [f"Frames: {', '.join(s['frames'])}."] if s["frames"] else []
        said += [f"Reads: {', '.join(s['reads'])}."] if s["reads"] else []
        return " ".join(said)

    def feed(name, card):
        called = f" People say: {'; '.join(card.called)}." if card.called else ""
        return f"- {name}: {card.title}. {card.about}{called}"
    return "\n".join([
        "The saved screens:", *(map(screen, screens) if screens else ["none"]), "",
        "The feeds:", *([feed(name, card) for name, card in cards.items()] or ["none"]), "",
        *([f"It is now {now}."] if now else []),
        f"The person says: {json.dumps(sentence, ensure_ascii=False)}", "", "Answer with the JSON object alone."])


def answer_schema(screens: List[Dict], feeds: List[str]) -> Dict:
    def one(**said):
        return {"type": "object", "properties": {**said, "minutes": {"type": "integer"}},
                "required": list(said), "additionalProperties": False}
    return {"anyOf": [
        *([one(show={"type": "string", "enum": [s["name"] for s in screens]})] if screens else []),
        *([one(compose={"type": "array", "minItems": 1, "maxItems": MOST_FEEDS,
                        "items": {"type": "string", "enum": list(feeds)}})] if feeds else []),
        one(cannot={"type": "string", "maxLength": MAX_WHY})]}


def read_answer(text: Optional[str]) -> Any:
    """The JSON object in a model's words, or None."""
    text = text or ""
    start, end = text.find("{"), text.rfind("}")
    try:
        found = json.loads(text[start:end + 1]) if 0 <= start < end else None
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def checked(answer: Any, screens: List[Dict], feeds: List[str]) -> Dict:
    """The answer as it can be used. ValueError says what is wrong with it."""
    if not isinstance(answer, dict):
        raise ValueError("it holds no JSON object")
    said = [key for key in ("show", "compose", "cannot") if answer.get(key)]
    if len(said) != 1:
        raise ValueError('it must have just one of "show", "compose" and "cannot"')
    kind, value = said[0], answer[said[0]]
    if kind == "show":
        names = [s["name"] for s in screens]
        if value not in names:
            raise ValueError(f"there is no saved screen {json.dumps(value)}; there are: {', '.join(names) or 'none'}")
    elif kind == "compose":
        value = list(dict.fromkeys(value)) if isinstance(value, list) and all(isinstance(v, str) for v in value) else None
        if not value:
            raise ValueError('"compose" must be a list of names of feeds')
        unknown = [v for v in value if v not in feeds]
        if unknown:
            raise ValueError(f"there is no feed {', '.join(unknown)}; there are: {', '.join(feeds) or 'none'}")
        if len(value) > MOST_FEEDS:
            raise ValueError(f"{len(value)} feeds are too many: {MOST_FEEDS} at most")
    else:
        value = " ".join(str(value).split())
    minutes = answer.get("minutes")
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
        minutes = None
    return {"kind": kind, "value": value,
            "minutes": max(MINUTES[0], min(MINUTES[1], round(minutes))) if minutes else None}


def decide(sentence: str, screens: List[Dict], cards: Dict[str, Any], ask: Callable[..., Optional[str]],
           now: str = "") -> Dict:
    """{"kind": "show" | "compose" | "cannot", "value", "minutes", "by": "rule" |
    "model"}. ``ask(system, user, turns, schema)`` gives the model's words, or None
    where it did not answer. ValueError where it gave no answer that can be used."""
    name = by_name(sentence, screens)
    if name:
        return {"kind": "show", "value": name, "minutes": None, "by": "rule"}
    feeds, turns = list(cards), []
    user, schema = question(sentence, screens, cards, now), answer_schema(screens, feeds)
    for left in range(FIXES, -1, -1):
        text = ask(SYSTEM, user, list(turns), schema)
        if text is None:
            raise ValueError("the model did not answer")
        try:
            return {**checked(read_answer(text), screens, feeds), "by": "model"}
        except ValueError as e:
            if not left:
                raise ValueError(f"the model's answer cannot be used: {e}")
            turns += [{"role": "assistant", "content": text},
                      {"role": "user", "content": f"That answer cannot be used: {e}. Send the JSON object again."}]
