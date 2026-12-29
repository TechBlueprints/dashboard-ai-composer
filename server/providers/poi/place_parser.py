"""Tolerant parsing of LLM place recommendations.

Grounded POI discovery runs through OpenWebUI with web search on. OpenWebUI
injects its RAG template around the search results, which tells the model to
"respond to the user query ... with inline citations [id]" — and about half
the time the model obeys *that* instead of our output-format instruction and
answers as a markdown chat reply: bullets with bold place names, nested
``*Address:*`` sub-bullets, bold section headers, ``[n]`` citation markers.

Measured 2026-10-17 on the production kiosk: 40 of 78 grounded discovery
calls came back as prose and were thrown away by the JSON extractor. None of
them were empty — every one named real places. This module recovers them.

Two entry points:

* ``parse_place_markdown(text)`` — the tolerant markdown-list parser.
* ``parse_place_response(text)`` — tries JSON first (a list of dicts, or a
  dict wrapping one), then falls back to the markdown parser.

Both return ``list[dict]`` with keys ``name``, ``description`` and, when the
text gave them, ``address`` and ``source`` (a URL). When the text cited search
results by number instead (``Source: [8]``, or ``[2][5]`` markers in the
description) the ids are kept under ``citations`` so
``parse_place_response(text, sources=...)`` can resolve them to the URLs
OpenWebUI returned alongside the answer (``LLMProvider.last_sources``).
"""

import json
import re
from typing import Dict, List, Optional, Tuple

# A list item: "- ", "* ", "• ", "1. ", "1) ". Captures the indent so nested
# sub-bullets can be told apart from top-level places.
_BULLET_RE = re.compile(r"^(?P<indent>[ \t]*)(?:[-*•]|\d{1,2}[.)])\s+(?P<body>.*\S)\s*$")

# Markdown headers and fully-bold "section" lines (**In Brindle**, ### Nearby).
_HEADER_RE = re.compile(r"^\s*(?:#{1,6}\s+.*|\*\*[^*]+\*\*:?\s*)$")

# Leading bold name, optionally link-wrapped: **Name**, **[Name](url)**,
# [**Name**](url), ***Name*** (bold-italic).
_BOLD_LINK_NAME_RE = re.compile(
    r"^\*{2,3}\[(?P<name>[^\]]+)\]\((?P<url>https?://[^)\s]+)\)\*{2,3}(?P<rest>.*)$", re.DOTALL)
_LINK_BOLD_NAME_RE = re.compile(
    r"^\[\*{2,3}(?P<name>[^*\]]+)\*{2,3}\]\((?P<url>https?://[^)\s]+)\)(?P<rest>.*)$", re.DOTALL)
_BOLD_NAME_RE = re.compile(
    r"^\*{2,3}(?P<name>[^*]+?)\*{2,3}(?P<rest>.*)$", re.DOTALL)

# Plain "Name — description" / "Name: description" (no bold).
_PLAIN_NAME_RE = re.compile(
    r"^(?P<name>[^:—–]{2,80}?)\s*(?:—|–|:|\s-\s)\s+(?P<rest>\S.*)$")

# Separator between the name and the description: ":", "—", "–", "-".
_SEP_RE = re.compile(r"^\s*[:—–\-]+\s*")

# Inline citations: [1], [2, 3], [1][2].
_CITATION_RE = re.compile(r"\s*\[\d+(?:\s*,\s*\d+)*\]")
_CITE_IDS_RE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")

# Labelled fields inside a line or sub-bullet. The label may be wrapped in
# emphasis: *Address:*, **Address**:, _Address_:
_LABEL_RE = re.compile(
    r"[*_]*\b(?P<label>Address|Location|Source|Sources|Website|URL|Link|More info)\b[*_]*\s*:[*_]*\s*",
    re.IGNORECASE)
_ADDRESS_LABELS = {"address", "location"}
_SOURCE_LABELS = {"source", "sources", "website", "url", "link", "more info"}

# Any short "Label:" prefix on a sub-bullet (up to three words, optionally
# wrapped in emphasis): "*Hours:*", "**Price range**:", "Why kids love it:".
_GENERIC_LABEL_RE = re.compile(r"^[*_]*[A-Za-z][\w'&/-]*(?:\s+[\w'&/-]+){0,2}[*_]*\s*:(?:\s|$|[*_])")

# A URL, optionally wrapped as <url>, [text](url) or (url).
_URL_RE = re.compile(r"https?://[^\s<>()\[\]]+")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")

# Headings that are section titles, not place names: "**In Brindle**",
# "### Nearby Options", "**Top Picks**". A heading not matching this that is
# followed by a prose paragraph is treated as a place (the model sometimes
# writes "**The Brindle Maze**" on its own line, then a paragraph about it).
_SECTION_HEADING_RE = re.compile(
    r"^(?:in|near|nearby|around|other|more|top|best|family|recommended|"
    r"recommendations?|overview|introduction|summary|notes?|additional|"
    r"further|places|attractions|restaurants|options|here|based|results?|"
    r"immediate|within|\d)",
    re.IGNORECASE)

# "Located at 88 N Quarry Rd, Brindle, Vermont, this ..." — a street
# address written into the prose when no Address: field was given.
_INLINE_ADDRESS_RE = re.compile(
    r"\b(?:located|situated|found)?\s*at\s+"
    r"(?P<addr>\d+[A-Za-z]?\s+[^.,;:()]{2,40},\s*[A-Z][^.,;:()]{1,30}"
    r"(?:,\s*(?:[A-Z]{2}|[A-Z][a-z]+(?:\s[A-Z][a-z]+)?))?(?:\s+\d{5})?)"
    r"(?=[.,;)]|\s)")

# Bullet "names" that are prose scaffolding, not places.
_NOT_A_PLACE = {
    "note", "notes", "tip", "tips", "disclaimer", "summary", "important",
    "recommendation", "recommendations", "overall", "conclusion", "caveat",
    "please note", "bonus", "honorable mention", "honorable mentions",
}


def _strip_emphasis(text: str) -> str:
    """Remove markdown bold/italic markers but keep the words."""
    text = re.sub(r"\*{1,3}([^*]+)\*{1,3}", r"\1", text)
    text = re.sub(r"(?<!\w)_{1,2}([^_]+)_{1,2}(?!\w)", r"\1", text)
    return text.replace("**", "").replace("*", "")


def _clean_description(text: str) -> str:
    text = _CITATION_RE.sub("", text)
    # Markdown links → their text (the URL, if wanted, was captured already).
    text = _MD_LINK_RE.sub(r"\1", text)
    text = re.sub(r"<(https?://[^>]+)>", "", text)
    text = _strip_emphasis(text)
    text = re.sub(r"\s+", " ", text).strip()
    # Dangling separators / stray punctuation left by field extraction.
    text = re.sub(r"^[\s:—–\-.,;]+", "", text)
    text = re.sub(r"\s*[—–\-,;:]+\s*$", "", text).strip()
    if text and text[-1] not in ".!?\"'":
        text += "."
    return text


def _clean_address(text: str) -> str:
    text = _CITATION_RE.sub("", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _strip_emphasis(text)
    text = re.sub(r"\s+", " ", text).strip()
    text = text.strip(" .;,—–-")
    # A parenthetical like "(approx.)" or "(see map)" is noise for a geocoder.
    text = re.sub(r"\s*\([^)]*\)\s*$", "", text).strip()
    if text.lower() in ("", "n/a", "na", "unknown", "not available", "not listed",
                        "not specified", "none", "varies", "various"):
        return ""
    return text


def _cited_ids(text: str) -> List[int]:
    """Citation ids in order of appearance: "[2][5, 1]" -> [2, 5, 1]."""
    ids: List[int] = []
    for group in _CITE_IDS_RE.findall(text or ""):
        for part in group.split(","):
            part = part.strip()
            if part.isdigit():
                n = int(part)
                if n not in ids:
                    ids.append(n)
    return ids


def _merge_ids(*lists: List[int]) -> List[int]:
    out: List[int] = []
    for lst in lists:
        for n in lst or []:
            if n not in out:
                out.append(n)
    return out


def _clean_url(text: str) -> str:
    m = _MD_LINK_RE.search(text)
    if m:
        return m.group(2)
    m = _URL_RE.search(text)
    if not m:
        return ""
    return m.group(0).rstrip(".,;:!?'\"")


def _split_fields(text: str) -> Tuple[str, str, str, List[int]]:
    """Pull ``Address:`` / ``Source:`` segments out of a description.

    Returns (description, address, source, source_citations). Fields are
    recognised wherever they appear; everything before the first label is the
    description, and unlabelled text after a field is appended back to the
    description. ``source_citations`` are the ``[n]`` ids written where a
    URL was asked for (``Source: [8]``).
    """
    address = ""
    source = ""
    source_cites: List[int] = []
    desc_parts: List[str] = []

    pieces = _LABEL_RE.split(text)
    # re.split with one named group yields [pre, label, val, label, val, ...]
    desc_parts.append(pieces[0])
    for i in range(1, len(pieces), 2):
        label = pieces[i].lower()
        value = pieces[i + 1] if i + 1 < len(pieces) else ""
        if label in _ADDRESS_LABELS:
            # The address runs to the end of the sentence; a URL ends it too.
            m = re.match(r"(?P<addr>[^\n]*?)(?=(?:\.\s+[A-Z])|\s+https?://|\s*$)", value)
            addr = m.group("addr") if m else value
            tail = value[len(addr):] if m else ""
            if not address:
                address = _clean_address(addr)
            if tail.strip(". "):
                desc_parts.append(tail.lstrip(". "))
        elif label in _SOURCE_LABELS:
            url = _clean_url(value)
            if url and not source:
                source = url
            if not url:
                # "Source: [8]" — the model cited a search result by its
                # RAG id instead of pasting the URL. Only ids right after
                # the label count; a later "[3]" belongs to the prose.
                m = re.match(r"\s*((?:\[\d+(?:\s*,\s*\d+)*\]\s*,?\s*)+)", value)
                if m:
                    source_cites = _merge_ids(source_cites, _cited_ids(m.group(1)))
            # Drop the URL (and any link text) from the description, keep
            # whatever prose followed it.
            rest = _MD_LINK_RE.sub("", value)
            rest = _URL_RE.sub("", rest)
            rest = re.sub(r"^\s*<\s*>\s*", "", rest)
            if rest.strip(" .,;()"):
                desc_parts.append(rest)
    description = " ".join(p for p in desc_parts if p and p.strip())
    return description, address, source, source_cites


def _parse_name(body: str) -> Tuple[str, str, str]:
    """Split a bullet body into (name, rest, url-from-name-link)."""
    body = body.strip()
    for rx in (_BOLD_LINK_NAME_RE, _LINK_BOLD_NAME_RE, _BOLD_NAME_RE):
        m = rx.match(body)
        if m and m.group("name").strip():
            name = m.group("name").strip()
            url = m.groupdict().get("url") or ""
            return name, m.group("rest"), url
    m = _MD_LINK_RE.match(body)
    if m:
        name = _strip_emphasis(m.group(1)).strip()
        return name, body[m.end():], m.group(2)
    m = _PLAIN_NAME_RE.match(body)
    if m:
        name = _strip_emphasis(m.group("name")).strip()
        # A "name" with sentence punctuation or a label is description text.
        if name and not re.search(r"[.!?]", name) and name.lower() not in _NOT_A_PLACE:
            return name, m.group("rest"), ""
    return "", body, ""


def _finish(item: Optional[Dict], out: List[Dict], seen: set) -> None:
    if not item:
        return
    name = _strip_emphasis(item["name"]).strip(" :—–-*_\"'")
    name = _CITATION_RE.sub("", name).strip()
    if not name or name.lower() in _NOT_A_PLACE:
        return
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    if not key or key in seen:
        return
    seen.add(key)
    raw_desc = " ".join(item["desc"])
    desc, addr, src, src_cites = _split_fields(raw_desc)
    result = {
        "name": name,
        "description": _clean_description(desc),
    }
    # Ids the model cited for this place, most specific first: a Source:
    # sub-bullet, then an inline Source: field, then markers in the prose.
    citations = _merge_ids(item.get("source_cites") or [], src_cites,
                           _cited_ids(raw_desc), _cited_ids(item["name"]))
    address = item.get("address") or addr
    if not address:
        m = _INLINE_ADDRESS_RE.search(desc)
        if m:
            address = _clean_address(m.group("addr"))
    source = item.get("source") or src
    if address:
        result["address"] = address
    if source:
        result["source"] = source
    if citations:
        result["citations"] = citations
    out.append(result)


def parse_place_markdown(text: str) -> List[Dict]:
    """Parse a markdown list of places into dicts.

    Accepts ``- `` / ``* `` / ``1. `` bullets whose item starts with a bold
    (or plain, or link-wrapped) place name followed by ``:``, ``—`` or ``-``;
    nested sub-bullets (``*Address:* ...``, ``Source: ...``) attach to the
    place above them; headers and non-bullet prose are ignored; ``[n]``
    citation markers are stripped; ``Address:`` and ``Source:`` written
    inline in the description are extracted too.
    """
    if not text:
        return []
    out: List[Dict] = []
    seen: set = set()
    current: Optional[Dict] = None
    place_indent: Optional[int] = None
    pending_heading: Optional[str] = None  # a bold/# line awaiting its paragraph

    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            if current is not None and current.get("para"):
                # A heading-paragraph place ends at the blank line; the next
                # paragraph (often "Please note that ...") is not about it.
                _finish(current, out, seen)
                current = None
            continue
        if _HEADER_RE.match(line):
            _finish(current, out, seen)
            current = None
            heading = _strip_emphasis(line.strip().lstrip("#")).strip(" :")
            heading = _CITATION_RE.sub("", heading).strip()
            if (heading and len(heading.split()) <= 10
                    and not _SECTION_HEADING_RE.match(heading)):
                pending_heading = heading
            else:
                pending_heading = None
            continue
        m = _BULLET_RE.match(line)
        if not m:
            if pending_heading is not None:
                # "**Name**" on its own line followed by prose: a place whose
                # description is the paragraph (seen in production answers).
                current = {"name": pending_heading, "desc": [line.strip()],
                           "address": "", "source": "", "para": True}
                pending_heading = None
                place_indent = None
                continue
            # Wrapped continuation of the current bullet (indented prose),
            # or the next line of a heading-paragraph place.
            if current is not None and (current.get("para") or line[:1] in (" ", "\t")):
                current["desc"].append(line.strip())
            continue
        pending_heading = None  # a heading followed by bullets was a section
        if current is not None and current.get("para"):
            _finish(current, out, seen)
            current = None
        indent = len(m.group("indent").expandtabs(4))
        body = m.group("body").strip()

        is_sub = current is not None and place_indent is not None and indent > place_indent
        if is_sub:
            lab = _LABEL_RE.match(body)
            if lab:
                label = lab.group("label").lower()
                value = body[lab.end():]
                if label in _ADDRESS_LABELS:
                    if not current.get("address"):
                        current["address"] = _clean_address(value)
                elif label in _SOURCE_LABELS:
                    url = _clean_url(value)
                    if url and not current.get("source"):
                        current["source"] = url
                    elif not url:
                        current["source_cites"] = _merge_ids(
                            current.get("source_cites") or [], _cited_ids(value))
                continue
            if _GENERIC_LABEL_RE.match(body):
                # Other labelled sub-bullets ("*Hours:* 11-9", "Price: $$")
                # are dropped — they read as a spec sheet on a tile.
                continue
            # Unlabelled sub-bullet: more description.
            current["desc"].append(body)
            continue

        # Top-level bullet: a new place.
        name, rest, url = _parse_name(body)
        _finish(current, out, seen)
        current = None
        if not name:
            # A bullet with no recognisable name (a bare sentence) is prose.
            place_indent = indent
            continue
        rest = _SEP_RE.sub("", rest, count=1)
        current = {"name": name, "desc": [rest] if rest else [], "address": "",
                   "source": url}
        place_indent = indent

    _finish(current, out, seen)
    return out


def _coerce_json_places(data) -> Optional[List[Dict]]:
    """Return a list of place dicts if ``data`` is (or wraps) one."""
    if isinstance(data, dict):
        for key in ("places", "results", "activities", "pois", "items"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            lists = [v for v in data.values() if isinstance(v, list)]
            data = lists[0] if lists else None
    if not isinstance(data, list):
        return None
    places = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        place = {
            "name": name,
            "description": _clean_description(str(item.get("description") or "")),
        }
        addr = _clean_address(str(item.get("address") or ""))
        if addr:
            place["address"] = addr
        raw_src = str(item.get("source") or item.get("url") or "")
        src = _clean_url(raw_src)
        if src:
            place["source"] = src
        citations = _merge_ids(_cited_ids(raw_src) if not src else [],
                               _cited_ids(str(item.get("description") or "")))
        if citations:
            place["citations"] = citations
        for k in ("lat", "lon", "latitude", "longitude", "image_url"):
            if item.get(k) not in (None, ""):
                place[k] = item[k]
        places.append(place)
    return places


def _extract_json(text: str):
    """Mirror of BaseLLMProvider._extract_json without the class dependency."""
    candidate = text
    try:
        if "```json" in candidate:
            candidate = candidate.split("```json")[1].split("```")[0]
        elif "```" in candidate:
            candidate = candidate.split("```")[1].split("```")[0]
        return json.loads(candidate.strip())
    except (json.JSONDecodeError, IndexError):
        pass
    for open_c, close_c in (("[", "]"), ("{", "}")):
        start = text.find(open_c)
        end = text.rfind(close_c)
        if start != -1 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                continue
    return None


def _sources_by_id(sources) -> Dict[int, Dict]:
    """Normalise a sources list to ``{citation_id: {url, title, snippet}}``.

    Accepts what ``OpenWebUIProvider.last_sources`` holds — dicts with
    ``id``/``url`` and optional ``title``/``snippet`` — or a plain list of
    URLs numbered from 1.
    """
    table: Dict[int, Dict] = {}
    if not isinstance(sources, (list, tuple)):
        return table
    for pos, entry in enumerate(sources, 1):
        title = snippet = ""
        if isinstance(entry, dict):
            url = str(entry.get("url") or entry.get("source") or "").strip()
            title = str(entry.get("title") or "")
            snippet = str(entry.get("snippet") or "")
            cid = entry.get("id")
            cid = int(cid) if isinstance(cid, int) or (isinstance(cid, str) and cid.isdigit()) else pos
        else:
            url, cid = str(entry or "").strip(), pos
        if url.startswith(("http://", "https://")) and cid not in table:
            table[cid] = {"url": url, "title": title, "snippet": snippet}
    return table


def _match_key(text: str) -> str:
    """Fold a place name (or a page title/snippet) for containment checks.

    Lower-case; apostrophes dropped ("Hank's" -> "hanks", "N'" -> "n");
    ``&`` and a standalone ``n`` both become ``and`` so "Stop N' Eat",
    "Stop & Eat" and "Stop and Eat" all fold alike; every other
    non-alphanumeric run becomes a single space.
    """
    text = (text or "").lower().replace("&", " and ")
    text = re.sub(r"[\'\u2019`]", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = re.sub(r"\bn\b", "and", text)
    return re.sub(r"\s+", " ", text).strip()


def _mentions(source: Dict, name_key: str) -> bool:
    if not name_key:
        return False
    hay = _match_key(f"{source.get('title', '')} {source.get('snippet', '')}")
    return f" {name_key} " in f" {hay} "


def resolve_citations(places: List[Dict], sources) -> int:
    """Fill ``source`` from ``citations`` for places that cited by number.

    When a place cites a single id, that id's URL is used. When it cites
    several (the model sometimes stamps every result on every bullet —
    "18 S Main St, Larkfield [1] [2] [3] [4] [5] [6] [7] [8]"), the first cited
    source whose title or snippet mentions the place name wins; if none
    does, the first cited id that maps to a URL is used, as before. Places
    that already have a URL are left alone. Returns how many places gained
    a source.
    """
    table = _sources_by_id(sources)
    if not table:
        return 0
    resolved = 0
    for place in places:
        if place.get("source"):
            continue
        cited = [table[cid] for cid in place.get("citations") or [] if cid in table]
        if not cited:
            continue
        chosen = cited[0]
        if len(cited) > 1:
            name_key = _match_key(place.get("name") or "")
            chosen = next((s for s in cited if _mentions(s, name_key)), cited[0])
        place["source"] = chosen["url"]
        resolved += 1
    return resolved


def parse_place_response(text: str, sources=None) -> Tuple[List[Dict], str]:
    """Parse an LLM discovery answer however it was formatted.

    Returns ``(places, fmt)`` where ``fmt`` is ``"json"``, ``"markdown"`` or
    ``"none"`` — logged so the kiosk journal shows which path recovered a
    call. ``sources`` (the grounding results the backend returned with the
    answer, see ``LLMProvider.last_sources``) lets ``Source: [n]`` citations
    resolve to real URLs.
    """
    places, fmt = _parse_place_response(text)
    if places and sources:
        resolve_citations(places, sources)
    return places, fmt


def _parse_place_response(text: str) -> Tuple[List[Dict], str]:
    if not text:
        return [], "none"
    text = re.sub(r"<think(?:ing)?>.*?</think(?:ing)?>", "", text,
                  flags=re.IGNORECASE | re.DOTALL).strip()
    if text.lstrip()[:1] in ("[", "{") or "```" in text:
        data = _extract_json(text)
        if data is not None:
            places = _coerce_json_places(data)
            if places:
                return places, "json"
            if isinstance(data, list) and not data:
                return [], "json"  # an explicit empty array: nothing verified
    places = parse_place_markdown(text)
    if places:
        return places, "markdown"
    # Last resort — JSON buried in prose that didn't start with a bracket.
    data = _extract_json(text)
    if data is not None:
        places = _coerce_json_places(data)
        if places:
            return places, "json"
    return [], "none"
