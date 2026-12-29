"""
OpenStreetMap POI Provider.

Uses the Overpass API to search for points of interest.
"""

import time
import urllib.parse
from typing import List, Dict

from ..overpass import query as overpass_query
from .base import BasePOIProvider
from .place_match import is_enclosure_tags


# OSM tag signatures of things that are NOT destinations — roadside plaques,
# markers, milestones, survey benchmarks, info boards. These get swept into
# "museum"/"unique" by broad historic/attraction filters but make terrible
# tiles; drop them regardless of category.
_MARKER_HISTORIC = frozenset({
    "memorial", "milestone", "boundary_stone", "marker", "cairn",
    "wayside_cross", "wayside_shrine",
})
# A memorial that IS substantial (a statue/sculpture/obelisk) is fine; only
# the plaque/stone/marker sub-types are markers.
_MARKER_MEMORIAL_SUBTYPE = frozenset({
    "plaque", "plate", "stone", "marker", "bench", "stele", "ghat",
})


# Tag keys worth carrying on the POI (as "k=v;k=v") for the family filter's
# tag blocklist and the pipeline's containment step. Curated on purpose:
# landuse/religion/building are left out so a landmark isn't judged by the
# ground it stands on.
_CARRIED_TAG_KEYS = ("amenity", "tourism", "leisure", "historic", "shop",
                     "zoo", "attraction", "artwork_type", "playground")


def _carried_tags(tags: dict) -> str:
    return ";".join(f"{k}={tags[k]}" for k in _CARRIED_TAG_KEYS if tags.get(k))


def _is_marker(tags: dict) -> bool:
    """True if the OSM feature is a plaque/marker/benchmark, not a place."""
    if tags.get("tourism") == "information":
        return True
    if tags.get("information"):  # information=board|map|guidepost|...
        return True
    if tags.get("man_made") in ("survey_point", "benchmark", "cairn"):
        return True
    historic = tags.get("historic", "")
    if historic in _MARKER_HISTORIC:
        # memorial is only a marker when its subtype is a plaque/stone, or
        # it has no distinguishing subtype at all
        if historic == "memorial":
            subtype = tags.get("memorial", "")
            return (not subtype) or subtype in _MARKER_MEMORIAL_SUBTYPE
        return True
    return False


class OSMProvider(BasePOIProvider):
    """OpenStreetMap POI provider via Overpass API.

    Free, comprehensive, global coverage.
    POIs have exact coordinates but limited metadata.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Places from the map's own tags within a radius."
        ),
    }

    def __init__(self):
        pass

    @property
    def name(self) -> str:
        return "osm"

    def supports_category(self, category: str) -> bool:
        """OSM supports any category that has osm_tags defined."""
        config = self.get_category_config(category)
        return bool(config.get("osm_tags"))

    def search(self, lat: float, lon: float, category: str,
               radius_meters: int = 40000, limit: int = 20) -> List[Dict]:
        """Search for POIs using Overpass API with expanding radius."""
        category_config = self.get_category_config(category)
        osm_tags = category_config.get("osm_tags", [])

        if not osm_tags:
            print(f"[osm:{category}] no osm_tags configured; skipping", flush=True)
            return []

        all_pois = []
        seen_names = set()
        max_radius_miles = max(1, round(radius_meters / 1609.34))
        log_prefix = f"osm:{category}"

        for radius_miles in [*range(5, max_radius_miles, 5), max_radius_miles]:
            if len(all_pois) >= limit:
                break

            radius_m = int(radius_miles * 1609.34)
            tag_queries = []
            for tag in osm_tags:
                if "~" in tag:
                    key, values = tag.split("~", 1)
                    tag_filter = f'"{key}"~"{values}"'
                else:
                    tag_filter = f'"{tag}"'
                tag_queries.append(f'node[{tag_filter}](around:{radius_m},{lat},{lon});')
                tag_queries.append(f'way[{tag_filter}](around:{radius_m},{lat},{lon});')

            query = f"""
            [out:json][timeout:60];
            (
              {chr(10).join(tag_queries)}
            );
            out center tags 100;
            """

            t0 = time.time()
            result = overpass_query(
                query,
                timeout=60,
                user_agent="AirstreamDashboard/1.0 (poi search)",
                log_prefix=log_prefix,
            )
            if result is None:
                continue

            elapsed = time.time() - t0
            n_elements = len(result.get("elements", []))
            print(
                f"[{log_prefix}] r={radius_miles}mi: HTTP 200 in {elapsed:.1f}s "
                f"({n_elements} raw elements)",
                flush=True,
            )

            added_this_pass = 0
            skipped_enclosures = []
            for element in result.get("elements", []):
                tags = element.get("tags", {})
                name = tags.get("name", "")

                if not name or len(name) < 3:
                    continue

                name_key = name.lower().strip()
                if name_key in seen_names:
                    continue
                seen_names.add(name_key)

                # Skip roadside markers/plaques/benchmarks — not destinations.
                if _is_marker(tags):
                    continue

                # Skip zoo exhibits ("Grizzly Bear", "Amur Leopard" inside
                # Fenwick Zoo were separate tiles 2026-11-17): the zoo is the
                # destination, its enclosures are not.
                if is_enclosure_tags(tags):
                    skipped_enclosures.append(name)
                    continue

                if element.get("type") == "way":
                    poi_lat = element.get("center", {}).get("lat")
                    poi_lon = element.get("center", {}).get("lon")
                else:
                    poi_lat = element.get("lat")
                    poi_lon = element.get("lon")

                if not poi_lat or not poi_lon:
                    continue

                # Reference URL: prefer the place's own website, else a
                # linked Wikipedia article (tag form "en:Article Title").
                website = tags.get("website", "") or tags.get("contact:website", "")
                wiki_tag = tags.get("wikipedia", "")
                source_url = website
                if not source_url and wiki_tag and ":" in wiki_tag:
                    lang, _, article = wiki_tag.partition(":")
                    source_url = (f"https://{lang}.wikipedia.org/wiki/"
                                  + article.replace(" ", "_"))

                # Direct photo straight from OSM tags, when present:
                #  - image: a direct URL to a photo of the feature
                #  - wikimedia_commons: a Commons file ("File:Foo.jpg"),
                #    resolved to its image via Special:FilePath (a redirect
                #    to the actual bytes — no API call needed)
                ref_photo = ""
                ref_photo_source = ""
                image_tag = tags.get("image", "")
                commons = tags.get("wikimedia_commons", "")
                if image_tag.startswith("http"):
                    ref_photo = image_tag
                    ref_photo_source = "osm"
                elif commons.startswith("File:"):
                    fname = commons[len("File:"):].replace(" ", "_")
                    ref_photo = ("https://commons.wikimedia.org/wiki/"
                                 f"Special:FilePath/{urllib.parse.quote(fname)}"
                                 "?width=1000")
                    ref_photo_source = "wikimedia"

                extra = {}
                if ref_photo:
                    extra["reference_photo_url"] = ref_photo
                    extra["reference_photo_source"] = ref_photo_source

                poi = self._make_poi(
                    name=name,
                    lat=poi_lat,
                    lon=poi_lon,
                    category=category,
                    center_lat=lat,
                    center_lon=lon,
                    description_ai_generated=True,
                    osm_type=tags.get("amenity") or tags.get("tourism") or tags.get("leisure") or "unknown",
                    cuisine=tags.get("cuisine", ""),
                    website=website,
                    source_url=source_url,
                    wikipedia_tag=wiki_tag,
                    tags=_carried_tags(tags),
                    **extra,
                )
                all_pois.append(poi)
                added_this_pass += 1

            if skipped_enclosures:
                print(f"[{log_prefix}] skipped {len(skipped_enclosures)} zoo "
                      f"enclosures: {', '.join(skipped_enclosures[:10])}"
                      f"{'…' if len(skipped_enclosures) > 10 else ''}", flush=True)

            print(
                f"[{log_prefix}] r={radius_miles}mi: kept {added_this_pass} new POIs "
                f"(total {len(all_pois)})",
                flush=True,
            )

            if len(all_pois) >= limit:
                break

        all_pois.sort(key=lambda x: x.get("distance_miles", 999))
        return all_pois[:limit]
