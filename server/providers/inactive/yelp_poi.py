"""
Yelp POI Provider.

Uses the Yelp Fusion API for business discovery.
"""

import json
import urllib.request
from typing import Optional, List, Dict

from .base import BasePOIProvider, POI_CATEGORIES


class YelpProvider(BasePOIProvider):
    """Yelp Fusion API POI provider.
    
    Excellent for restaurants, services, and reviewed businesses.
    Includes ratings, reviews, and photos.
    """
    
    API_URL = "https://api.yelp.com/v3/businesses/search"
    
    def __init__(self, api_key: Optional[str] = None):
        """Initialize Yelp provider.
        
        Args:
            api_key: Yelp Fusion API key
        """
        self.api_key = api_key
    
    @property
    def name(self) -> str:
        return "yelp"
    
    def supports_category(self, category: str) -> bool:
        """Yelp only supports categories with yelp_categories mapping."""
        if not self.api_key:
            return False
        config = self.get_category_config(category)
        return bool(config.get("yelp_categories"))
    
    def search(self, lat: float, lon: float, category: str,
               radius_meters: int = 40000, limit: int = 20) -> List[Dict]:
        """Search for businesses using Yelp Fusion API."""
        if not self.api_key:
            return []
        
        category_config = self.get_category_config(category)
        yelp_categories = category_config.get("yelp_categories", "")
        
        if not yelp_categories:
            return []
        
        try:
            # Yelp max radius is 40000 meters
            radius = min(radius_meters, 40000)
            
            url = (
                f"{self.API_URL}"
                f"?latitude={lat}&longitude={lon}"
                f"&radius={radius}"
                f"&categories={yelp_categories}"
                f"&limit={min(limit, 50)}"
                f"&sort_by=distance"
            )
            
            req = urllib.request.Request(url, headers={
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "application/json"
            })
            
            with urllib.request.urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read().decode())
            
            pois = []
            for biz in result.get("businesses", []):
                coords = biz.get("coordinates", {})
                if not coords.get("latitude") or not coords.get("longitude"):
                    continue
                
                # Extract categories as readable string
                yelp_cats = ", ".join([c.get("title", "") for c in biz.get("categories", [])])
                
                poi = self._make_poi(
                    name=biz.get("name", ""),
                    lat=coords["latitude"],
                    lon=coords["longitude"],
                    category=category,
                    center_lat=lat,
                    center_lon=lon,
                    stars=biz.get("rating"),
                    review_count=biz.get("review_count", 0),
                    price_level=len(biz.get("price", "")) if biz.get("price") else None,
                    yelp_id=biz.get("id"),
                    yelp_image_url=biz.get("image_url"),
                    yelp_categories=yelp_cats,
                    description=yelp_cats,
                    phone=biz.get("display_phone", ""),
                    address=", ".join(biz.get("location", {}).get("display_address", [])),
                )
                pois.append(poi)
            
            return pois

        except Exception as e:
            print(f"[yelp] search failed: {type(e).__name__}: {e}", flush=True)
            return []

    # Yelp category aliases that are valid for each POI category
    CATEGORY_VALIDATION = {
        "restaurant": {
            "restaurants", "food", "bars", "cafes", "coffee", "bakeries", 
            "breakfast", "brunch", "lunch", "dinner", "pizza", "burgers",
            "mexican", "italian", "chinese", "japanese", "thai", "indian",
            "american", "seafood", "steakhouses", "vegetarian", "vegan",
            "desserts", "icecream", "juicebars", "tea", "delis", "sandwiches",
            "bbq", "sushi", "ramen", "pho", "tacos", "burritos", "wings",
            "chicken", "hotdogs", "diners", "fastfood", "foodtrucks",
        },
        "kids": {
            "amusementparks", "arcades", "aquariums", "zoos", "playgrounds",
            "kids_activities", "trampoline", "bowling", "miniature_golf",
            "laser_tag", "museums", "childrensmuseums",
        },
        "museum": {
            "museums", "artmuseums", "galleries", "landmarks", "historicalsites",
            "tours", "culturalcenter",
        },
    }
    
    def _is_category_match(self, yelp_categories: List[Dict], poi_category: str) -> bool:
        """Check if Yelp business categories match the expected POI category.
        
        Returns True if at least one Yelp category alias matches what we expect
        for the POI category type.
        """
        valid_aliases = self.CATEGORY_VALIDATION.get(poi_category, set())
        if not valid_aliases:
            # No validation rules for this category - allow anything
            return True
        
        for cat in yelp_categories:
            alias = cat.get("alias", "").lower()
            # Check if any part of the alias matches our valid set
            if alias in valid_aliases:
                return True
            # Also check parent categories (e.g., "tradamerican" contains "american")
            for valid in valid_aliases:
                if valid in alias or alias in valid:
                    return True
        
        return False
    
    def enrich(self, poi: Dict, lat: Optional[float] = None,
               lon: Optional[float] = None) -> Dict:
        """Enrich a POI with Yelp business data.
        
        Searches Yelp by name and location, then adds ratings, reviews, photos.
        Only enriches if the Yelp business type matches the POI category.
        """
        if not self.api_key:
            return poi
        
        name = poi.get("name", "")
        if not name:
            return poi
        
        # Use POI coordinates if available, otherwise use reference
        poi_lat = poi.get("lat") or lat
        poi_lon = poi.get("lon") or lon
        
        if not poi_lat or not poi_lon:
            return poi
        
        poi_category = poi.get("category", "")
        
        try:
            import urllib.parse
            term = urllib.parse.quote(name)
            url = f"https://api.yelp.com/v3/businesses/search?term={term}&latitude={poi_lat}&longitude={poi_lon}&limit=1"
            
            req = urllib.request.Request(url, headers={
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "application/json"
            })
            
            with urllib.request.urlopen(req, timeout=5) as resp:
                result = json.loads(resp.read().decode())
            
            businesses = result.get("businesses", [])
            if not businesses:
                return poi
            
            biz = businesses[0]
            
            # Only use if name is a reasonable match
            biz_name = biz.get("name", "").lower()
            poi_name = name.lower()
            if not (poi_name.split()[0] in biz_name or biz_name.split()[0] in poi_name):
                return poi
            
            # Validate that Yelp business type matches our POI category
            yelp_cats = biz.get("categories", [])
            if not self._is_category_match(yelp_cats, poi_category):
                # Yelp found a business but it's the wrong type (e.g., realtor instead of restaurant)
                # Don't enrich with this data - especially don't use the photo!
                return poi
            
            # Enrich with Yelp data (category validated)
            if biz.get("rating") and not poi.get("stars"):
                poi["stars"] = biz["rating"]
            if biz.get("review_count") and not poi.get("review_count"):
                poi["review_count"] = biz["review_count"]
            if biz.get("price") and not poi.get("price_level"):
                poi["price_level"] = len(biz["price"])
            if biz.get("image_url") and not poi.get("yelp_image_url"):
                poi["yelp_image_url"] = biz["image_url"]
            if biz.get("id") and not poi.get("yelp_id"):
                poi["yelp_id"] = biz["id"]
            if not poi.get("address"):
                poi["address"] = ", ".join(biz.get("location", {}).get("display_address", []))
            if not poi.get("phone") and biz.get("display_phone"):
                poi["phone"] = biz["display_phone"]
            
            # Extract categories
            if not poi.get("yelp_categories"):
                yelp_cat_str = ", ".join([c.get("title", "") for c in yelp_cats])
                if yelp_cat_str:
                    poi["yelp_categories"] = yelp_cat_str
            
            return poi

        except Exception as e:
            print(f"[yelp] enrich failed for {poi.get('name','?')!r}: "
                  f"{type(e).__name__}: {e}", flush=True)
            return poi
    
    def get_reviews(self, yelp_id: str, limit: int = 3) -> Optional[List[str]]:
        """Fetch reviews for a Yelp business."""
        if not self.api_key or not yelp_id:
            return None
        
        try:
            url = f"https://api.yelp.com/v3/businesses/{yelp_id}/reviews?limit={limit}"
            req = urllib.request.Request(url, headers={
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "application/json"
            })
            
            with urllib.request.urlopen(req, timeout=5) as resp:
                result = json.loads(resp.read().decode())
            
            reviews = []
            for review in result.get("reviews", []):
                text = review.get("text", "")
                if text:
                    reviews.append(text)
            
            return reviews if reviews else None

        except Exception as e:
            print(f"[yelp] get_reviews({yelp_id}) failed: "
                  f"{type(e).__name__}: {e}", flush=True)
            return None
