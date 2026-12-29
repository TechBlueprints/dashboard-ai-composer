"""
Configurable POI Provider.

A high-level POI provider that orchestrates the full discovery pipeline:
1. Fetch POIs from multiple sources (OSM, Yelp, Foursquare, etc.)
2. Optionally rank/filter with AI
3. Geocode to verify coordinates
4. Enrich with additional data (ratings, reviews)
5. Filter by drive time

All steps are configurable via the config file.
"""

import re

from typing import Optional, List, Dict, Any

from .place_parser import parse_place_response

from .base import BasePOIProvider
from ..failures import say
from ..interfaces import POIProvider
from ..llm.base import llm_available
from .parks import park_at
from .place_match import (same_place, prefer, absorb, locality_tokens,
                          haversine_m, venue_radius_m, is_minor_feature,
                          is_enclosure_tags)


# What the model is told of each kind, and how far to look for it. The tags a map
# is searched by are in base.py (POI_CATEGORIES).
DEFAULT_CATEGORIES = {
    "restaurant": {
        "description": "places to eat — restaurants, cafes, diners, fast food. STRICTLY food-service businesses only. NOT grocery stores, supermarkets, theaters, shops, gas stations, or entertainment venues.",
        # Short searchable phrase — becomes the literal web search query for LLM
        # discovery (the strict "description" above, with its NOT-clauses, would
        # make a garbage search query; it stays in the system prompt instead).
        "search_terms": "best family restaurants and places to eat",
        "max_drive_minutes": 42,  # reaches the small towns around, trims most of the city beyond
        "enable_ai_ranking": False,  # Use distance sort only — AI ranking picks famous city places over nearby ones
        "enable_llm_discovery": True,  # Re-enabled: geocode type filter now catches grocery stores/parks/hardware stores
        "enable_enrichment": True,
        "llm_examples": "Diners, family restaurants, ice cream shops, breakfast spots, pizza places, BBQ, cafes, sandwich shops, burger joints, tacos — ONLY places that primarily serve food. Do NOT suggest grocery stores, Whole Foods, Trader Joe's, Sprouts, supermarkets, theaters, bookstores, or retail shops.",
        "llm_radius_note": "Search the FULL 40-minute driving radius from the GPS coordinates — the named location may be rural with few options, so check ALL towns and cities within 40 min drive (e.g. if near a mountain resort, nearby ski towns or cities are fair game). Use the GPS coordinates to figure out what's actually nearby, not just the location name.",
    },
    "outdoor": {
        "description": "OUTDOOR recreation only — state parks, reservoirs, hiking trails, scenic overlooks, campgrounds. NOT museums, aquariums, indoor attractions, ski resorts, or urban city parks.",
        "search_terms": "outdoor recreation state parks hiking trails and reservoirs",
        "max_drive_minutes": 30,
        "enable_ai_ranking": False,  # Sort by proximity — closest real outdoor spots win
        "enable_enrichment": True,  # LLM can describe parks that Wikipedia doesn't cover
        # Location-neutral by design: local grounding comes from the VERIFIED
        # NEARBY PLACES (OSM) list injected into the discovery prompt, never
        # from named places baked in here.
        "llm_examples": "State parks, reservoirs, lakes, hiking trails, campgrounds, boat launches, scenic overlooks, rivers, canyons, nature preserves, recreation areas. Do NOT suggest museums, aquariums, ski resorts, or indoor venues.",
        "llm_radius_note": "Search up to 40 miles / 40 minutes drive — include nearby state parks, reservoirs, and trailheads. Only suggest places you can actually go OUTSIDE.",
    },
    "museum": {
        "description": "museums, historic sites, and cultural landmarks — NOT parks, outdoor recreation, movie theaters, cinemas, or performance venues.",
        "search_terms": "museums and historic sites",
        "max_drive_minutes": 45,
        "enable_enrichment": True,
        "llm_examples": "Museums, historic forts, pioneer homesteads, heritage sites, galleries, monuments, visitor centers, historic courthouses, historic bridges. NOT parks, playgrounds, recreational areas, movie theaters, cinemas, or performance venues.",
    },
    "kids": {
        "description": "dedicated kid-friendly ACTIVITY venues only — amusement parks, trampoline parks, zoos, arcades, water parks, children's museums. NOT restaurants, cafes, grocery stores, bookstores, regular parks, hiking trails, or any food/retail establishment.",
        "search_terms": "kids activities and attractions for children",
        "max_drive_minutes": 45,  # families travel farther for great kid activities
        "enable_enrichment": True,
        "llm_examples": "Arcades, mini golf, bowling alleys, trampoline parks, zoos, aquariums, children's museums, laser tag, splash pads, go-karts, amusement parks (use the short common name a local would say, not the full marketing name), petting zoos, public swimming pools, water parks, family fun centers. Do NOT suggest restaurants, pizza places, cafes, coffee shops, grocery stores, bookstores, theaters, or any food/retail business.",
        "llm_radius_note": "Search the FULL 30-45 minute driving radius from the GPS coordinates — check ALL nearby towns and cities, not just the named location. Rural areas often have major kid attractions in the nearest city (ski towns, resort areas, etc.) within easy reach.",
    },
    "unique": {
        "description": "local hidden gems, quirky attractions, and unique experiences — NOT parks, restaurants, cafes, coffee shops, grocery stores, retail stores, or any chain businesses",
        "search_terms": "unique local attractions and hidden gems",
        "max_drive_minutes": 45,
        # Re-enabled with strict prompt: banned chain restaurants by name.
        "enable_llm_discovery": True,
        "enable_enrichment": True,  # LLM can describe hidden gems that Wikipedia doesn't cover
        "llm_examples": (
            "Quirky roadside attractions, ghost towns, historic pioneer sites, railroad museums, "
            "old mill sites, local art installations, unusual landmarks, heritage centers, "
            "historic buildings on the National Register, independently-owned specialty museums, "
            "sculpture gardens, notable churches and cathedrals, "
            "county fairgrounds, drive-in theaters, historic theaters, oddities. "
            "IMPORTANT: Only suggest places that have a well-known street address and would appear in "
            "Google Maps — obscure ghost towns and unnamed arches often fail to verify. "
            "Do NOT suggest ANY restaurants, chain restaurants, fast food, coffee chains, or retail "
            "stores — no eatery of any kind qualifies, however locally beloved. "
            "Do NOT suggest parks, hiking trails, or outdoor recreation (those belong in 'outdoor'). "
            "ONLY suggest genuinely unusual or locally-specific places a tourist would not easily find."
        ),
        "llm_radius_note": (
            "Search up to 45 minutes drive from the GPS coordinates. "
            "Focus on historically or culturally significant local spots. "
            "Suggest at least 8-10 diverse options across different types."
        ),
    },
}


class ConfigurablePOIProvider(POIProvider):
    """A configurable POI provider that orchestrates the full discovery pipeline.
    
    This provider combines multiple data sources and processing steps:
    - Discovery: OSM, Yelp, Foursquare, Wikipedia, LLM suggestions
    - Ranking: Optional AI-based ranking and curation
    - Geocoding: Verify/improve coordinates via Google Places
    - Enrichment: Add ratings, reviews, photos from Yelp/Google
    - Filtering: Filter by drive time using routing provider
    
    Configuration is read from the config file:
        [poi]
        sources = osm, yelp, foursquare, llm
        enable_ai_ranking = true
        enable_enrichment = true
        enable_drive_time_filter = true
        max_drive_minutes = 30
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "recommended",
        "why": (
            "Places come from the map and other listings, are checked by geocoding "
            "and sorted by drive time with no model. Finding places the listings "
            "miss, and ranking them, are a model's when switched on."
        ),
    }
    
    def __init__(self, config=None, secrets=None,
                 discovery_providers: List[POIProvider] = None,
                 llm_provider=None,
                 description_expander_llm=None,
                 discovery_llm=None,
                 geocoding_provider=None,
                 routing_provider=None,
                 categories: Dict[str, Dict] = None):
        """Initialize the configurable POI provider.

        Args:
            config: ConfigProvider for settings
            secrets: SecretsProvider for credentials
            discovery_providers: List of POI providers for discovery
            llm_provider: LLM provider for ranking and suggestions
            description_expander_llm: LLM provider for expanding short descriptions
            discovery_llm: LLM provider for web-search-powered POI discovery
                           (used when structured sources return sparse results)
            geocoding_provider: Geocoding provider for coordinate verification
            routing_provider: Routing provider for drive time filtering
            categories: Category configurations (defaults to DEFAULT_CATEGORIES)
        """
        self._config = config
        self._secrets = secrets
        self._discovery_providers = discovery_providers or []
        self._llm = llm_provider
        self._description_llm = description_expander_llm
        self._discovery_llm = discovery_llm
        self._geocoding = geocoding_provider
        self._routing = routing_provider
        self._categories = categories or DEFAULT_CATEGORIES
        
        # Read config settings
        self._enable_ai_ranking = self._get_config_bool("poi.enable_ai_ranking", True)
        self._enable_enrichment = self._get_config_bool("poi.enable_enrichment", True)
        self._enable_drive_time = self._get_config_bool("poi.enable_drive_time_filter", True)
        # Read poi.max_drive_minutes, then fall back to thresholds.max_drive_time
        _drive_min = self._get_config_int("poi.max_drive_minutes", 0)
        if not _drive_min:
            _drive_min = self._get_config_int("thresholds.max_drive_time", 30)
        self._max_drive_minutes = _drive_min
        self._target_per_category = self._get_config_int("poi.target_per_category", 10)
        # Concurrency. The sweep's wall time is dominated by waiting on the
        # LLM (decode at ~20 tok/s per stream) and on Overpass; vLLM batches
        # concurrent streams almost for free (measured 1→8 streams: 23→138
        # tok/s aggregate, +5s per request), so categories and LLM batches
        # run on bounded pools. 1 restores the old sequential behaviour.
        self._parallel_categories = max(1, self._get_config_int("poi.parallel_categories", 4))
        self._parallel_llm_batches = max(1, self._get_config_int("poi.parallel_llm_batches", 4))
        
        # Who travels and how, for the discovery prompt: the model repeats it
        # ("a few miles from your Airstream", in a hotel in Florida).
        def said(key, otherwise):
            return (self._config.get(key) if self._config else None) or otherwise
        self._travellers = said("poi.travellers", "a family with children")
        self._travel_style = said("poi.travel_style", "on a trip")
        self._children_ages = said("poi.children_ages", "")

        # Location context for LLM prompts (set via set_location_context)
        self._location_context = None
    
    def set_location_context(self, location_name: str) -> None:
        """Set the current location context for LLM prompts.
        
        Args:
            location_name: City and state, e.g., "Alder Bend City, Vermont"
        """
        self._location_context = location_name
    
    def _get_config_bool(self, key: str, default: bool) -> bool:
        if not self._config:
            return default
        val = self._config.get(key)
        if val is None:
            return default
        return val.lower() in ("true", "1", "yes")
    
    def _get_config_int(self, key: str, default: int) -> int:
        if not self._config:
            return default
        val = self._config.get(key)
        if val is None:
            return default
        try:
            return int(val)
        except (ValueError, TypeError):
            return default
    
    @property
    def name(self) -> str:
        return "configurable"
    
    def get_categories(self) -> Dict[str, Dict]:
        """Get the category configurations."""
        return self._categories
    
    def search(self, lat: float, lon: float, category: str,
               radius_meters: int = 40000, limit: int = 10,
               exclude_names: set = None) -> List[Dict]:
        """Search for POIs using the full pipeline.

        Pipeline steps:
        1. Discovery: Query all configured providers
        2. Deduplication: Remove duplicate POIs by name/location
        3. AI Ranking: Optionally rank and curate with LLM
        4. Geocoding: Verify/improve coordinates
        5. Enrichment: Add ratings, reviews, etc.
        6. Drive Time: Filter by maximum drive time

        Args:
            exclude_names: Optional set of normalized POI names already shown in
                           other categories. Passed to the ranking prompt so the
                           AI avoids re-selecting them (used for "unique").
        """
        category_config = self._categories.get(category, {})

        # Step 1: Discovery - gather POIs from all sources
        raw_pois = self._discover(lat, lon, category, category_config, radius_meters, limit * 3)

        # Web-search LLM discovery — runs alongside structured sources.
        # Can be disabled per-category when structured sources (OSM/Yelp) are sufficient.
        if self._discovery_llm and category_config.get("enable_llm_discovery", True):
            print(f"[POI] Running web-search discovery for {category} (OSM found {len(raw_pois)})")
            # Pre-inject the structured candidates: the LLM sees real OSM
            # places (verified names + coordinates already on file) alongside
            # web search results, so its judgment runs over ground truth
            # instead of recall. Its picks from this list merge in dedup.
            llm_pois = self._get_llm_suggestions(lat, lon, category, category_config,
                                                  limit * 2, llm=self._discovery_llm,
                                                  exclude_names=exclude_names,
                                                  osm_candidates=raw_pois)
            print(f"[POI] Discovery returned {len(llm_pois)} POIs for {category}")
            raw_pois.extend(llm_pois)

        if not raw_pois:
            # Last resort: non-web LLM suggestions
            raw_pois = self._get_llm_suggestions(lat, lon, category, category_config, limit * 2,
                                                  exclude_names=exclude_names)

        if not raw_pois:
            return []

        # Step 2: Deduplicate — by name, then same-building name variants,
        # then minor features that sit inside a venue listed in this sweep.
        deduped = self._deduplicate(raw_pois)
        deduped = self._merge_same_place(deduped, category)
        self._register_venues(deduped)
        deduped = self._drop_contained(deduped, category, limit)

        # Step 3: AI Ranking (optional, can be disabled per-category)
        cat_ai_ranking = category_config.get("enable_ai_ranking", self._enable_ai_ranking)
        if cat_ai_ranking and self._llm and len(deduped) > limit:
            ranked = self._rank_with_ai(deduped, category, category_config, limit * 2,
                                        exclude_names=exclude_names)
            if ranked:
                deduped = ranked
        
        # Step 4: Geocoding - verify/improve coordinates
        geocoded = self._geocode_pois(deduped, lat, lon)
        
        # Post-geocode type validation: drop POIs where Google Places confirmed
        # the place is NOT the right category type (e.g. a fast_food OSM tag that
        # actually maps to a grocery store, hardware store, or park).
        geocoded = self._filter_by_geocode_type(geocoded, category)

        # LLM-discovered places have real coordinates now — catch the ones
        # that are a structured POI under another name ("Vermont's Fenwick Zoo").
        geocoded = self._merge_same_place(geocoded, category)

        # Pre-limit geocoded POIs before the expensive stages. LLM-discovered
        # POIs get reserved slots: they're web-search-grounded, family-curated
        # local picks, and a pure straight-line-distance cut lets nearby chains
        # crowd them out (e.g. a ski town's chains at 8mi beating a village's
        # local cafes at 11mi).
        geocoded.sort(key=lambda p: p.get("distance_miles", 999))
        geocoded = self._cut_with_llm_slots(geocoded, limit * 2, llm_slots=limit)

        # Step 5: Drive time filtering (optional, with per-category override).
        # Runs BEFORE description enrichment so we don't pay for LLM
        # descriptions of POIs the drive filter is about to discard.
        if self._enable_drive_time and self._routing:
            cat_max = category_config.get("max_drive_minutes")
            filtered = self._filter_by_drive_time(geocoded, lat, lon,
                                                   max_minutes=cat_max)
        else:
            filtered = geocoded

        # Final cut — same LLM-reserved-slot policy as the pre-cut, then
        # present in distance order.
        filtered.sort(key=lambda p: p.get("distance_miles", 999))
        results = self._cut_with_llm_slots(filtered, limit,
                                           llm_slots=max(1, limit // 2))
        results.sort(key=lambda p: p.get("distance_miles", 999))

        # Step 6: Enrichment (optional per category) — only on the final list.
        # (Photos are NOT attached here: dashboard_server's transform strips
        # provider photo fields and runs its own fetch_photos_for_activities
        # pass over the final activity list with the poi_sources photo chain.)
        if self._enable_enrichment and category_config.get("enable_enrichment", True):
            results = self._enrich_pois(results, lat, lon)

        n_llm = sum(1 for p in results if p.get("source") == "llm")
        n_pick = sum(1 for p in results if p.get("llm_pick"))
        print(f"[POI] {category} final: {len(results)} POIs "
              f"({n_llm} llm, {n_pick} llm-picked, "
              f"{len(results) - n_llm - n_pick} structured)")
        return results

    @staticmethod
    def _cut_with_llm_slots(pois: List[Dict], total: int, llm_slots: int) -> List[Dict]:
        """Cut a distance-sorted POI list to `total`, reserving up to
        `llm_slots` places for LLM-discovered POIs (nearest first).

        Structured-source POIs fill the remaining slots by distance. If there
        are fewer LLM POIs than reserved slots, structured POIs take the rest.
        """
        if len(pois) <= total:
            return list(pois)
        # llm_pick = a structured POI the LLM independently chose (merged in
        # dedup) — same curation signal as an LLM-discovered POI.
        def is_llm(p):
            return p.get("source") == "llm" or p.get("llm_pick")
        llm = [p for p in pois if is_llm(p)]
        rest = [p for p in pois if not is_llm(p)]
        keep = llm[:llm_slots]
        keep.extend(rest[:total - len(keep)])
        # Top up with remaining LLM POIs if structured sources ran short
        if len(keep) < total:
            keep.extend(llm[llm_slots:llm_slots + (total - len(keep))])
        return keep
    
    def search_all_categories(self, lat: float, lon: float,
                              radius_meters: int = 40000,
                              limit_per_category: int = 10) -> Dict[str, List[Dict]]:
        """Search all categories and return organized, deduplicated results.

        "unique" is processed last and receives an exclusion list of all POI
        names already found in other categories, so the AI ranking won't
        re-select places already shown elsewhere.

        After all categories are gathered, a cross-category dedup pass removes
        any POI that slipped through into more than one category — it stays in
        whichever category processed it first.

        Returns:
            Dict mapping category name to list of POIs
        """
        results = {}
        seen_names: set = set()  # normalized names accumulated across categories
        # Venues (zoos, museums, named parks) seen in any category's pool this
        # sweep — _drop_contained checks later categories against them.
        self._sweep_venues = []

        # Process all categories except "unique" first
        ordered = [c for c in self._categories if c != "unique"]

        def _run(category, exclude):
            try:
                return self.search(lat, lon, category, radius_meters,
                                   limit_per_category, exclude_names=exclude)
            except Exception as e:
                print(f"[POI] Category {category} failed: {type(e).__name__}: {e}",
                      flush=True)
                return []

        def _remember(pois):
            for p in pois:
                key = self._normalize_name(p.get("name", ""))
                if key:
                    seen_names.add(key)

        workers = min(self._parallel_categories, len(ordered)) if ordered else 1
        if workers > 1:
            # Concurrent categories can't see each other's finds, so they get
            # no exclusion list; the cross-category dedup below still keeps
            # each place in one category only. "unique" runs after them with
            # the full list — its whole point is "not already shown".
            from concurrent.futures import ThreadPoolExecutor
            print(f"[POI] Sweeping {len(ordered)} categories with {workers} workers",
                  flush=True)
            with ThreadPoolExecutor(max_workers=workers,
                                    thread_name_prefix="poi-cat") as pool:
                futures = {c: pool.submit(_run, c, None) for c in ordered}
                for category in ordered:
                    results[category] = futures[category].result()
            for category in ordered:
                _remember(results[category])
        else:
            for category in ordered:
                # Pass seen_names to ALL categories (not just unique) so the
                # discovery LLM knows not to re-suggest already-found places.
                pois = _run(category, seen_names if seen_names else None)
                results[category] = pois
                _remember(pois)

        if "unique" in self._categories:
            results["unique"] = _run("unique", seen_names if seen_names else None)

        # Final cross-category dedup: keep each POI in the first category only
        return self._dedup_across_categories(results)

    @staticmethod
    def _normalize_name(name: str) -> str:
        """Normalize a POI name for deduplication comparisons."""
        return "".join(c for c in name.lower() if c.isalnum())

    def _dedup_across_categories(self, results: Dict[str, List[Dict]]) -> Dict[str, List[Dict]]:
        """Remove POIs that appear in more than one category.

        Iterates categories in insertion order. The first category that contains
        a given POI keeps it; subsequent categories have it removed.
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
                twin = next((k for k in all_kept if same_place(k, poi, stop)), None)
                if twin is not None:
                    absorb(twin, poi)
                    print(f"[POI] Merged '{poi.get('name')}' ({category}) into "
                          f"'{twin.get('name')}' — same place")
                    continue
                seen.add(key)
                kept.append(poi)
                all_kept.append(poi)
            deduped[category] = kept
        return deduped

    # ------------------------------------------------------------------
    # Same-place merge and venue containment
    # ------------------------------------------------------------------

    def _merge_same_place(self, pois: List[Dict], category: str) -> List[Dict]:
        """Merge POIs that are one place under two names: within ~75 m and
        sharing most significant name words ("Hale Home Museum Of Vermont Quilt
        Arts" / "Museum of Vermont Quilt Art"). Keeps the curated or longer-named
        one in the earlier position and absorbs the other's extras."""
        stop = locality_tokens(self._location_context)
        kept: List[Dict] = []
        for poi in pois:
            idx = next((i for i, k in enumerate(kept) if same_place(k, poi, stop)), None)
            if idx is None:
                kept.append(poi)
                continue
            winner = prefer(kept[idx], poi)
            loser = poi if winner is kept[idx] else kept[idx]
            absorb(winner, loser)
            kept[idx] = winner
            print(f"[POI] {category} merged '{loser.get('name')}' into "
                  f"'{winner.get('name')}' — same place")
        return kept

    def _register_venues(self, pois: List[Dict]) -> None:
        """Remember this category's venues for the rest of the sweep."""
        venues = getattr(self, "_sweep_venues", None)
        if venues is None:
            venues = self._sweep_venues = []
        known = {(v.get("name"), v.get("lat"), v.get("lon")) for v in venues}
        for p in pois:
            if venue_radius_m(p) and (p.get("name"), p.get("lat"), p.get("lon")) not in known:
                venues.append(p)

    def _drop_contained(self, pois: List[Dict], category: str, limit: int) -> List[Dict]:
        """Drop minor features that sit inside a venue listed this sweep.

        A zoo enclosure, an artwork or a playground within a zoo, museum or
        named park is part of that venue's tile, not a destination of its
        own (2026-11-17: Grizzly Bear, Polar Bear, Amur Leopard next to the
        Fenwick Zoo tile). Tagged zoo exhibits go regardless of any venue.
        Never thins a category below ``limit``: in a small town the park's
        playground may be all the kids row has.
        """
        venues = getattr(self, "_sweep_venues", None) or []
        kept: List[Dict] = []
        contained: List[tuple] = []     # (poi, venue_name)
        enclosures: List[Dict] = []
        for poi in pois:
            if poi.get("source") != "llm" and is_enclosure_tags(poi.get("tags")):
                enclosures.append(poi)
                continue
            venue = None
            if is_minor_feature(poi) and poi.get("lat") is not None and poi.get("lon") is not None:
                for v in venues:
                    if v is poi or v.get("name") == poi.get("name"):
                        continue
                    if haversine_m(poi["lat"], poi["lon"], v["lat"], v["lon"]) <= venue_radius_m(v):
                        venue = v
                        break
            if venue is not None:
                contained.append((poi, venue.get("name", "?")))
            else:
                kept.append(poi)

        if enclosures:
            print(f"[POI] {category} zoo enclosures: dropped {len(enclosures)} "
                  f"({', '.join(p.get('name', '?') for p in enclosures[:10])})")

        # Floor: put the nearest contained features back if the pool would
        # otherwise fall under the category's target.
        shortfall = max(0, limit - len(kept))
        if shortfall and contained:
            contained.sort(key=lambda pv: pv[0].get("distance_miles", 999))
            restored, contained = contained[:shortfall], contained[shortfall:]
            kept.extend(p for p, _v in restored)
            print(f"[POI] {category} kept {len(restored)} contained features to "
                  f"reach {limit}: {', '.join(p.get('name', '?') for p, _v in restored[:8])}")

        by_venue: Dict[str, List[str]] = {}
        for poi, vname in contained:
            by_venue.setdefault(vname, []).append(poi.get("name", "?"))
        for vname, names in by_venue.items():
            print(f"[POI] {category} contained in {vname}: dropped {len(names)} "
                  f"({', '.join(names[:10])}{'…' if len(names) > 10 else ''})")
        return kept
    
    def _discover(self, lat: float, lon: float, category: str,
                  category_config: dict, radius_meters: int, limit: int) -> List[Dict]:
        """Gather POIs from all discovery providers."""
        all_pois = []
        
        for provider in self._discovery_providers:
            if not provider.supports_category(category):
                continue
            
            try:
                pois = provider.search(lat, lon, category, radius_meters, limit)
                for poi in pois:
                    poi["source"] = provider.name
                all_pois.extend(pois)
            except Exception as e:
                say(f"places: {provider.name}", e, "none from it")
        
        return all_pois
    
    def _get_llm_suggestions(self, lat: float, lon: float, category: str,
                             category_config: dict, limit: int,
                             llm=None, exclude_names: set = None,
                             osm_candidates: List[Dict] = None) -> List[Dict]:
        """Get POI suggestions from LLM.

        Args:
            llm: Override the default LLM. Pass self._discovery_llm to use the
                 web-search-enabled chain for rural/sparse areas.
            exclude_names: Optional set of normalized names already used in other
                           categories — injected into the prompt so the LLM skips them.
            osm_candidates: Structured-source POIs already discovered for this
                            category. Injected into the prompt as verified ground
                            truth so the LLM curates real places instead of
                            recalling from memory (its picks from this list are
                            merged with the structured copies in dedup).
        """
        llm = llm or self._llm
        if not llm:
            return []

        desc = category_config.get("description", category)
        examples = category_config.get("llm_examples", "")
        location = self._location_context or f"GPS coordinates {lat}, {lon}"

        exclusion_clause = ""
        if exclude_names:
            exclusion_clause = (
                "\n\nDo NOT suggest any of these places (already shown in other categories):\n"
                + "\n".join(f"- {n}" for n in sorted(exclude_names)[:40])
                + "\n"
            )

        osm_clause = ""
        if osm_candidates:
            lines = []
            for c in osm_candidates[:40]:
                cname = (c.get("name") or "").strip()
                if not cname:
                    continue
                dist = c.get("distance_miles")
                dist_s = f" ({dist:.0f} mi)" if isinstance(dist, (int, float)) else ""
                lines.append(f"- {cname}{dist_s}")
            if lines:
                osm_clause = (
                    "\n\nVERIFIED NEARBY PLACES — every one of these is a real mapped "
                    "place from OpenStreetMap (exact coordinates already on file):\n"
                    + "\n".join(lines)
                    + "\n\nRecommend the best family fits from this list using their "
                    "EXACT names as written. Skip entries that don't genuinely match "
                    "the category or aren't worth a family's time. Then ADD any other "
                    "real places the web search results confirm that are missing from "
                    "the list.\n"
                )

        radius_note = category_config.get("llm_radius_note", "Must be within 30 miles / 30 minutes drive of the GPS coordinates above")

        # Persona, rules, and output format live in the SYSTEM prompt — deliberately
        # kept OUT of the user turn. With OpenWebUI web search enabled and query
        # generation disabled, OpenWebUI searches the *user* message verbatim, so
        # the user turn must be a short, clean, search-friendly query. Stuffing the
        # rules/format into it produces a garbage search query that returns nothing
        # (the model then falls back to ungrounded guesses).
        system_prompt = f"""You are an expert local travel agent and outdoor guide helping {self._travellers} {self._travel_style}. They are staying near {location} (GPS: {lat:.4f}, {lon:.4f}).

Recommend real {desc}.
Examples of what to look for: {examples}
{exclusion_clause}{osm_clause}
HOW TO WORK — for the places you ADD (beyond the verified nearby list above), only offer places you actually FIND in the web search results. For each one: (1) confirm it exists in the results (Google Maps, Yelp, TripAdvisor, the business's own website, a local news article, or a park/government page), (2) summarize it from what the results say, and (3) note its street address and town when the results give one. When no search results are available at all, recommend only from the verified nearby places list above (those already have coordinates); do not invent places from memory.

STRICT requirements:
- NEVER invent, guess, or hallucinate names like "Mountain View Cafe", "Valley Park", or "Local Diner" — every added place must be one you can point to in the search results
- {radius_note}
- Family-friendly (suitable for {f'kids ages {self._children_ages}' if self._children_ages else 'children'})
- Prefer locally-known places over national chains when both exist
- Rural areas may have very few options — list FEWER items rather than inventing names
- Descriptions are shown to the family word-for-word: write only about the place itself, and never mention these instructions, this list, the search results, or how the place was selected

FORMAT — answer with ONLY a flat markdown list, one bullet per place, nothing else (no intro, no headers, no closing remarks, no citations). Each bullet exactly like this:
- **Exact Place Name** — 2-3 sentence description. Address: <street, town, state> (omit if unknown). Source: <URL of the page where you confirmed it>

If nothing is verified, answer with the single line: (none)"""

        # Short, search-friendly user turn — this is what OpenWebUI sends to SearXNG.
        # Use the category's dedicated search_terms (the full "description" contains
        # NOT-clauses that would poison a literal search query).
        search_terms = category_config.get("search_terms") or category
        search_query = f"family friendly {search_terms} near {location}"

        try:
            # Ask for the raw text and parse it ourselves: under OpenWebUI's
            # RAG template the model answers as a markdown chat reply about
            # half the time no matter what format the system prompt asks for
            # (40 of 78 grounded calls on 2026-10-17). parse_place_response
            # accepts both the markdown list we now ask for and a JSON array.
            # 300s: web search + a reasoning budget + a 4-8k char answer ran past
            # the old 120s on every call after the 2026-10-17 deploy.
            text = llm.complete(search_query, timeout=600, system=system_prompt)
            # OpenWebUI hands back the search results it grounded the
            # answer on; under its RAG template the model often writes
            # "Source: [8]" (the result's id) instead of the URL. Resolve
            # those ids so the place still gets a real source URL.
            sources = getattr(llm, "last_sources", None)
            if not isinstance(sources, list):
                sources = None
            result, fmt = parse_place_response(text or "", sources=sources)
            if not result:
                print(f"[POI] LLM discovery for {category}: no places parsed "
                      f"(format={fmt}, {len(text or '')}c, head={str(text)[:120]!r})")
                return []
            cited = sum(1 for r in result if isinstance(r, dict) and r.get("citations"))
            with_url = sum(1 for r in result if isinstance(r, dict)
                           and str(r.get("source", "")).startswith("http"))
            print(f"[POI] LLM discovery for {category}: parsed {len(result)} "
                  f"places as {fmt} ({len(text)}c; {with_url} with source URL, "
                  f"{cited} cited [n], {len(sources or [])} sources returned)")

            pois = []
            for item in result:
                if not isinstance(item, dict):
                    continue
                name = item.get("name", "")
                if not name:
                    continue

                # Guard the discovery path too: if the LLM returned refusal
                # boilerplate as a suggestion's description, that "place" is
                # untrustworthy — skip it entirely.
                item_desc = item.get("description", "")
                if item_desc and self._is_refusal(item_desc):
                    continue
                item_desc = self._strip_meta_text(item_desc) if item_desc else ""

                llm_url = item.get("source", "")  # URL the LLM used to verify
                llm_img = (item.get("image_url") or "").strip()
                poi = {
                    "name": name,
                    "description": item_desc,
                    "category": category,
                    "source": "llm",
                    "description_ai_generated": True,
                    "llm_source_url": llm_url,
                    "source_url": llm_url if llm_url.startswith("http") else "",
                    # Validated at photo-fetch time (last-resort image). The
                    # prompt no longer asks for one (it was always empty), but
                    # a JSON answer may still volunteer it.
                    "llm_image_url": llm_img if llm_img.startswith("http") else "",
                }
                # Street address / town the model read off the search results.
                # _geocode_pois tries "<name>, <address>" before the bare name,
                # so trail/overlook names that geocode to nothing on their own
                # ("Upper Tamarack Beaver Pond Trail") still resolve.
                llm_address = (item.get("address") or "").strip()
                if llm_address:
                    poi["llm_address"] = llm_address

                # LLM-provided coordinates (JSON answers only) are hints at
                # best — in practice the anchor GPS copied back. Always geocode.
                item_lat = item.get("lat") or item.get("latitude")
                item_lon = item.get("lon") or item.get("longitude")
                if (isinstance(item_lat, (int, float)) and isinstance(item_lon, (int, float))
                        and abs(float(item_lat)) <= 90 and abs(float(item_lon)) <= 180):
                    poi["llm_hint_lat"] = float(item_lat)
                    poi["llm_hint_lon"] = float(item_lon)
                poi["coords_ai_generated"] = True  # always geocode LLM suggestions

                pois.append(poi)

            return pois

        except Exception as e:
            print(f"[POI] LLM discovery for {category} FAILED: {type(e).__name__}: {e}")
            return []

    # Names that are technically POIs but make terrible activity tiles:
    # roadside plaques, survey markers, and unnamed map artifacts. Applied to
    # every category during dedup — a tile reading "Barrow Benchmark" or
    # "Miller Flat Historical Marker" is noise no matter where it shows up.
    _NOISE_NAME_RE = None  # compiled lazily below

    @classmethod
    def _is_noise_name(cls, name: str) -> bool:
        import re
        if cls._NOISE_NAME_RE is None:
            cls._NOISE_NAME_RE = re.compile(
                r"(historical marker|historic marker|historical monument"
                r"|benchmark|survey marker|mile ?marker)\s*$", re.I)
        return bool(cls._NOISE_NAME_RE.search(name.strip()))

    def _deduplicate(self, pois: List[Dict]) -> List[Dict]:
        """Remove duplicate POIs by normalized name (and drop noise names).

        Duplicates aren't purely discarded: when an LLM suggestion duplicates a
        structured POI (the common case with OSM candidates pre-injected into
        the discovery prompt), the kept structured copy adopts the LLM's
        family-oriented description and is flagged ``llm_pick`` so it competes
        for the LLM-reserved result slots. Without this merge, every LLM pick
        of a real mapped place would be silently invisible.
        """
        seen = set()
        by_key = {}
        deduped = []

        for poi in pois:
            name = poi.get("name", "")
            if not name:
                continue
            if self._is_noise_name(name):
                continue

            # Normalize name for comparison
            key = name.lower().strip()
            for suffix in [" inc", " llc", " restaurant", " cafe", " coffee"]:
                if key.endswith(suffix):
                    key = key[:-len(suffix)]
            key = "".join(c for c in key if c.isalnum() or c.isspace())

            if key and key not in seen:
                seen.add(key)
                by_key[key] = poi
                deduped.append(poi)
            elif key:
                kept = by_key.get(key)
                if kept is not None:
                    # Merge references from the duplicate: a Wikipedia dup
                    # can supply the reference photo/URL an OSM primary lacks.
                    for field in ("reference_photo_url", "reference_photo_source",
                                  "source_url", "llm_image_url"):
                        if not kept.get(field) and poi.get(field):
                            kept[field] = poi[field]
                    if (poi.get("source") == "llm"
                            and kept.get("source") != "llm"):
                        kept["llm_pick"] = True
                        desc = (poi.get("description") or "").strip()
                        if len(desc) > len((kept.get("description") or "").strip()):
                            kept["description"] = desc
                            kept["description_ai_generated"] = True

        return deduped
    
    def _rank_with_ai(self, pois: List[Dict], category: str,
                      category_config: dict, limit: int,
                      exclude_names: set = None) -> Optional[List[Dict]]:
        """Use AI to rank and select the best POIs.

        The model answers with the chosen *indices* in order; the candidates
        it did not pick are appended after them in their original order
        rather than discarded. The old name-array shape returned only the
        names it could match and silently shrank a category (2026-10-18:
        kids went from 36 candidates to a final of 1 with the ranker the
        only unlogged shrinking step).

        Args:
            exclude_names: Optional set of normalized names to tell the AI to
                           skip (used when ranking "unique" to avoid repeating
                           places already selected for other categories).
        """
        if not self._llm:
            return None

        candidates = pois[:50]  # Limit to 50 for prompt size

        # Build list of POI names with distance hints for ranking
        # POIs from OSM/Yelp/Foursquare already have distance_miles; LLM suggestions don't yet
        def _poi_line(i: int, p: Dict) -> str:
            name = p.get("name", "")
            dm = p.get("distance_miles")
            if dm is not None:
                return f"[{i}] {name} (~{dm:.0f} mi away)"
            return f"[{i}] {name} (distance unknown)"

        poi_lines = [_poi_line(i, p) for i, p in enumerate(candidates)]

        exclusion_clause = ""
        if exclude_names:
            # Re-inflate normalized keys back to display form via the pois list
            excluded_display = [
                p.get("name", "") for p in pois
                if self._normalize_name(p.get("name", "")) in exclude_names
            ]
            # Also pass any names not in the current list (from other categories)
            all_excluded = sorted(set(excluded_display) | {
                n for n in exclude_names
            })
            if all_excluded:
                exclusion_clause = (
                    f"\n\nDo NOT select any of these places "
                    f"(already shown in other categories):\n"
                    + "\n".join(f"- {n}" for n in all_excluded[:60])
                )

        cat_desc = category_config.get("description", category)
        prompt = f"""From this list of {category} places, select the {limit} BEST options for a traveler.

Category must match: {cat_desc}

Places (with approximate distance from traveler):
{chr(10).join(poi_lines)}

Criteria (in priority order):
1. PROXIMITY: strongly prefer closer places. A decent restaurant 5 miles away beats a great one 40 miles away.
2. CATEGORY FIT: only select places that genuinely match "{category}" — e.g. restaurants must serve food, outdoor must be actual outdoor recreation.
3. QUALITY: interesting, well-regarded, or locally loved places within the category.
4. VARIETY: good mix of options.{exclusion_clause}

Return ONLY a JSON array of the selected indices (as numbers) in order of recommendation, closest/best first, at most {limit} entries:
[3, 0, 7, ...]"""

        try:
            # web_search=False: ranking is pick-from-list classification over
            # places we already have — no grounding needed, and with server-side
            # query generation disabled this long prompt would otherwise be sent
            # to the search engine verbatim (garbage query, wasted latency).
            # reasoning="off": this shares the [poi-ai] chain; pick-from-list
            # ranking needs no thinking budget (the previous "low" still cost
            # 1699 reasoning tokens / 32s on 2026-10-18).
            # 120s like the other ungrounded calls: the one timeout in the
            # first post-fix sweep (2026-10-18) was this ranker at 60s.
            result = self._llm.complete_json(prompt, timeout=600, web_search=False,
                                             reasoning="off")
            if isinstance(result, dict):
                # Tolerate {"selected": [...]} / {"indices": [...]}
                for key in ("selected", "indices", "ranked", "result"):
                    if isinstance(result.get(key), list):
                        result = result[key]
                        break
            if not result or not isinstance(result, list):
                return None

            # Resolve each entry: an index, a digit string, or (legacy) a name.
            by_name = {}
            for i, poi in enumerate(candidates):
                by_name[poi.get("name", "").lower().strip()] = i
            chosen: List[int] = []
            for entry in result:
                idx = None
                if isinstance(entry, bool):
                    continue
                if isinstance(entry, (int, float)):
                    idx = int(entry)
                elif isinstance(entry, str):
                    e = entry.strip().strip("[]")
                    if e.isdigit():
                        idx = int(e)
                    else:
                        idx = by_name.get(e.lower())
                elif isinstance(entry, dict):
                    v = entry.get("index", entry.get("id"))
                    if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().isdigit()):
                        idx = int(v)
                    elif isinstance(entry.get("name"), str):
                        idx = by_name.get(entry["name"].lower().strip())
                if idx is not None and 0 <= idx < len(candidates) and idx not in chosen:
                    chosen.append(idx)

            if not chosen:
                print(f"[POI] {category} ranker: no usable indices in "
                      f"{str(result)[:80]!r} — keeping original order")
                return None

            ranked = [candidates[i] for i in chosen]
            remainder = [p for i, p in enumerate(pois)
                         if i >= len(candidates) or i not in chosen]
            # Top up from the unranked rest only when the model picked fewer
            # than asked. Appending everything (2026-10-18) put ranker-
            # rejected filler on the board — public artworks 43 min out, a
            # playground node called "hollow log".
            shortfall = max(0, limit - len(ranked))
            appended = remainder[:shortfall]
            print(f"[POI] {category} ranker kept {len(ranked)} of {len(pois)}, "
                  f"appended {len(appended)} unranked to reach {limit}"
                  + (f": {', '.join(p.get('name', '?') for p in appended[:8])}"
                     f"{'…' if len(appended) > 8 else ''}" if appended else ""))
            return ranked + appended

        except Exception as e:
            print(f"[POI] {category} ranker failed: {e}")
            return None

    @staticmethod
    def _address_is_specific(address: str) -> bool:
        """Can this address be geocoded on its own, without the place name?

        True for a street address ("17 Barnaby Lane, Brindle, VT") or a named
        site plus town ("Upper Tamarack State Park, Brindle, VT"); False for a bare
        "Brindle, VT" — that only names the town.
        """
        address = (address or "").strip()
        if re.match(r"\d+[A-Za-z]?\s+\S", address):
            return True
        return len([p for p in address.split(",") if p.strip()]) >= 3

    # Nominatim result classes that are place features worth pinning a POI
    # to. Anything else — highway=*, route=*, boundary=administrative, bare
    # addresses — means the geocoder matched a road or an address *near*
    # the name rather than the place itself. Measured on the kiosk
    # 2026-10-17/18: LLM-discovered places were landing on highway/
    # residential, highway/unclassified, highway/secondary and place/house
    # ("Barnaby's" → highway/unclassified). Same pick/reject shape as
    # geocoding/lodging.py; Google results carry no class and pass through.
    _GEOCODE_FEATURE_CLASSES = frozenset({
        "amenity", "tourism", "leisure", "shop", "natural", "historic",
        "building", "man_made", "sport", "office", "craft", "place",
        "landuse", "waterway", "railway", "aeroway", "public_transport",
        "healthcare", "club", "boundary",
    })
    # place/* is fine (town, village, locality, neighbourhood...) except the
    # address-interpolation types, which are a house number, not a place.
    _GEOCODE_ADDRESS_PLACE_TYPES = frozenset({
        "house", "houses", "postcode", "house_number", "house_name",
    })
    # boundary/* is an outline whose centroid is nowhere in particular
    # (administrative = a town/county polygon) — except protected areas and
    # national parks, which are real destinations.
    _GEOCODE_AREA_BOUNDARY_TYPES = frozenset({
        "protected_area", "national_park", "aboriginal_lands",
    })

    @classmethod
    def _geocode_rejection(cls, result) -> Optional[str]:
        """Why a geocode hit is a road/address rather than a place feature.

        Returns the offending ``class/type`` for the log, or None when the
        hit is acceptable (or carries no OSM class to judge by).
        """
        if not isinstance(result, dict):
            return None
        klass = str(result.get("class") or "").lower()
        typ = str(result.get("type") or "").lower()
        if not klass:
            return None
        if klass == "place":
            return f"{klass}/{typ}" if typ in cls._GEOCODE_ADDRESS_PLACE_TYPES else None
        if klass == "boundary":
            return None if typ in cls._GEOCODE_AREA_BOUNDARY_TYPES else f"{klass}/{typ}"
        if klass in cls._GEOCODE_FEATURE_CLASSES:
            return None
        return f"{klass}/{typ}"

    def _geocode_pois(self, pois: List[Dict], center_lat: float,
                      center_lon: float) -> List[Dict]:
        """Verify/improve POI coordinates using geocoding."""
        if not self._geocoding:
            return pois
        
        geocoded = []
        # primary_type comes only from Google Places. When the geocoding chain
        # is Nominatim-only (Google key dead/absent), every per-POI lookup below
        # is a wasted rate-limited call — probe a few, then stop for this run.
        primary_type_misses = 0
        _PRIMARY_TYPE_PROBE_LIMIT = 3
        for poi in pois:
            # POIs from structured sources (OSM, Foursquare, Yelp) already have accurate
            # coordinates — skip coordinate geocoding but still query Google Places for
            # primary_type so the post-geocode type filter can drop mismatched POIs
            # (e.g. fast_food-tagged deli counters inside grocery stores / hardware stores).
            if poi.get("lat") and poi.get("lon") and not poi.get("coords_ai_generated"):
                if (self._geocoding and not poi.get("geocode_primary_type")
                        and primary_type_misses < _PRIMARY_TYPE_PROBE_LIMIT):
                    name = poi.get("name", "")
                    try:
                        result = self._geocoding.geocode(name, near_lat=center_lat, near_lon=center_lon)
                        if result and result.get("primary_type"):
                            poi["geocode_primary_type"] = result["primary_type"]
                        else:
                            primary_type_misses += 1
                            if primary_type_misses == _PRIMARY_TYPE_PROBE_LIMIT:
                                print("[POI] geocoder returns no primary_type "
                                      "(Nominatim-only chain?) — skipping type "
                                      "probes for remaining structured POIs")
                    except Exception:
                        primary_type_misses += 1
                geocoded.append(poi)
                continue
            
            name = poi.get("name", "")
            if not name:
                continue
            
            try:
                from math import radians, sin, cos, sqrt, atan2
                R = 3959

                def haversine(lat1, lon1, lat2, lon2):
                    dlat = radians(lat2 - lat1)
                    dlon = radians(lon2 - lon1)
                    a = sin(dlat/2)**2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon/2)**2
                    return R * 2 * atan2(sqrt(a), sqrt(1-a))

                is_llm_poi = poi.get("source") == "llm" or poi.get("coords_ai_generated")

                def _usable(res):
                    if not (res and res.get("lat") and res.get("lon")):
                        return False
                    return haversine(center_lat, center_lon,
                                     res["lat"], res["lon"]) <= 150

                # A place/house hit for a query that carried the model's
                # house-numbered street address: not a mapped feature, but
                # it IS that building. Kept as a last resort for businesses
                # Nominatim only knows by address (Mill Burger, 40 N Elm
                # St — dropped in the first post-filter sweep). Street-only
                # hits (highway/*) are never kept.
                house_fallback = {"res": None, "query": None}

                def _geocode(query, address_query=False):
                    """Geocode one variant; a road/address hit counts as a
                    miss so the chain falls through to the next variant
                    (and ultimately drops the POI as unverifiable)."""
                    res = self._geocoding.geocode(query, near_lat=center_lat,
                                                  near_lon=center_lon)
                    rejected = self._geocode_rejection(res)
                    if rejected:
                        print(f"[POI] Geocode rejected for '{name}': {query!r} → "
                              f"{rejected} is a road/address, not a place")
                        if (address_query and rejected == "place/house"
                                and house_fallback["res"] is None
                                and _usable(res)):
                            house_fallback["res"] = res
                            house_fallback["query"] = query
                        return None
                    return res

                # Geocoding strategy for LLM-sourced POIs:
                # 0. If the model read a street address / town off the search
                #    results, try "<name>, <address>" first. Trail, overlook
                #    and park-feature names ("Upper Tamarack Beaver Pond
                #    Trail") often geocode to nothing on their own and were
                #    being dropped as unverifiable; the address pins them.
                # 1. Try bare name — the lat/lon bias handles local disambiguation,
                #    and many places (e.g. Pinwheel amusement park in Farrow) are in a
                #    nearby city, not the main city, so appending the city name finds the wrong one.
                # 2. If the bare-name result is missing or lands > 150 miles away, retry with
                #    location context appended (catches globally ambiguous names like "The Galileo"
                #    which otherwise lands in a distant city).
                result = None
                llm_address = (poi.get("llm_address") or "").strip() if is_llm_poi else ""
                if llm_address:
                    has_house_number = bool(re.match(r"\d+[A-Za-z]?\s+\S", llm_address))
                    result = _geocode(f"{name}, {llm_address}",
                                      address_query=has_house_number)
                    if not _usable(result) and self._address_is_specific(llm_address):
                        # The name may be the model's paraphrase; a street
                        # address is unambiguous on its own, and a park/site
                        # address ("Upper Tamarack State Park, Brindle, VT") puts a
                        # trail at its park — close enough for a drive-time tile.
                        # A bare "Town, ST" is not tried: it would pin unverified
                        # places to the town center. (A street address that
                        # resolves to place/house or the road itself is
                        # rejected by _geocode — only a mapped building or
                        # the business at that address counts.)
                        result = _geocode(llm_address, address_query=has_house_number)
                    if not _usable(result):
                        result = None
                if result is None:
                    result = _geocode(name)

                if is_llm_poi and self._location_context:
                    if not _usable(result):
                        # Retry with full location context to resolve globally
                        # ambiguous names ("The Galileo" otherwise lands in Italy)
                        result = _geocode(f"{name}, {self._location_context}")
                    if not _usable(result) and "," in self._location_context:
                        # Full context can be too narrow: "The Galileo, Brindle
                        # County, Vermont" finds nothing because the place is one
                        # county over. Last try with just the state.
                        state = self._location_context.rsplit(",", 1)[-1].strip()
                        result = _geocode(f"{name}, {state}")

                if not _usable(result) and house_fallback["res"] is not None:
                    result = house_fallback["res"]
                    poi["geocode_fallback"] = "street_address"
                    print(f"[POI] Geocode fallback for '{name}': no mapped feature, "
                          f"pinned to its street address "
                          f"{house_fallback['query']!r} (place/house)")

                if result and result.get("lat") and result.get("lon"):
                    geo_lat = result["lat"]
                    geo_lon = result["lon"]
                    geo_dist = haversine(center_lat, center_lon, geo_lat, geo_lon)

                    # Only accept the geocoded result if it's within 150 miles.
                    # If the best match is farther than that, the place either doesn't
                    # exist locally or the LLM used the wrong name — drop it regardless
                    # of any hint coords. (LLM hints cluster at the GPS anchor and cause
                    # fake places to appear as "0 min drive".)
                    if geo_dist <= 150:
                        poi["lat"] = geo_lat
                        poi["lon"] = geo_lon
                        poi["coords_ai_generated"] = False
                        poi["geocoded"] = True
                        if result.get("formatted_address"):
                            poi["address"] = result["formatted_address"]
                        if result.get("primary_type"):
                            poi["geocode_primary_type"] = result["primary_type"]
                        poi["distance_miles"] = geo_dist
                        poi["distance"] = f"{geo_dist:.1f} mi"
                    else:
                        # Geocoder found something, but it's far away — not a local match.
                        # Drop LLM POIs; for structured-source POIs keep existing coords.
                        if poi.get("source") == "llm" or poi.get("coords_ai_generated"):
                            print(f"[POI] Dropped AI POI: '{name}' (geocode landed {geo_dist:.0f}mi away, no local match)")
                            continue
                        # Non-LLM POI with existing coords — keep as-is
                        geocoded.append(poi)
                        continue
                else:
                    # Geocoding failed — drop the POI entirely.
                    # We do NOT fall back to LLM hint coords: LLMs routinely place hints
                    # right at the GPS anchor, making fake restaurants appear "1 min away".
                    # If Google Places can't find it, the place almost certainly doesn't exist.
                    print(f"[POI] Dropped unverifiable AI POI: '{name}' (geocoding found nothing)")
                    continue

                geocoded.append(poi)

            except Exception:
                # On geocode error, only keep the POI if it already had real coordinates
                # (e.g. came from OSM/Foursquare). Drop LLM-sourced POIs — their hint
                # coords are unreliable and land right at the GPS anchor.
                if poi.get("source") == "llm" or poi.get("coords_ai_generated"):
                    print(f"[POI] Dropped LLM POI on geocode error: '{name}'")
                    continue
                elif not poi.get("lat"):
                    continue
                else:
                    geocoded.append(poi)
        
        return geocoded
    
    # Google Places primary_type values that are clearly NOT food-service businesses.
    # When the geocoder confirms one of these, the OSM tag was misleading (e.g. a deli
    # counter inside a grocery store tagged amenity=fast_food).
    _NON_RESTAURANT_TYPES = {
        "grocery_store", "supermarket", "convenience_store", "food_store",
        "home_improvement_store", "hardware_store", "department_store",
        "shopping_mall", "warehouse_store", "wholesale_store",
        "park", "national_park", "state_park", "campground",
        "movie_theater", "theater", "performing_arts_theater",
        "stadium", "arena", "sports_complex",
        "gas_station", "car_dealer", "car_repair",
    }

    # Foursquare category name keywords that indicate a non-restaurant.
    # Used as a secondary filter when Foursquare returns places tagged under
    # a broad category (e.g. "Food & Dining") that includes non-food venues.
    _NON_RESTAURANT_FSQ_KEYWORDS = {
        "grocery", "supermarket", "food & drug", "warehouse", "wholesale",
        "hardware", "home improvement", "department store", "convenience store",
        "park", "trail", "hiking", "amphitheater", "amphitheatre",
        "movie theater", "cinema", "theater", "theatre",
        "stadium", "arena", "gas station",
    }

    def _filter_by_geocode_type(self, pois: List[Dict], category: str) -> List[Dict]:
        """Drop POIs where Google Places or Foursquare confirmed the wrong type.

        Only applied to categories where we know the signal is useful.
        Currently: restaurant — drops grocery stores, hardware stores, parks, etc.
        """
        if category != "restaurant":
            return pois

        kept = []
        for poi in pois:
            name = poi.get("name", "")

            # Check Google Places primary_type
            ptype = poi.get("geocode_primary_type", "")
            if ptype and ptype in self._NON_RESTAURANT_TYPES:
                print(f"[POI] Dropped '{name}': Google Places type='{ptype}' is not a restaurant")
                continue

            # Check Foursquare category names for obvious mismatches
            fsq_cats = [c.lower() for c in poi.get("foursquare_categories", [])]
            if fsq_cats:
                for cat_name in fsq_cats:
                    if any(kw in cat_name for kw in self._NON_RESTAURANT_FSQ_KEYWORDS):
                        print(f"[POI] Dropped '{name}': Foursquare category '{cat_name}' is not a restaurant")
                        break
                else:
                    kept.append(poi)
                    continue
                continue  # was dropped above

            kept.append(poi)
        return kept

    def _enrich_pois(self, pois: List[Dict], lat: float, lon: float) -> List[Dict]:
        """Enrich POIs with ratings, reviews, etc.
        
        Steps:
        1. Try Yelp/Google Places enrichment for ratings and descriptions
        2. For POIs with short/missing descriptions, use LLM to expand
        """
        # Step 1: Use discovery providers that support enrichment (Yelp, Google)
        for provider in self._discovery_providers:
            if hasattr(provider, 'enrich'):
                for poi in pois:
                    try:
                        provider.enrich(poi, lat, lon)
                    except Exception as e:
                        say(f"places: {provider.name}, details", e, "none from it")
        
        # Step 2: LLM description expansion for POIs with short descriptions
        if self._description_llm:
            pois_needing_description = [
                p for p in pois 
                if self._needs_description_expansion(p)
            ]
            if pois_needing_description:
                print(f"[POI] Expanding descriptions for {len(pois_needing_description)} POIs via LLM")
                self._expand_descriptions_with_llm(pois_needing_description)
                expanded_count = sum(1 for p in pois_needing_description if p.get("description_source") == "ai")
                print(f"[POI] LLM expanded {expanded_count}/{len(pois_needing_description)} descriptions")

        # Drop POIs the description LLM explicitly refused to describe — the
        # "if it can't find anything, drop it" rule. POIs that merely got no
        # description from a transient error are kept (real map places worth
        # showing by name + drive time).
        refused = [p for p in pois if p.get("_llm_refused")]
        if refused:
            print(f"[POI] Dropping {len(refused)} POIs the LLM couldn't describe: "
                  f"{', '.join(p.get('name', '?') for p in refused)}")
            pois = [p for p in pois if not p.get("_llm_refused")]

        return pois
    
    def _needs_description_expansion(self, poi: Dict) -> bool:
        """Check if a POI needs LLM description expansion."""
        desc = poi.get("description", "")
        if not desc:
            return True
        # Short descriptions (single category label or one short sentence) need expansion.
        # 2-3 sentence AI descriptions are typically 150+ chars, so anything under
        # 100 chars is treated as stub text worth replacing.
        if len(desc) < 100:
            return True
        return False
    
    # LLM refusal boilerplate that must never be stored as a description.
    # Seen in production (varied phrasings): "Information regarding X is not
    # available in the provided context.", "I am sorry, but I do not have any
    # information regarding X in the provided context." — the model refuses
    # when a knowledge collection or empty search injection constrains it,
    # and the non-answer then renders verbatim on the activity tiles.
    #
    # These are substrings matched against a whitespace-collapsed lowercase
    # form of the description, chosen to be strong refusal signals a real
    # 2-3 sentence place description would never contain.
    _REFUSAL_MARKERS = (
        "provided context",       # "...in the provided context", "based on the provided context"
        "i do not have",          # "I do not have (any) information..."
        "i don't have",
        "i am sorry",
        "i'm sorry",
        "as an ai",
        "as a language model",
        "no information available",
        "cannot provide a description",
        "unable to provide",
        "i cannot provide",
        "i can't provide",
    )

    @classmethod
    def _is_refusal(cls, text: str) -> bool:
        # Collapse runs of whitespace so line-wrapped refusals still match.
        lowered = " ".join(text.lower().split())
        return any(marker in lowered for marker in cls._REFUSAL_MARKERS)

    # Prompt meta-text the model sometimes echoes into display copy — seen in
    # production: "A premier facility ... (included from the verified nearby
    # list)." Markers are phrases only prompt-talk would contain, so real
    # descriptions ("(life jackets provided)") survive.
    _META_PARENTHETICAL_RE = re.compile(
        r"\s*\((?=[^)]*(?:nearby list|verified list|verified nearby|"
        r"search results?|the provided|included from|as requested|"
        r"per the instructions|from the list above))[^)]*\)",
        re.IGNORECASE)

    # Whole sentences that talk about the pipeline instead of the place —
    # seen on the board 2026-10-23: "situated roughly 28 minutes from the
    # search center", "a stop for your road-trip album", "along your route".
    # And a last "sentence" that is only the source's name: "OpenStreetMap."
    _META_SENTENCE_RE = re.compile(
        r"search\s+cent(?:er|re)|search\s+area|from\s+the\s+search|"
        r"road.?trip\s+album|along\s+your\s+route|the\s+traveler'?s?\s+list|"
        r"this\s+list|the\s+list\s+above|(?:^|[.!?]\s)openstreetmap\W*$",
        re.IGNORECASE)
    _SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

    @classmethod
    def _strip_meta_text(cls, text: str) -> str:
        """Remove prompt-references from an LLM description: parenthetical
        asides, then any whole sentence that mentions the search/pipeline.
        May return "" when nothing but meta-text was there."""
        text = cls._META_PARENTHETICAL_RE.sub("", text or "").strip()
        if not text or not cls._META_SENTENCE_RE.search(text):
            return text
        kept = [sent for sent in cls._SENTENCE_SPLIT_RE.split(text)
                if not cls._META_SENTENCE_RE.search(sent)]
        return " ".join(k.strip() for k in kept if k.strip()).strip()

    def _expand_descriptions_with_llm(self, pois: List[Dict]) -> None:
        """Use LLM to generate descriptions for POIs with missing/short descriptions."""
        if not pois:
            return
        
        # Process in batches of 8 POIs. Batches are independent (each only
        # mutates its own POI dicts), so they run concurrently on a bounded
        # pool — the LLM server batches the streams.
        batch_size = 8
        batches = [pois[i:i + batch_size] for i in range(0, len(pois), batch_size)]
        workers = min(getattr(self, "_parallel_llm_batches", 1), len(batches))
        if workers > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=workers,
                                    thread_name_prefix="poi-desc") as pool:
                list(pool.map(self._expand_batch_with_llm, batches))
        else:
            for batch in batches:
                self._expand_batch_with_llm(batch)
    
    @staticmethod
    def _poi_facts(p: Dict) -> List[str]:
        """Structured facts to put in a POI's prompt line.

        The expander used to see a bare feature name with an empty
        description ("Tornado (place): No description") and confabulate a
        place around it (an OSM bike trail became "a local bar in Brindle").
        Whatever we actually know — OSM type/cuisine, the geocoded address
        or enclosing town, the drive distance — anchors the model instead.
        """
        facts: List[str] = []
        if p.get("address"):
            facts.append(f"address: {p['address']}")
        elif p.get("town"):
            facts.append(f"in or near {p['town']}")
        kind = p.get("osm_type")
        if not kind or kind == "unknown":
            kind = p.get("osm_tag")
        if kind:
            facts.append(f"map type: {kind}")
        if p.get("cuisine"):
            facts.append(f"cuisine: {p['cuisine']}")
        # No distance fact: "N mi from the search center" was echoed into
        # 8 of 25 board descriptions ("roughly 28 minutes from the search
        # center"). The address/town already locates the place.
        return facts

    # "in Dunmore", "near Calder City", "a short drive from Alder Bend City",
    # "in downtown Quarry City" — the phrase after a locating preposition,
    # one to three capitalised words.
    # Words carry no "." so the phrase stops at a sentence boundary
    # ("in Brindle County. It offers" must not become "Brindle County. It").
    _TOWN_REF_RE = re.compile(
        r"\b(?:in|near|outside|around|from|to)\s+(?:the\s+)?"
        r"(?:downtown\s+|historic\s+|nearby\s+|scenic\s+|rural\s+|central\s+)?"
        r"([A-Z][\w\'\u2019-]*(?:\s+[A-Z][\w\'\u2019-]*){0,2})")

    # A phrase ending in one of these names a landform, road or venue, not
    # a town — left alone (the check is only about towns).
    _TOWN_FEATURE_WORDS = frozenset({
        "county", "counties", "mountain", "mountains", "range", "canyon",
        "canyons", "valley", "park", "parks", "forest", "reservoir", "lake",
        "river", "creek", "trail", "trails", "trailhead", "street", "road",
        "avenue", "highway", "resort", "area", "wilderness", "peak", "summit",
        "region", "basin", "desert", "front", "back", "hills", "foothills",
        "ridge", "pass", "falls", "springs", "gorge", "mesa", "plateau",
        "island", "bay", "beach", "coast", "district", "neighborhood",
        "neighbourhood", "village", "center", "centre", "mall", "plaza",
        "square", "campus", "airport", "station", "junction", "preserve",
        "monument", "museum", "zoo", "garden", "gardens", "farm", "ranch",
        "loop", "drive", "lane", "boulevard", "way", "course", "club", "arena",
        "stadium", "temple", "church", "school", "university", "college",
        "hospital", "library", "market", "cafe", "grill", "restaurant",
        "brewery", "winery", "bar", "inn", "lodge", "hotel", "campground",
    })

    # Capitalised words after "in"/"to" that are not place names at all.
    _TOWN_STOP_WORDS = frozenset({
        "january", "february", "march", "april", "may", "june", "july",
        "august", "september", "october", "november", "december",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
        "sunday", "spring", "summer", "fall", "autumn", "winter",
        "north", "south", "east", "west", "northern", "southern", "eastern",
        "western", "downtown", "historic", "old", "new", "upper", "lower",
        "united", "states", "america", "american", "usa", "u.s.", "us",
        "visitors", "guests", "families", "kids", "children", "travelers",
        "travellers", "everyone", "anyone", "you", "your", "those", "all",
        "the", "a", "an", "and", "or", "of", "english", "spanish",
        "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
        "connecticut", "delaware", "florida", "georgia", "hawaii", "idaho",
        "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana",
        "maine", "maryland", "massachusetts", "michigan", "minnesota",
        "mississippi", "missouri", "montana", "nebraska", "nevada",
        "hampshire", "jersey", "mexico", "york", "carolina", "dakota", "ohio",
        "oklahoma", "oregon", "pennsylvania", "rhode", "tennessee", "texas",
        "utah", "vermont", "virginia", "washington", "wisconsin", "wyoming",
    })

    @classmethod
    def _town_candidates(cls, text: str) -> List[tuple]:
        """[(phrase, significant_words)] for each town-like reference in text."""
        out = []
        for m in cls._TOWN_REF_RE.finditer(text or ""):
            phrase = m.group(1).rstrip(".,;:!?")
            words = [w.lower().rstrip("'\u2019.,;:").removesuffix("'s").removesuffix("\u2019s")
                     for w in phrase.split()]
            words = [w for w in words if w]
            if not words or words[-1] in cls._TOWN_FEATURE_WORDS:
                continue
            if any(ch.isdigit() for ch in phrase):
                continue  # "I-93", "US-4", "SR 17"
            if re.search(r"[A-Za-z]-[a-z]", phrase):
                continue  # "Nickelodeon-themed", "family-friendly": an adjective
            significant = [w for w in words
                           if w not in cls._TOWN_STOP_WORDS and len(w) >= 3]
            if significant:
                out.append((phrase, significant))
        return out

    def _known_place_words(self, poi: Dict) -> set:
        """Words from everything that locates this POI: its address, town,
        the model's address, its own name and the sweep's region. A POI
        with coordinates but no address is reverse-geocoded once (cached by
        the geocoder) so a correct town is not rejected for lack of data."""
        parts = [poi.get("address"), poi.get("formatted_address"),
                 poi.get("llm_address"), poi.get("town"), poi.get("name")]
        if (not poi.get("address") and not poi.get("town")
                and poi.get("lat") is not None and poi.get("lon") is not None
                and self._geocoding is not None):
            try:
                town = self._geocoding.reverse_geocode(poi["lat"], poi["lon"])
                if town:
                    poi["town"] = town
                    parts.append(town)
            except Exception as e:
                print(f"[POI] reverse geocode for town check failed: {e}")
        if not poi.get("address") and not poi.get("town"):
            # Nothing better to check against than the sweep's region. When
            # we DO have an address or town the region is deliberately left
            # out: the model's favourite hallucination is to put an unknown
            # place in the sweep town ("Tornado ... a local bar in Brindle").
            parts.append(self._location_context)
        text = " ".join(str(x) for x in parts if x).lower()
        return {w.rstrip("'\u2019.,;:").removesuffix("'s")
                for w in re.findall(r"[a-z][\w\'\u2019.-]*", text)}

    def _foreign_town(self, description: str, poi: Dict) -> Optional[str]:
        """The first town the description names that nothing we know about
        the POI mentions — None if every named town checks out.

        Lenient on purpose: a candidate passes if *any* of its significant
        words appears in the POI's address/town/name/region, so "Alder Bend
        City" passes against "Alder Bend County" and "Quarry City" against a
        Quarry City address; "in Dunmore" against a Quarry City address fails.
        """
        candidates = self._town_candidates(description)
        if not candidates:
            return None
        known = self._known_place_words(poi)
        for phrase, words in candidates:
            if any(w in known for w in words):
                continue
            if self._names_its_park(phrase, poi):
                continue
            if self._town_is_nearby(phrase, poi):
                continue
            return phrase
        return None

    @staticmethod
    def _names_its_park(phrase: str, poi: Dict) -> bool:
        """Does the phrase name the Disney park this POI is in?

        A place in a park has the address of the city around it, so "in
        Disney's Animal Kingdom" looked like a foreign town and cost correct
        descriptions. The whole park name has to match: "Magic Kingdom" for a
        place in Animal Kingdom is still wrong."""
        park = park_at(poi.get("lat"), poi.get("lon"))
        text = phrase.lower()
        return bool(park) and (park.lower() in text or "disney world" in text)

    # A named town counts as "this place's town" if it lies within this
    # many miles of the POI — the harvest fair's park is 5 mi from Quarry City
    # proper, Pinwheel is 15 mi from Alder Bend City.
    TOWN_MATCH_MILES = 20

    def _town_is_nearby(self, phrase: str, poi: Dict) -> bool:
        """Second opinion for a town the address doesn't mention: geocode
        the town itself and accept it when it is within TOWN_MATCH_MILES of
        the POI. Catches rural POIs whose reverse geocode only yields a
        county ("Alden Harvest Fair Museum ... in Quarry City" at "Ridge County,
        Vermont") without letting "Fenwick Zoo ... in Marlow" (30 mi) through.
        One cached Nominatim call per flagged phrase."""
        lat, lon = poi.get("lat"), poi.get("lon")
        if lat is None or lon is None or self._geocoding is None:
            return False
        state = ""
        for src in (poi.get("town"), poi.get("address"), self._location_context):
            if src and "," in str(src):
                state = str(src).rsplit(",", 1)[-1].strip()
                if state:
                    break
        query = f"{phrase}, {state}" if state else phrase
        try:
            hit = self._geocoding.geocode(query, near_lat=lat, near_lon=lon)
        except Exception as e:
            print(f"[POI] town lookup for {phrase!r} failed: {e}")
            return False
        if not (hit and hit.get("lat") and hit.get("lon")):
            return False
        klass = str(hit.get("class") or "")
        if klass and klass not in ("place", "boundary"):
            return False  # matched a business or road, not the town
        from math import radians, sin, cos, sqrt, atan2
        dlat = radians(hit["lat"] - lat)
        dlon = radians(hit["lon"] - lon)
        a = (sin(dlat / 2) ** 2
             + cos(radians(lat)) * cos(radians(hit["lat"])) * sin(dlon / 2) ** 2)
        miles = 3959 * 2 * atan2(sqrt(a), sqrt(1 - a))
        ok = miles <= self.TOWN_MATCH_MILES
        print(f"[POI] town check: {phrase!r} is {miles:.0f} mi from "
              f"{poi.get('name', '?')} → {'accepted' if ok else 'foreign'}")
        return ok

    def _expand_batch_with_llm(self, pois: List[Dict]) -> None:
        """Expand a single batch of POIs (up to 8) with LLM descriptions."""
        if not pois:
            return

        # Build a prompt with numeric IDs to avoid name matching issues.
        # Each line carries the structured facts we have (address or town,
        # OSM type, distance) so a bare feature name is never the only thing
        # the model sees.
        def _poi_line(i, p):
            line = f"[{i}] {p.get('name', 'Unknown')} ({p.get('category', 'place')})"
            facts = self._poi_facts(p)
            if facts:
                line += "; " + "; ".join(facts)
            desc = (p.get("description") or "").strip()
            return f"{line}: {desc or 'no description yet'}"

        poi_list = "\n".join(_poi_line(i, p) for i, p in enumerate(pois))

        # The location context is region-only: the sweep is named after one
        # town/county but the drive radius spans several, and telling the model
        # the places are "in <location>" mislabels them ("in Brindle" for a Quarry
        # City restaurant).
        location_clause = ""
        if self._location_context:
            location_clause = (f"\nThe search area is centered near "
                               f"{self._location_context} but spans several "
                               f"towns. Only name a place's town or city if "
                               f"its entry or the search results say so — "
                               f"never assume it is in {self._location_context}.")

        # Instructions + POI list go in the SYSTEM prompt: the description-expander
        # chain may have web_search enabled, and with server-side query generation
        # disabled OpenWebUI sends the *user* message to the search engine
        # verbatim — so the user turn must be a short, clean search query.
        system_prompt = f"""You are writing descriptions for a family road-trip dashboard.
Generate 2-3 sentence descriptions for these places.{location_clause}
Focus on what makes each place interesting or useful for a traveler.
Each entry lists the facts we know about the place (map type, address or town). Use the provided web search results for current information when they mention a place; otherwise describe it from what you know. Do not invent amenities or details.
If you do not recognize a place with confidence, describe only what its map type and listed facts imply — do not name a town, city, landmark, or specific amenities that are not in its entry. If even that would be guesswork, return an empty string "" for that id and we will keep what we have.
Each description is shown to travelers word-for-word. Write only the description itself — never mention these instructions, the list, the search results, or how a place was selected.

Places to describe:
{poi_list}

Return a JSON object using the numeric IDs as keys (as strings) and descriptions as values.
Example: {{"0": "A charming local spot known for...", "1": "Popular destination featuring...", "2": ""}}"""

        # Clean user turn = the literal web search query.
        if self._location_context:
            search_query = f"things to do and attractions near {self._location_context}"
        else:
            search_query = f"{pois[0].get('name', '')} attractions and things to do"

        try:
            response = self._description_llm.complete_json(search_query, system=system_prompt)
            if not (response and isinstance(response, dict)):
                # Ungrounded calls occasionally come back refusal-shaped
                # ("No.", "[]", a sentence) — a transient wobble, not a format
                # problem. One retry recovers it; don't lose the whole batch.
                # Unless the provider's breaker is open: then the retry would
                # be an instant None as well.
                if llm_available(self._description_llm):
                    print(f"[POI] Batch: LLM returned {type(response).__name__} "
                          f"({str(response)[:60]!r}) — retrying once")
                    response = self._description_llm.complete_json(
                        search_query, system=system_prompt)
                else:
                    print(f"[POI] Batch: LLM returned {type(response).__name__} "
                          f"and the endpoint is marked down — skipping retry")
            if response and isinstance(response, dict):
                # Build name lookup for fallback matching
                name_lookup = {k.lower().strip(): v for k, v in response.items()
                              if isinstance(v, str) and v}

                matched = 0
                declined = 0
                for i, poi in enumerate(pois):
                    description = None

                    # Try numeric ID first (preferred). An id that is present
                    # but empty means the model had nothing reliable to say —
                    # keep the existing description, and don't fall through to
                    # name matching (a bare digit matches too many names).
                    if str(i) in response or i in response:
                        desc_by_id = response.get(str(i), response.get(i))
                        if isinstance(desc_by_id, str) and desc_by_id.strip():
                            description = desc_by_id
                        elif (poi.get("description") or "").strip():
                            declined += 1
                            continue
                        else:
                            # Nothing to keep — _fill_empty_descriptions
                            # retries this one by map type.
                            continue
                    else:
                        # Fallback: try name-based matching
                        name = poi.get("name", "").lower().strip()
                        if name in name_lookup:
                            description = name_lookup[name]
                        else:
                            # Try partial name match
                            for key, val in name_lookup.items():
                                if name in key or key in name:
                                    description = val
                                    break

                    if description:
                        # Strip web-search citation artifacts like "[1]" and
                        # any echoed prompt meta-text.
                        description = re.sub(
                            r"\s*\[\d+\]", "", description).strip()
                        description = self._strip_meta_text(description)

                    if description and self._is_refusal(description):
                        # The model refused to describe this place — a strong
                        # signal it isn't a real, worthwhile destination (e.g.
                        # a Wikipedia historical event/marker). Flag it so the
                        # pipeline drops it, rather than showing a POI we can
                        # say nothing about.
                        print(f"[POI] Refusal for {poi.get('name', '?')} — "
                              f"marking for drop")
                        poi["_llm_refused"] = True
                        description = None

                    if description:
                        # Hallucination guard: a town the description names
                        # must appear in what we know about the place. Seen
                        # live: "Heron Nature Barn ... in Dunmore" (Quarry City).
                        foreign = self._foreign_town(description, poi)
                        if foreign:
                            where = (poi.get("address") or poi.get("town")
                                     or self._location_context or "unknown")
                            print(f"[POI] Dropped description for "
                                  f"{poi.get('name', '?')}: names '{foreign}' "
                                  f"but the place is at '{where}'")
                            description = None

                    if description:
                        poi["description"] = description
                        poi["description_source"] = "ai"
                        matched += 1

                if declined:
                    print(f"[POI] Batch: {declined} declined (empty answer — "
                          f"existing description kept)")
                if matched + declined < len(pois):
                    print(f"[POI] Batch: {len(pois) - matched - declined} "
                          f"unmatched (keys: {list(response.keys())[:5]})")
            else:
                print(f"[POI] Batch: LLM returned invalid response: {type(response)}")
        except Exception as e:
            print(f"[POI] Batch: LLM expansion failed: {e}")

        self._fill_empty_descriptions(pois)

    def _fill_empty_descriptions(self, pois: List[Dict]) -> None:
        """A tile never ships blank. POIs still without a description after
        the batch (empty answer, unmatched id, failed call) get one retry
        asking only for what their map type implies; still empty → marked
        for drop. If the LLM is down, a one-line template from the facts is
        used instead so an outage doesn't wipe the board. 2026-10-23: Benny
        Marco's and MOD Pizza shipped with empty descriptions after the
        model declined and there was nothing to keep."""
        empties = [p for p in pois
                   if not (p.get("description") or "").strip()
                   and not p.get("_llm_refused")]
        if not empties:
            return
        names = ", ".join(p.get("name", "?") for p in empties)
        if self._description_llm and llm_available(self._description_llm):
            print(f"[POI] {len(empties)} POIs still blank ({names}) — retrying by map type")
            response = None
            try:
                response = self._description_llm.complete_json(
                    self._type_only_query(empties),
                    system=self._type_only_prompt(empties))
            except Exception as e:
                print(f"[POI] type-level retry failed: {e}")
            if isinstance(response, dict):
                for i, poi in enumerate(empties):
                    text = response.get(str(i), response.get(i))
                    text = text.strip() if isinstance(text, str) else ""
                    if text:
                        text = self._strip_meta_text(re.sub(r"\s*\[\d+\]", "", text))
                    if text and (self._is_refusal(text) or self._foreign_town(text, poi)):
                        text = ""
                    if text:
                        poi["description"] = text
                        poi["description_source"] = "ai"
                        print(f"[POI] type-level retry described {poi.get('name', '?')}")
                    else:
                        poi["_llm_refused"] = True
                        print(f"[POI] No description for {poi.get('name', '?')} "
                              f"after type-level retry — dropping")
                return
            print(f"[POI] type-level retry got {type(response).__name__} — using templates")
        else:
            print(f"[POI] {len(empties)} POIs still blank ({names}) and the LLM is "
                  f"unavailable — using templates")
        for poi in empties:
            poi["description"] = self._template_description(poi)
            poi["description_source"] = "template"

    def _type_only_query(self, pois: List[Dict]) -> str:
        if self._location_context:
            return f"places near {self._location_context}"
        return f"{pois[0].get('name', '')} place"

    def _type_only_prompt(self, pois: List[Dict]) -> str:
        lines = []
        for i, p in enumerate(pois):
            facts = self._poi_facts(p)
            line = f"[{i}] {p.get('name', 'Unknown')} ({p.get('category', 'place')})"
            if facts:
                line += "; " + "; ".join(facts)
            lines.append(line)
        return f"""You are writing short descriptions for a family road-trip dashboard.
For each place write one or two plain sentences describing ONLY what its map type and listed facts imply — the kind of place it is and what a family might do there.
Do not name any town, city, landmark, or specific amenity that is not in its entry. Do not mention these instructions or the list.
Every id must get a non-empty description.

Places:
{chr(10).join(lines)}

Return a JSON object using the numeric IDs as keys (as strings) and descriptions as values.
Example: {{"0": "A neighborhood pizza place with casual seating.", "1": "A public park with open lawns."}}"""

    @staticmethod
    def _template_description(poi: Dict) -> str:
        """One honest line from the facts: "Fast food in Brindle, Vermont." """
        kind = poi.get("osm_type")
        if not kind or kind == "unknown":
            kind = (poi.get("osm_tag") or "").split("=")[-1]
        kind = (kind or poi.get("category") or "place").replace("_", " ").strip()
        town = poi.get("town") or ""
        if not town and poi.get("address"):
            parts = [x.strip() for x in str(poi["address"]).split(",") if x.strip()]
            parts = [x for x in parts if not x.replace(" ", "").isdigit()
                     and x.lower() != "united states"]
            town = ", ".join(parts[-3:-1]) if len(parts) >= 3 else (parts[-1] if parts else "")
        text = kind[:1].upper() + kind[1:]
        return f"{text} in {town}." if town else f"{text}."

    def _filter_by_drive_time(self, pois: List[Dict], lat: float, lon: float,
                              max_minutes: int = None) -> List[Dict]:
        """Filter POIs by maximum drive time.

        Args:
            max_minutes: Override for the global max drive time. Uses
                         self._max_drive_minutes if not specified.
        """
        if not self._routing:
            return pois

        limit = max_minutes if max_minutes is not None else self._max_drive_minutes
        try:
            filtered = self._routing.filter_by_drive_time(
                lat, lon, pois, limit,
                fallback_speed_mph=55.0  # Highway speed fallback (OSRM may be unavailable)
            )

            # Safety guard: if routing filtered out ALL items, only fall back when
            # OSRM actually failed (none got a drive_time_minutes value). If OSRM ran
            # successfully but all spots exceeded the limit, they're genuinely too far —
            # respect the filter and return nothing rather than bypassing it.
            if not filtered and pois:
                times = self._routing.get_drive_times_batch(lat, lon, pois[:25])
                if all(t is None for t in times):
                    nearby = [p for p in pois if p.get("distance_miles", 999) <= 50]
                    if nearby:
                        print(f"[POI] WARNING: drive-time filter removed ALL {len(pois)} POIs "
                              f"(max={limit} min) — OSRM returned no times, routing service may be down; "
                              f"returning {len(nearby)} nearby POIs sorted by distance")
                        return sorted(nearby, key=lambda p: p.get("distance_miles", 999))

            # One-line summary of what the drive filter did — the 2026-10-18
            # kids collapse (18 candidates → 1) was invisible until the OSRM
            # table line was read next to the final count.
            # The routing provider returns copies of the survivors and does
            # not annotate the rest, so match by name and show the
            # straight-line distance for what it dropped.
            kept_names = {(p.get("name") or "").lower() for p in filtered}
            dropped = [p for p in pois if (p.get("name") or "").lower() not in kept_names]
            if dropped:
                def _why(p):
                    dm = p.get("distance_miles")
                    return (f"{p.get('name', '?')} ({dm:.0f} mi)" if isinstance(dm, (int, float))
                            else f"{p.get('name', '?')}")
                print(f"[POI] drive filter (max {limit} min): kept {len(filtered)} of "
                      f"{len(pois)}, dropped: {', '.join(_why(p) for p in dropped[:12])}"
                      f"{'…' if len(dropped) > 12 else ''}")

            # Add drive time info to POIs
            for poi in filtered:
                drive_min = poi.get("drive_time_minutes")
                if drive_min is not None:
                    poi["drive_time"] = drive_min
                    if poi.get("drive_time_estimated"):
                        poi["distance"] = f"~{int(drive_min)} min"
                    else:
                        poi["distance"] = f"{int(drive_min)} min drive"

            return filtered

        except Exception as e:
            say("places: drive times", e, "none is left out for being too far")
            return pois
    
    def enrich(self, poi: Dict, lat: Optional[float] = None,
               lon: Optional[float] = None) -> Dict:
        """Enrich a single POI."""
        if self._discovery_providers:
            for provider in self._discovery_providers:
                if hasattr(provider, 'enrich'):
                    provider.enrich(poi, lat, lon)
        return poi
    
    def get_reviews(self, poi: Dict, limit: int = 3) -> Optional[List[str]]:
        """Get reviews for a POI."""
        for provider in self._discovery_providers:
            if hasattr(provider, 'get_reviews'):
                reviews = provider.get_reviews(poi, limit)
                if reviews:
                    return reviews
        return None
    
    def supports_category(self, category: str) -> bool:
        """Check if category is supported."""
        return category in self._categories
