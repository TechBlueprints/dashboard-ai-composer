"""
Wikipedia POI Provider.

Uses the Wikipedia GeoSearch API to find notable places with descriptions.
"""

import json
import urllib.request
from typing import Optional, List, Dict

from .base import BasePOIProvider, POI_CATEGORIES


class WikipediaProvider(BasePOIProvider):
    """Wikipedia GeoSearch POI provider.
    
    Finds geotagged Wikipedia articles near a location.
    Excellent for notable landmarks, historic sites, natural features.
    Includes article descriptions.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Encyclopedia articles about places within a radius."
        ),
    }
    
    API_URL = "https://en.wikipedia.org/w/api.php"
    USER_AGENT = "AirstreamDashboard/1.0 (camping activity finder)"
    
    def __init__(self):
        """Initialize Wikipedia provider."""
        pass
    
    @property
    def name(self) -> str:
        return "wikipedia"
    
    def supports_category(self, category: str) -> bool:
        """Only a kind of place that says "wikipedia": True in POI_CATEGORIES. None
        does so far: of the articles near a place, a third are of towns, schools
        and offices, and nothing here tells those from a sight."""
        config = self.get_category_config(category)
        return bool(config.get("wikipedia"))
    
    def search(self, lat: float, lon: float, category: str,
               radius_meters: int = 40000, limit: int = 20) -> List[Dict]:
        """Search for geotagged Wikipedia articles, close by first."""
        if not self.supports_category(category):
            return []
        
        all_pois = []
        seen_titles = set()
        
        # The site searches 10 km around at most
        widest = min(int(radius_meters), 10000)
        for radius_m in sorted({min(4800, widest), widest}):
            if len(all_pois) >= limit:
                break
            
            pois = self._search_radius(lat, lon, category, radius_m, limit * 2)
            
            for poi in pois:
                title = poi.get("name", "").lower()
                if title not in seen_titles:
                    seen_titles.add(title)
                    all_pois.append(poi)
        
        # Sort by distance
        all_pois.sort(key=lambda x: x.get("distance_miles", 999))
        return all_pois[:limit]
    
    def _search_radius(self, lat: float, lon: float, category: str,
                       radius_meters: int, limit: int) -> List[Dict]:
        """Search at a specific radius."""
        # pageimages gives the article's lead photo — the real image of the
        # place, straight from the reference, far more reliable than a
        # name-based photo search.
        url = (
            f"{self.API_URL}?action=query"
            f"&generator=geosearch"
            f"&ggscoord={lat}|{lon}"
            f"&ggsradius={min(radius_meters, 10000)}"
            f"&ggslimit={min(limit, 50)}"
            f"&prop=coordinates|extracts|pageimages"
            # Each of the three comes for the first few articles only, unless all are asked for
            f"&colimit=max&exlimit=max&pilimit=max"
            f"&exintro=1&explaintext=1&exsentences=2"
            f"&piprop=thumbnail&pithumbsize=1000"
            f"&format=json"
        )
        
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", self.USER_AGENT)
            
            with urllib.request.urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read().decode())
            
            pois = []
            pages = result.get("query", {}).get("pages", {})
            
            for pageid, page in pages.items():
                title = page.get("title", "")
                if not title or len(title) < 3:
                    continue
                
                # Get coordinates from the page
                coords = page.get("coordinates", [{}])[0] if page.get("coordinates") else {}
                poi_lat = coords.get("lat")
                poi_lon = coords.get("lon")
                
                if not poi_lat or not poi_lon:
                    continue
                
                # Get the extract (article snippet)
                extract = page.get("extract", "").strip()
                if len(extract) > 200:
                    extract = extract[:197] + "..."

                # The article's own picture, at a size made for a display
                image_url = (page.get("thumbnail") or {}).get("source") or ""
                wikipedia_url = f"https://en.wikipedia.org/?curid={pageid}"

                extra = {}
                if image_url:
                    # Reference-sourced photo — used before any name search
                    extra["reference_photo_url"] = image_url
                    extra["reference_photo_source"] = "wikipedia"

                poi = self._make_poi(
                    name=title,
                    lat=poi_lat,
                    lon=poi_lon,
                    category=category,
                    center_lat=lat,
                    center_lon=lon,
                    description=extract,
                    description_ai_generated=False,  # Wikipedia has real descriptions
                    wikipedia_pageid=pageid,
                    wikipedia_url=wikipedia_url,
                    source_url=wikipedia_url,
                    **extra,
                )
                pois.append(poi)
            
            return pois

        except Exception as e:
            print(f"[wikipedia] search failed: {type(e).__name__}: {e}", flush=True)
            return []
