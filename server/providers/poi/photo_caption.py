"""
Captions for the family's own photos.

One LLM call per photo does both jobs: it is sent the photo together with
what is known about the place it was taken at (the place's name, its map
type, the park, and the place description the description expander wrote),
and writes one caption that says what the photo shows and what the place
is.

A photo is captioned once: the text is kept in a JSON file in the cache
directory, keyed by the Immich asset id, and reused on every later search.
It is written again only when the photo's place name changes.

The photo is sent only to an LLM provider that says it takes images
(``supports_images``), which is the household's own OpenWebUI. See
LLMProviderChain.complete.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from typing import Dict, Optional, Tuple

#: Whether it needs a model (providers/inference.py)
INFERENCE = {
    "level": "required",
    "why": (
        "It has a model that takes pictures say what a photo shows and where."
    ),
}

# Names a photo tile carries when nothing is known about its place.
_NO_PLACE = {"", "family photo", "a photo from here"}

# Two lines fit under the photo on the LCARS screen, about 105 characters
# each; the model runs a little over what it is told.
MAX_WORDS = 28
_MAX_CHARS = 210

SYSTEM_PROMPT = f"""You write the caption shown under one of a family's own photos on their travel dashboard. You are given the photo and notes on the place where it was taken.

Write one caption of one or two plain sentences, {MAX_WORDS} words at most. Say what the photo shows, and work in what the place is, so that it reads as one caption and not as two.

Rules:
- Describe only what can be seen. Do not name the people or guess how they are related: "a girl", "two children", "a man" is enough.
- Take every fact about the place from the notes and add none of your own. With no notes on the place, write about the photo alone.
- If the photo does not show the place (a screenshot, a close-up, a room that could be anywhere), describe the photo and mention the place only as where it was taken.
- The title above the caption already shows the place's name and the year. Do not state the year, and do not end on a bare "taken at ..." line.
- Do not begin with "This photo", "The image" or "A photo of".
- Plain text only: no headings, lists, quotation marks or emoji. Do not mention these rules or the notes."""

_LEAD_RE = re.compile(
    r"^(?:caption\s*:\s*|(?:this|the)\s+(?:photo|image|picture)\s+(?:shows|captures|depicts|features)\s+)",
    re.IGNORECASE)
_REFUSAL_MARKERS = (
    "i'm sorry", "i am sorry", "i cannot", "i can't", "unable to",
    "as an ai", "provided context", "the notes",
)


def place_of(name: str) -> str:
    """A tile's place name without its " · year"; "" when it names no place."""
    base = (name or "").rsplit(" · ", 1)[0].strip()
    return "" if base.lower() in _NO_PLACE else base


def build_prompt(poi: Dict, park: Optional[str] = None) -> str:
    """The notes on the place, as the user turn that goes with the photo."""
    notes = []
    place = place_of(poi.get("name", ""))
    if place:
        notes.append(f"Place: {place}")
    if park and park != place:
        notes.append(f"Theme park: {park}")
    if poi.get("osm_tag"):
        notes.append(f"Map type: {poi['osm_tag']}")
    if poi.get("year"):
        notes.append(f"Year taken: {poi['year']}")
    # Only the expander's own text: a description that is not from it is
    # Immich's place name for the photo, which is often the wrong town.
    about = (poi.get("description") or "").strip()
    if about and poi.get("description_source") == "ai":
        notes.append(f"About the place: {about}")
    if not notes:
        return "Notes on the place: none. Write the caption for this photo."
    return "Notes on the place:\n" + "\n".join(notes) + "\n\nWrite the caption for this photo."


def clean(text: Optional[str]) -> Optional[str]:
    """The model's answer as display text, or None if it is not a caption."""
    if not text:
        return None
    out = " ".join(str(text).split()).strip().strip('"“”').strip()
    out = _LEAD_RE.sub("", out)
    if len(out) < 20:
        return None
    lowered = out.lower()
    if any(marker in lowered for marker in _REFUSAL_MARKERS):
        return None
    if len(out) > _MAX_CHARS:
        cut = out[:_MAX_CHARS]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        if end < 40:
            return None
        out = cut[:end + 1]
    return out[0].upper() + out[1:]


class PhotoCaptions:
    """The captions written so far, on disk as {asset_id: {text, place, at}}."""

    def __init__(self, path: str, log=print):
        self._path = path
        self._log = log
        self._lock = threading.Lock()
        self._entries: Dict[str, Dict] = {}
        try:
            with open(path) as f:
                data = json.load(f)
            if isinstance(data, dict):
                self._entries = {k: v for k, v in data.items() if isinstance(v, dict)}
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log(f"Photo captions unreadable at {path}, starting empty: {e}")

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, asset_id: Optional[str], place: Optional[str] = None) -> Optional[str]:
        """The caption for a photo. With ``place`` given, only a caption that
        was written for that place name."""
        entry = self._entries.get(asset_id or "")
        if not entry or not entry.get("text"):
            return None
        if place is not None and entry.get("place", "") != place:
            return None
        return entry["text"]

    def put(self, asset_id: str, place: str, text: str) -> None:
        with self._lock:
            self._entries[asset_id] = {
                "text": text, "place": place,
                "at": datetime.now().isoformat(timespec="seconds"),
            }

    def save(self) -> None:
        with self._lock:
            tmp = self._path + ".tmp"
            try:
                os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
                with open(tmp, "w") as f:
                    json.dump(self._entries, f, ensure_ascii=False)
                os.replace(tmp, self._path)
            except OSError as e:
                self._log(f"Photo captions not saved to {self._path}: {e}")


def caption_photo(llm, image: bytes, poi: Dict, park: Optional[str] = None,
                  timeout: int = 120) -> Tuple[Optional[str], str]:
    """(caption, place) for one photo. The caption is None when the LLM gave
    nothing usable."""
    place = place_of(poi.get("name", ""))
    answer = llm.complete(build_prompt(poi, park), system=SYSTEM_PROMPT,
                          web_search=False, timeout=timeout, images=[image])
    return clean(answer), place
