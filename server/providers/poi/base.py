"""
Base classes and utilities for POI providers.
"""

from typing import Optional, Dict, List

from ..interfaces import POIProvider


# Category mappings for different POI providers
# Format uses osm_tags as regex patterns compatible with Overpass API
POI_CATEGORIES = {
    "restaurant": {
        "description": "Places to eat",
        "osm_tags": ["amenity~restaurant|cafe|fast_food|bar|pub|food_court"],
        "yelp_categories": "restaurants,bars,cafes",
        "foursquare_categories": "4d4b7105d754a06374d81259",
    },
    "outdoor": {
        "description": "Parks, trails, scenic areas",
        "osm_tags": ["leisure~park|nature_reserve|garden", "natural~peak|water|beach|cave_entrance", "tourism~viewpoint"],
        "yelp_categories": None,  # Yelp not good for natural features
        "foursquare_categories": "4d4b7105d754a06377d81259",
    },
    "museum": {
        "description": "Museums, landmarks, cultural sites",
        # 'tourism=attraction' dropped: it's a catch-all that returns chains
        # and roadside markers. Bare 'historic' dropped for the same reason —
        # it matched historic=marker/milestone/monument/memorial (roadside
        # plaques, survey stones), which the user flagged as bad museum tiles.
        # Narrowed to substantial visitable sites; _is_marker() in osm.py is a
        # second safety net for any plaque/benchmark that slips through.
        "osm_tags": ["tourism~museum|zoo|theme_park|aquarium|gallery",
                     "historic~fort|castle|ruins|archaeological_site|ship|locomotive|aircraft|mine|heritage"],
        "yelp_categories": "museums,zoos,aquariums",
        "foursquare_categories": "4d4b7104d754a06370d81259",
    },
    "kids": {
        "description": "Family-friendly activities",
        "osm_tags": ["leisure~playground|water_park|miniature_golf|amusement_arcade", "tourism~zoo|aquarium|theme_park"],
        "yelp_categories": "kids_activities,playgrounds,amusementparks,trampoline,arcades",
        "foursquare_categories": "4d4b7105d754a06377d81259",
    },
    "unique": {
        "description": "Local hidden gems",
        "osm_tags": ["tourism~artwork|attraction", "amenity~arts_centre|community_centre"],
        "yelp_categories": None,  # Unique spots often not on Yelp
        "foursquare_categories": "4d4b7104d754a06370d81259",
    },
}


class BasePOIProvider(POIProvider):
    """Base class with common functionality for POI providers."""
    
    def get_category_config(self, category: str) -> Dict:
        """Get POI category configuration.
        
        Args:
            category: Category name (restaurant, outdoor, museum, kids, unique)
            
        Returns:
            Dict with OSM/Yelp/Foursquare mappings for the category
        """
        return POI_CATEGORIES.get(category, {})
    
    def _make_poi(self, name: str, lat: float, lon: float, category: str,
                  center_lat: float, center_lon: float, **kwargs) -> Dict:
        """Create a standardized POI dictionary.
        
        Args:
            name: POI name
            lat: Latitude
            lon: Longitude
            category: Category name
            center_lat: Search center latitude (for distance calculation)
            center_lon: Search center longitude
            **kwargs: Additional POI fields (stars, review_count, etc.)
            
        Returns:
            Standardized POI dictionary with distance_miles calculated
        """
        poi = {
            "name": name,
            "lat": lat,
            "lon": lon,
            "category": category,
        }
        poi.update(kwargs)
        return self._add_distance(poi, center_lat, center_lon)
    
    def _calculate_distance(self, lat1: float, lon1: float, 
                           lat2: float, lon2: float) -> float:
        """Calculate distance in miles between two coordinates (Haversine)."""
        from math import radians, sin, cos, sqrt, atan2
        
        R = 3959  # Earth radius in miles
        
        lat1, lon1, lat2, lon2 = map(radians, [lat1, lon1, lat2, lon2])
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        
        a = sin(dlat/2)**2 + cos(lat1) * cos(lat2) * sin(dlon/2)**2
        c = 2 * atan2(sqrt(a), sqrt(1-a))
        
        return R * c
    
    def _add_distance(self, poi: Dict, origin_lat: float, origin_lon: float) -> Dict:
        """Add distance_miles to a POI dict."""
        if "lat" in poi and "lon" in poi:
            poi["distance_miles"] = self._calculate_distance(
                origin_lat, origin_lon, poi["lat"], poi["lon"]
            )
        return poi


class POIProviderChain(POIProvider):
    """POI provider chain that implements POIProvider interface.
    
    Reads config to determine which providers to use.
    Aggregates results from all providers with deduplication.
    
    Config:
        [poi]
        sources = osm, wikipedia
    
    Usage:
        chain = POIProviderChain(config, secrets)
        pois = chain.search(lat, lon, "restaurant", limit=30)
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It gathers places from its sources and merges them by name and position. "
            "A source may need a model: see its own label."
        ),
    }
    
    def __init__(self, config, secrets, dedupe_radius_miles: float = 0.1):
        """Initialize the chain from config.
        
        Args:
            config: ConfigProvider for settings
            secrets: SecretsProvider for credentials
            dedupe_radius_miles: Consider POIs duplicates if within this distance
        """
        from ..registry import instantiate_provider, split_sources
        
        self._providers: List[POIProvider] = []
        self._provider_names: List[str] = []
        self._dedupe_radius = dedupe_radius_miles
        self._config = config
        self._secrets = secrets
        
        # Read sources from config
        sources = config.get("poi.sources", "osm")
        
        for source in split_sources(sources):
            # LLM provider needs special handling - inject LLM and geocoding providers
            if source == "llm":
                provider = self._create_llm_provider(secrets, config)
            else:
                provider = instantiate_provider("poi", source, secrets, config)
            
            if provider:
                self._providers.append(provider)
                self._provider_names.append(source)
    
    @property
    def name(self) -> str:
        return f"chain({','.join(self._provider_names)})"
    
    def search(self, lat: float, lon: float, category: str,
               radius_meters: int = 40000, limit: int = 20) -> List[Dict]:
        """Search all providers and aggregate results."""
        all_pois = []
        seen_names = set()
        
        # Query each provider
        for provider in self._providers:
            if not provider.supports_category(category):
                continue
            
            try:
                pois = provider.search(lat, lon, category, radius_meters, limit)

                for poi in pois:
                    # Deduplicate by normalized name
                    name_key = self._normalize_name(poi.get("name", ""))
                    if name_key and name_key not in seen_names:
                        # Also check location proximity to existing POIs
                        if not self._is_duplicate_location(poi, all_pois):
                            seen_names.add(name_key)
                            all_pois.append(poi)
            except Exception as e:
                print(f"[poi-chain] {getattr(provider, 'name', type(provider).__name__)}."
                      f"search({category!r}) raised {type(e).__name__}: {e}; "
                      f"trying next", flush=True)
                continue
        
        # Sort by distance and limit
        all_pois.sort(key=lambda p: p.get("distance_miles", 999))
        return all_pois[:limit]
    
    def _normalize_name(self, name: str) -> str:
        """Normalize POI name for deduplication."""
        if not name:
            return ""
        name = name.lower().strip()
        for suffix in [" inc", " llc", " restaurant", " cafe", " coffee"]:
            if name.endswith(suffix):
                name = name[:-len(suffix)]
        return "".join(c for c in name if c.isalnum() or c.isspace())
    
    def _is_duplicate_location(self, poi: Dict, existing: List[Dict]) -> bool:
        """Check if POI is too close to an existing one."""
        if "lat" not in poi or "lon" not in poi:
            return False
        
        from math import radians, sin, cos, sqrt, atan2
        R = 3959
        
        poi_lat = radians(poi["lat"])
        poi_lon = radians(poi["lon"])
        
        for existing_poi in existing:
            if "lat" not in existing_poi or "lon" not in existing_poi:
                continue
            
            ex_lat = radians(existing_poi["lat"])
            ex_lon = radians(existing_poi["lon"])
            
            dlat = ex_lat - poi_lat
            dlon = ex_lon - poi_lon
            
            a = sin(dlat/2)**2 + cos(poi_lat) * cos(ex_lat) * sin(dlon/2)**2
            c = 2 * atan2(sqrt(a), sqrt(1-a))
            distance = R * c
            
            if distance < self._dedupe_radius:
                return True
        
        return False
    
    def supports_category(self, category: str) -> bool:
        """Check if any provider supports the category."""
        return any(p.supports_category(category) for p in self._providers)
    
    def enrich(self, poi: Dict, lat: Optional[float] = None,
               lon: Optional[float] = None) -> Dict:
        """Try to enrich a POI using available providers.
        
        Tries each provider that supports enrichment until one succeeds
        in adding new data.
        """
        initial_keys = set(poi.keys())
        
        for provider in self._providers:
            try:
                provider.enrich(poi, lat, lon)
                # If we added new keys, consider enrichment successful
                if set(poi.keys()) - initial_keys:
                    break
            except Exception as e:
                print(f"[poi-chain] {getattr(provider, 'name', type(provider).__name__)}."
                      f"enrich({poi.get('name','?')!r}) raised "
                      f"{type(e).__name__}: {e}; trying next", flush=True)
                continue

        return poi
    
    def get_reviews(self, poi: Dict, limit: int = 3) -> Optional[List[str]]:
        """Get reviews for a POI using the appropriate provider.
        
        Uses provider-specific IDs (yelp_id, google_place_id) to fetch reviews.
        """
        # Try Yelp reviews first if we have a yelp_id
        if poi.get("yelp_id"):
            for provider in self._providers:
                if provider.name == "yelp":
                    reviews = provider.get_reviews(poi["yelp_id"], limit)
                    if reviews:
                        return reviews
        
        # Try Google Places reviews if we have a google_place_id
        if poi.get("google_place_id"):
            for provider in self._providers:
                if provider.name == "google-places":
                    reviews = provider.get_reviews(poi["google_place_id"], limit)
                    if reviews:
                        return reviews
        
        return None
