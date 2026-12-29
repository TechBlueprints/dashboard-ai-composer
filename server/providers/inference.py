"""Whether a part needs a model.

Every provider, every feed and every pane says so, at one of three levels,
with one sentence of why. The levels and the two questions that tell them
apart are the LCARS kit's (lcars-ai-composer, guide/widgets/README.md):

1. Can a program fill every part it needs, from the data and from facts
   written down once, so that it means something? If not: required.
2. Whatever the data brings, does it still show what a careful person would
   have picked and said? If so: procedural. If not: recommended.

A provider class carries it as ``INFERENCE = label(level, why)``, a feed as
``FeedSpec.inference``, a pane as ``"inference"`` in the pane catalogue.
``gather()`` puts all three in one table (docs/inference.json), and a test
fails when a part has none.
"""

from typing import Any, Dict, Optional

PROCEDURAL = "procedural"
RECOMMENDED = "recommended"
REQUIRED = "required"

LEVELS: Dict[str, str] = {
    PROCEDURAL: "A program with the data in hand can fill it, and it comes out "
                "right every time. No model is needed.",
    RECOMMENDED: "A program can fill it and it works, but it is clearly better "
                 "when a model chooses, words or looks over what it shows.",
    REQUIRED: "It says nothing sensible without a judgement that no program "
              "has: a model's, or a person's in its place.",
}

#: Higher means it leans harder on a model
RANK = {PROCEDURAL: 0, RECOMMENDED: 1, REQUIRED: 2}


def label(level: str, why: str) -> Dict[str, str]:
    """A checked label. Raises ValueError on a level that is not one of the
    three, or with no reason given."""
    problem = fault(level, why)
    if problem:
        raise ValueError(problem)
    return {"level": level, "why": why.strip()}


def fault(level: Any, why: Any) -> Optional[str]:
    """What is wrong with a label, or None."""
    if level not in LEVELS:
        return (f"inference level {level!r} is not one of "
                f"{', '.join(LEVELS)}")
    if not isinstance(why, str) or len(why.strip()) < 12:
        return "inference needs one sentence saying why"
    return None


def of(part: Any) -> Optional[Dict[str, str]]:
    """The label a provider class (or instance), or a catalogue entry, carries.
    None when it has none or a faulty one."""
    found = (part.get("inference") if isinstance(part, dict)
             else getattr(part, "INFERENCE", None))
    if not isinstance(found, dict):
        return None
    if fault(found.get("level"), found.get("why")):
        return None
    return {"level": found["level"], "why": found["why"].strip()}
