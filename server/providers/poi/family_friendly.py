"""
Family-friendly POI provider wrapper.

Wraps any POI provider and filters out inappropriate content using LLM evaluation.
Falls back to keyword-based filtering if LLM is unavailable.
"""

import re
from typing import Dict, Iterable, List, Optional
from ..interfaces import POIProvider
from ..llm.base import llm_available
from .place_match import same_place, absorb, locality_tokens


# Blocklist of terms indicating inappropriate content for families.
# Substring match (case-insensitive) against name, description, and categories.
# This is a HARD filter — applied before any LLM evaluation. Anything that
# matches here is dropped, period. Add new entries when an inappropriate POI
# slips through the LLM.
CONTENT_BLOCKLIST = [
    # Explicit adult venues — generic terms
    "strip club", "stripclub", "gentlemen's club", "gentlemens club", "gentlemen club",
    "gentleman's club", "gentleman club", "adult entertainment", "adult club", "adult store",
    "adult shop", "adult video", "adult novelt", "adult bookstore",
    "sex shop", "sex toy", "lingerie store", "exotic dance", "exotic dancer",
    "topless", "burlesque", "cabaret", "showgirl", "go-go bar", "go go bar",
    "peep show", "swingers", "swinger club", "fetish",
    "massage parlor", "happy ending", "rub and tug", "asian massage",
    "escort", "escorts",
    # Known adult venue names/keywords (national chains). Those of one's own
    # area go in the config: [family-filter] blocked_words.
    "spearmint rhino", "déjà vu", "deja vu showgirls", "deja vu",
    "hustler", "spearmint", "sapphire gentlemen",
    "xxxotic", "xotic", "platinum club", "centerfolds",
    "playhouse lounge", "rick's cabaret", "ricks cabaret",
    # Cannabis
    "dispensary", "cannabis", "marijuana", "weed shop", "head shop",
    # Bars/nightclubs/smoke shops
    "hookah", "smoke shop", "vape shop", "vape store", "tobacco shop",
    "liquor store",
    # Guns/weapons
    "gun range", "shooting range", "gun shop", "gun store", "firearms",
    "ammunition", "tactical supply",
]

# Terms that describe what a place IS only when they appear in its NAME (or
# its OSM tags) — never in its description. A description legitimately
# mentions these about somewhere else or about history: 2026-11-17 the richer
# LLM descriptions got "Village Church Museum" and "Old Mills
# Heritage Park" blocked for saying "Latter-day Saints", and a park
# description can mention the cemetery next door.
CONTENT_BLOCKLIST_NAME_ONLY = [
    # Religious sites — generic religious words were removed from the hard
    # blocklist to avoid false positives on legitimate tourist landmarks
    # (Cathedral of Saint Agnes, Chapel Square, Lion Gate). The OSM tag
    # blocklist catches place_of_worship OSM entries; the LLM pass handles
    # nuanced cases for LLM-generated POIs. Kept are only terms that
    # clearly mean a private place of worship:
    "lds stake", "lds ward", "latter-day saints",
    # Cemeteries
    "cemetery", "memorial park", "mortuary", "funeral home", "crematorium",
]

# "Memorial park" names a cemetery or a park with a memorial in it. A park is
# mapped as one (leisure=park), or says whose memorial it is.
_MEMORIAL_OF = re.compile(r"\b(?:veterans?'?s?'?|war|soldiers'?|firefighters?'?|pioneers?'?)\s+memorial park")

# OSM tag values that ALWAYS mean "drop it" regardless of name. Matched against
# the POI's `categories` / `tags` blob (substring, case-insensitive).
CONTENT_BLOCKLIST_TAGS = [
    "amenity=stripclub", "amenity=brothel", "amenity=nightclub",
    "shop=erotic", "shop=adult", "shop=sex", "shop=cannabis",
    "shop=tobacco", "shop=weapons", "shop=guns", "shop=funeral_directors",
    "amenity=place_of_worship", "amenity=funeral_hall", "amenity=crematorium",
    "amenity=grave_yard", "landuse=cemetery", "landuse=religious",
]


class FamilyFriendlyPOIProvider(POIProvider):
    """POI provider wrapper that filters out non-family-friendly content.
    
    Wraps any POI provider and evaluates results using an LLM to ensure
    they are appropriate for families with children.
    
    Config:
        [poi]
        provider = familyFriendly(configurable)
        
        [family-filter]
        llms = openwebui(model: qwen2.5:7b)
        blocked_words = the velvet room, club example
    
    Usage:
        inner = ConfigurablePOIProvider(config, secrets)
        llm = LLMProviderChain(config, secrets, purpose="family-filter")
        provider = FamilyFriendlyPOIProvider(inner, llm)
        pois = provider.search(lat, lon, "restaurant", limit=10)
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "recommended",
        "why": (
            "A fixed word list drops what plainly does not suit. A model judges the "
            "rest; without one only the word list stands."
        ),
    }
    
    # An LLM approval list covering less than this share of a batch (of at
    # least MIN_APPROVAL_BATCH names) is treated as a bad answer, not as a
    # verdict — see _filter_with_llm.
    MIN_APPROVAL_RATIO = 0.5
    MIN_APPROVAL_BATCH = 4

    def __init__(self, inner_provider: POIProvider, llm_provider=None,
                 location_context: str = None, children_ages: str = "",
                 blocked_words: Iterable[str] = ()):
        """Initialize the family-friendly wrapper.
        
        Args:
            inner_provider: The POI provider to wrap
            llm_provider: Optional LLM provider for intelligent filtering
            location_context: Optional location name for context
            children_ages: e.g. "5-15" ([poi] children_ages); empty = not said
            blocked_words: Whole words or names that drop a place too, beside
                CONTENT_BLOCKLIST: the venues of one's own area
        """
        self._inner = inner_provider
        self._children_ages = children_ages
        self._llm = llm_provider
        self._location_context = location_context
        self._blocked_words = [w.strip().lower() for w in blocked_words if w.strip()]
    
    @property
    def name(self) -> str:
        return f"familyFriendly({self._inner.name})"
    
    def set_location_context(self, location: str) -> None:
        """Set location context for filtering decisions."""
        self._location_context = location
        # Pass through to inner provider if it supports it
        if hasattr(self._inner, 'set_location_context'):
            self._inner.set_location_context(location)
    
    def search(self, lat: float, lon: float, category: str,
               radius_meters: int = 40000, limit: int = 20) -> List[Dict]:
        """Search for POIs and filter for family-friendliness.

        Filtering is two-stage:
          1. Hard blocklist (always applied) — drops POIs whose name,
             description, or tags match a known-bad term. Anything that
             matches here is gone, period; the LLM never sees it.
          2. Optional LLM pass on the survivors for nuanced cases the
             blocklist can't anticipate.
        """
        # Get more results than requested since we'll filter some out
        results = self._inner.search(lat, lon, category, radius_meters, limit * 2)

        # Stage 1: hard blocklist — never bypassed
        results = self._filter_with_blocklist(results)

        # Stage 2: LLM pass on the survivors (if configured)
        if self._llm and results:
            results = self._filter_with_llm(results)

        return results[:limit]
    
    def search_all_categories(self, lat: float, lon: float,
                              radius_meters: int = 40000,
                              limit_per_category: int = 10) -> Dict[str, List[Dict]]:
        """Search all categories with family-friendly filtering.

        Two-stage filter (same as search()): blocklist always, then LLM if
        configured. A final cross-category dedup pass ensures no POI appears
        in more than one category after filtering.
        """
        if hasattr(self._inner, 'search_all_categories'):
            results = self._inner.search_all_categories(lat, lon, radius_meters,
                                                        limit_per_category * 2)
            def _screen(pois):
                # Stage 1: hard blocklist always
                pois = self._filter_with_blocklist(pois)
                # Stage 2: LLM on survivors
                if self._llm and pois:
                    pois = self._filter_with_llm(pois)
                return pois[:limit_per_category]

            # One LLM screening call per category — independent, so run them
            # concurrently (same bound as the inner pipeline's category pool).
            workers = min(getattr(self._inner, "_parallel_categories", 1), len(results))
            categories = list(results)
            if workers > 1:
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=workers,
                                        thread_name_prefix="poi-screen") as pool:
                    screened = list(pool.map(_screen, [results[c] for c in categories]))
                filtered = dict(zip(categories, screened))
            else:
                filtered = {c: _screen(results[c]) for c in categories}
            # Cross-category dedup: filtering may have shifted which POIs
            # survive per category, so deduplicate again here.
            return self._dedup_across_categories(filtered)
        else:
            # Fallback - use base search for each category
            from .base import POI_CATEGORIES
            results = {}
            for category in POI_CATEGORIES:
                pois = self.search(lat, lon, category, radius_meters, limit_per_category)
                if pois:
                    results[category] = pois
            return results
    
    @staticmethod
    def _verdict_is_exclude(value) -> bool:
        """"exclude" / "excluded" / {"verdict": "exclude", ...} → True."""
        if isinstance(value, dict):
            value = value.get("verdict") or value.get("decision") or value.get("action")
        if isinstance(value, bool):
            return not value
        return str(value or "").strip().lower().startswith("exclu")

    def _filter_with_llm(self, pois: List[Dict]) -> List[Dict]:
        """Use LLM to filter out inappropriate POIs.

        Per-index answer shape: the model maps EVERY index to "approve" or
        "exclude". Measured 2026-10-18 with qwen3.8-27b: the old "return a
        JSON array of APPROVED names" came
        back as "[]" on 12 of 15 calls even at temperature 0.2 — that
        model's modal answer for the shape — and the retry then sometimes
        returned a truncated list that silently dropped real places. The
        per-index shape answered 16/16 and cannot omit a place: an index
        missing from the reply counts as approved (fail open; the hard
        blocklist already ran).
        """
        if not pois:
            return []

        poi_names = [p.get("name", "") for p in pois]

        location_clause = ""
        if self._location_context:
            location_clause = f" in {self._location_context}"

        indexed = "\n".join(f"[{i}] {name}" for i, name in enumerate(poi_names))
        prompt = f"""You are screening places{location_clause} for a family with children{f' ages {self._children_ages}' if self._children_ages else ''}.

Places to evaluate:
{indexed}

ALWAYS APPROVE: zoos, aquariums, children's museums, amusement parks, splash pads, mini golf, bowling alleys, trampoline parks, state parks, national parks, reservoirs, hiking trails, family restaurants, fast food, ice cream shops, coffee shops, farmers markets, historic sites, scenic overlooks, campgrounds, and any clearly family-oriented venue.

EXCLUDE ONLY places that are clearly and specifically:
- Strip clubs, adult entertainment, gentlemen's clubs, exotic dance, burlesque, peep shows, escort services
- Adult retail stores (sex shops, adult bookstores, adult novelty)
- Cannabis dispensaries, smoke shops, vape shops, hookah lounges, liquor stores
- Gun ranges, shooting ranges (sport shooting ranges are OK if clearly recreational)
- Cemeteries, funeral homes, mortuaries

Names that are CLEARLY strip-club names (e.g. "Spearmint Rhino", "Centerfolds", "Déjà Vu Showgirls") should be EXCLUDED.

When in doubt about a family-friendly recreation spot, park, restaurant, or attraction — INCLUDE IT.
Only exclude what is clearly in the excluded categories above.

Return ONLY a JSON object mapping EVERY index (as a string) to "approve" or "exclude" — one entry per place, no omissions:
{{"0": "approve", "1": "exclude", "2": "approve", ...}}"""

        try:
            # web_search=False: screening a list of names we already have is
            # pure classification — no grounding needed, and with server-side
            # query generation disabled this long prompt would otherwise be
            # sent to the search engine verbatim as the query.
            # 120s: the ungrounded backend's slow tail (~10% of answers over
            # 55s) was hitting the old 60s limit several times a night.
            def _ask():
                try:
                    return self._llm.complete_json(prompt, timeout=600, web_search=False)
                except TypeError:
                    # Provider without a web_search kwarg
                    return self._llm.complete_json(prompt, timeout=600)

            result = _ask()
            if result is None:
                # No answer at all (timeout, transport) — one retry, unless
                # the provider's breaker is open and it would be an instant
                # None again. A wrong-shaped answer is NOT retried: with the
                # per-index shape that is no longer the failure mode.
                if llm_available(self._llm):
                    print("[FamilyFilter] LLM returned no answer — retrying once")
                    result = _ask()
                else:
                    print("[FamilyFilter] LLM returned no answer and the endpoint "
                          "is marked down — skipping retry")
            if not isinstance(result, dict) or not result:
                print(f"[FamilyFilter] LLM returned invalid response "
                      f"({type(result).__name__}), keeping the blocklist result")
                return self._filter_with_blocklist(pois)

            verdicts = {str(k).strip(): v for k, v in result.items()}
            filtered = []
            excluded = []
            for i, poi in enumerate(pois):
                if self._verdict_is_exclude(verdicts.get(str(i))):
                    excluded.append(poi.get("name", ""))
                else:
                    filtered.append(poi)
            missing = len(pois) - sum(1 for i in range(len(pois)) if str(i) in verdicts)

            # Fail open: the hard blocklist already ran, so a sweeping
            # exclusion is far more likely a bad answer than 16 strip clubs
            # in one batch — keep the batch instead.
            if len(pois) >= self.MIN_APPROVAL_BATCH and \
                    len(filtered) < len(pois) * self.MIN_APPROVAL_RATIO:
                print(f"[FamilyFilter] LLM approved only {len(filtered)}/{len(pois)} "
                      f"— treating as a bad answer, keeping the blocklist result")
                return self._filter_with_blocklist(pois)

            print(f"[FamilyFilter] LLM approved {len(filtered)}/{len(pois)} places"
                  + (f", excluded: {excluded}" if excluded else "")
                  + (f" ({missing} indices missing → approved)" if missing else ""))
            return filtered

        except Exception as e:
            print(f"[FamilyFilter] LLM filtering failed: {e}, keeping the blocklist result")
            return self._filter_with_blocklist(pois)

    def _filter_with_blocklist(self, pois: List[Dict]) -> List[Dict]:
        """Hard keyword/tag blocklist filter — always applied, never bypassed.

        CONTENT_BLOCKLIST terms match as case-insensitive substrings against
        the POI's name, description, categories, or tags. The config's own
        words match there too, as whole words.
        CONTENT_BLOCKLIST_NAME_ONLY terms (worship sites, cemeteries) match
        the name and the categories/tags only — not the description.
        OSM-style tag pairs from CONTENT_BLOCKLIST_TAGS match the
        categories/tags blob.
        """
        filtered = []
        for poi in pois:
            name = (poi.get("name", "") or "").lower()
            description = (poi.get("description", "") or "").lower()
            categories = str(poi.get("categories", "") or "").lower()
            tags = str(poi.get("tags", "") or "").lower()
            haystack_text = f"{name}\n{description}".replace("\u2019", "'")
            name = name.replace("\u2019", "'")
            haystack_tags = f"{categories}\n{tags}"

            # Check name/description for blocked terms (word-ish boundary).
            # Using substring match for "strip club" etc., but enforcing word
            # boundaries for very short tokens like "scores" to avoid false
            # positives on e.g. "Scoreboard Bar & Grill".
            blocked_by = None
            for term in CONTENT_BLOCKLIST:
                if len(term) <= 6 and " " not in term:
                    # Short single-word terms — require word boundary
                    if re.search(r"\b" + re.escape(term) + r"\b", haystack_text):
                        blocked_by = term
                        break
                else:
                    if term in haystack_text or term in haystack_tags:
                        blocked_by = term
                        break

            if blocked_by is None:
                blocked_by = next(
                    (w for w in self._blocked_words
                     if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", f"{haystack_text}\n{haystack_tags}")), None)

            # Name/tag-only terms: what the place is called or tagged as,
            # never what its description happens to mention.
            if blocked_by is None:
                for term in CONTENT_BLOCKLIST_NAME_ONLY:
                    if term == "memorial park" and ("leisure=" in haystack_tags
                                                    or _MEMORIAL_OF.search(name)):
                        continue
                    if term in name or term in haystack_tags:
                        blocked_by = term
                        break

            # OSM tag-pair matches (always strict)
            if blocked_by is None:
                for tag in CONTENT_BLOCKLIST_TAGS:
                    if tag in haystack_tags:
                        # A place of worship that OSM also maps as a visitor
                        # attraction (tourism=*) is a landmark — Cathedral of
                        # Saint Agnes, Chapel Square — not a private
                        # meetinghouse. Let it through to the LLM pass.
                        if (tag == "amenity=place_of_worship"
                                and "tourism=" in haystack_tags):
                            continue
                        blocked_by = tag
                        break

            if blocked_by is not None:
                print(f"[FamilyFilter] Blocked '{poi.get('name')}' "
                      f"(matched: {blocked_by})")
                continue

            filtered.append(poi)

        return filtered
    
    @staticmethod
    def _normalize_name(name: str) -> str:
        return "".join(c for c in name.lower() if c.isalnum())

    def _dedup_across_categories(self, results: Dict[str, List[Dict]]) -> Dict[str, List[Dict]]:
        """Remove POIs that appear in more than one category after filtering.

        Keeps each POI in the first category it appears in (insertion order).
        """
        seen: set = set()
        deduped: Dict[str, List[Dict]] = {}
        all_kept: List[Dict] = []
        stop = locality_tokens(self._location_context)
        for category, pois in results.items():
            kept = []
            for poi in pois:
                key = self._normalize_name(poi.get("name", ""))
                if not key or key in seen:
                    continue
                # Same building under another name in an earlier category
                # ("Fenwick Zoo" in kids, "Vermont's Fenwick Zoo" in unique).
                twin = next((k for k in all_kept if same_place(k, poi, stop)), None)
                if twin is not None:
                    absorb(twin, poi)
                    print(f"[FamilyFilter] Merged '{poi.get('name')}' ({category}) "
                          f"into '{twin.get('name')}' — same place")
                    continue
                seen.add(key)
                kept.append(poi)
                all_kept.append(poi)
            deduped[category] = kept
        return deduped

    def get_categories(self) -> Dict:
        """Pass through category config from inner provider."""
        if hasattr(self._inner, 'get_categories'):
            return self._inner.get_categories()
        return {}

    def supports_category(self, category: str) -> bool:
        """Check if the inner provider supports a category."""
        return self._inner.supports_category(category)
    
    def enrich(self, poi: Dict, lat: Optional[float] = None,
               lon: Optional[float] = None) -> Dict:
        """Pass through enrichment to inner provider."""
        return self._inner.enrich(poi, lat, lon)
    
    def get_reviews(self, poi_or_id, limit: int = 3) -> Optional[List[str]]:
        """Pass through reviews to inner provider."""
        if hasattr(self._inner, 'get_reviews'):
            return self._inner.get_reviews(poi_or_id, limit)
        return None
