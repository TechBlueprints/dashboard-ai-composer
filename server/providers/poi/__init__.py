"""Points of interest: finding places around a position, and what is known of them.

The factory builds them from [poi] in dashboard.conf:

    [poi]
    provider = family-friendly
    sources = osm, wikipedia
"""

from .base import BasePOIProvider, POI_CATEGORIES, POIProviderChain
from .osm import OSMProvider
from .foursquare import FoursquareProvider
from .wikipedia import WikipediaProvider
from .google_places import GooglePlacesProvider
from .llm import LLMPOIProvider
from .configurable import ConfigurablePOIProvider, DEFAULT_CATEGORIES
from .family_friendly import FamilyFriendlyPOIProvider

__all__ = [
    "BasePOIProvider",
    "POI_CATEGORIES",
    "POIProviderChain",
    "OSMProvider",
    "FoursquareProvider",
    "WikipediaProvider",
    "GooglePlacesProvider",
    "LLMPOIProvider",
    "ConfigurablePOIProvider",
    "DEFAULT_CATEGORIES",
    "FamilyFriendlyPOIProvider",
]
