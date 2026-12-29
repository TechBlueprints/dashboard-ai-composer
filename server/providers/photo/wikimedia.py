"""
Wikimedia Commons Photo Provider.

Provides photos from Wikimedia Commons using geo-search and category search.
"""

import json
import re
import urllib.request
import urllib.parse
from typing import List, Dict, Optional

from ..failures import say
from ..interfaces import PhotoProvider


class WikimediaPhotoProvider(PhotoProvider):
    """Photo provider using Wikimedia Commons API.
    
    Several photos of an area, or of a word:
    1. Geo-search: photos near specified coordinates
    2. Category search: photos in location-based categories
    3. Text search
    
    One photo of a place (`search`, `search_with_source` with a position) is
    chosen by its name and by where it was taken, and there may be none.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Photos searched for by a place's name and position."
        ),
    }
    
    API_URL = "https://commons.wikimedia.org/w/api.php"
    
    # Titles to filter out (portraits, logos, etc.), as whole words: Flagstaff is a town
    NOT_A_VIEW = re.compile(r"\b(?:portrait|headshot|logo|icon|flag|coat of arms)s?\b", re.I)
    
    # How far from a place its photo may have been taken, in metres: with its
    # name in the title, and with another
    NAMED_WITHIN = 2000
    CLOSE_WITHIN = 300
    
    # Words of a name that say what a place is and not which one
    KINDS = frozenset(
        "the and park museum trail playground lake river beach farm garden gardens center centre "
        "visitor state national memorial historic historical site house hall library zoo market "
        "restaurant cafe diner store shop old new".split())
    
    def __init__(self):
        """Initialize Wikimedia provider (no API key needed)."""
        pass
    
    @property
    def name(self) -> str:
        return "wikimedia"
    
    def search(self, query: str, lat: Optional[float] = None,
               lon: Optional[float] = None,
               category: Optional[str] = None) -> Optional[str]:
        """The address of a photo of this place or text, or None."""
        found = self.search_with_source(query, lat, lon, category)
        return found["url"] if found else None
    
    def search_with_source(self, query: str, lat: Optional[float] = None,
                           lon: Optional[float] = None,
                           category: Optional[str] = None) -> Optional[Dict]:
        """The same with where it is from and its title."""
        if lat is None or lon is None:
            photos = self.search_multiple(query, limit=1)
        else:
            photos = self._of_place(query, lat, lon)
        if photos:
            return {"url": photos[0]["url"], "source": self.name, "title": photos[0].get("title")}
        return None
    
    def search_multiple(self, query: str, lat: Optional[float] = None,
                        lon: Optional[float] = None, limit: int = 10) -> List[Dict]:
        """Search for multiple photos with full metadata."""
        photos = []
        seen_urls: set = set()

        def _extend(new_photos):
            for p in new_photos:
                if p["url"] not in seen_urls:
                    photos.append(p)
                    seen_urls.add(p["url"])

        # Try geo-search first if coordinates provided
        if lat is not None and lon is not None:
            _extend(self._geo_search(lat, lon, limit * 2))

        # Try category search when query provided (cheap, but only works when a
        # matching Category:<Foo> page exists on Commons).
        if len(photos) < limit and query:
            _extend(self._category_search(query, limit - len(photos)))

        # Fall back to full-text file search. This is what makes pure-text
        # queries like "Airstream trailer" work even without a tidy category.
        if len(photos) < limit and query:
            _extend(self._text_search(query, limit - len(photos)))

        return photos[:limit]
    
    def _ask(self, **question) -> Dict:
        """What Commons answers. It refuses (403) whoever does not say a name."""
        url = f"{self.API_URL}?" + urllib.parse.urlencode({"action": "query", "format": "json", **question})
        req = urllib.request.Request(url, headers={"User-Agent": "AirstreamDashboard/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode()).get("query") or {}
    
    def _near(self, lat: float, lon: float, radius: int, limit: int) -> List[Dict]:
        """The files taken near a position, the nearest first: pageid, title, dist.
        https://commons.wikimedia.org/wiki/Commons:Search_by_location"""
        return self._ask(list="geosearch", gscoord=f"{lat}|{lon}", gsradius=radius, gslimit=min(limit, 500),
                         gsnamespace=6, gsprimary="all").get("geosearch") or []
    
    def _files(self, page_ids: List[str]) -> List[Dict]:
        """The photos among these files, in this order."""
        photos = []
        for i in range(0, len(page_ids), 50):
            batch = page_ids[i:i + 50]
            pages = self._ask(pageids="|".join(batch), prop="imageinfo", iiprop="url|size|mime",
                              iiurlwidth=1200).get("pages") or {}
            photos.extend(filter(None, (self._photo(pages[page_id]) for page_id in batch if page_id in pages)))
        return photos
    
    def _photo(self, page: Dict) -> Optional[Dict]:
        """A file as the panes want it, or None where it is no view."""
        title = page.get("title", "")
        info = (page.get("imageinfo") or [{}])[0]
        # Prefer the thumbnail for performance
        url = info.get("thumburl") or info.get("url")
        if not url or self._should_filter(title) or not info.get("mime", "").startswith("image/"):
            return None
        return {"url": url, "title": self._clean_title(title), "source": self.name,
                "width": info.get("width"), "height": info.get("height")}
    
    def _of_place(self, name: str, lat: float, lon: float) -> List[Dict]:
        """Photos of one place: those with its whole name in the title (a part of
        it may be the town's), the nearest first, then what was taken right
        there. None is better than a view of something else some miles away,
        which the nearest file often is."""
        try:
            near = self._near(lat, lon, self.NAMED_WITHIN, 50)
            which = self._words(name)
            named = [f for f in near if which and which <= self._words(f.get("title", ""))]
            close = [f for f in near if f.get("dist", 0) <= self.CLOSE_WITHIN and f not in named]
            chosen = [f for f in named + close if not self._should_filter(f.get("title", ""))][:10]
            return self._files([str(f["pageid"]) for f in chosen])
        except Exception as e:
            say("photo: wikimedia", e, "no picture from it")
            return []
    
    def _words(self, text: str) -> set:
        """The words of a name that tell a place from others of its kind."""
        return set(re.findall(r"[^\W_]{3,}", re.sub(r"['’]s\b", "", text.lower()))) - self.KINDS
    
    def _geo_search(self, lat: float, lon: float, limit: int = 50) -> List[Dict]:
        """Photos of the area: the files nearest to a position, as far as Commons looks (10 km)."""
        try:
            return self._files([str(f["pageid"]) for f in self._near(lat, lon, 10000, limit)])
        except Exception as e:
            say("photo: wikimedia", e, "no picture from it")
            return []
    
    def _category_search(self, location_name: str, limit: int = 30) -> List[Dict]:
        """Search for photos in location category."""
        cat_name = location_name.split(",")[0].replace(" ", "_")
        try:
            pages = self._ask(generator="categorymembers", gcmtitle=f"Category:{cat_name}", gcmtype="file",
                              gcmlimit=limit, prop="imageinfo", iiprop="url|size|mime", iiurlwidth=1200).get("pages")
            return [photo for photo in map(self._photo, (pages or {}).values()) if photo]
        except Exception as e:
            say("photo: wikimedia", e, "no picture from it")
            return []
    
    def _text_search(self, query: str, limit: int = 20) -> List[Dict]:
        """Full-text search across File: namespace using list=search.

        Used as a fallback when geo + category don't return enough results
        (e.g. pure-text queries like "Airstream trailer" where no matching
        Category page exists). Returns up to `limit` photos.
        """
        if not query:
            return []
        try:
            hits = self._ask(list="search", srsearch=query, srnamespace=6, srlimit=min(limit * 2, 50)).get("search") or []
            return self._files([str(h["pageid"]) for h in hits if h.get("pageid")])[:limit]
        except Exception as e:
            say("photo: wikimedia", e, "no picture from it")
            return []

    def _should_filter(self, title: str) -> bool:
        """Check if photo should be filtered based on title."""
        return bool(self.NOT_A_VIEW.search(title))
    
    def _clean_title(self, title: str) -> str:
        """Clean up file title for display."""
        # Remove "File:" prefix and extension
        title = title.replace("File:", "")
        if "." in title:
            title = title.rsplit(".", 1)[0]
        return title
