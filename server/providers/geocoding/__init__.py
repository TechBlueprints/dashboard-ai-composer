"""From a name to a position, and from a position to a name.

The factory builds them from [geocoding] in dashboard.conf. The chain asks its
sources in order until one answers:

    [geocoding]
    provider = geocoding-chain
    sources = nominatim, google-places
"""

from .base import GeocodingProviderChain
from .nominatim import NominatimProvider
from .google_places import GooglePlacesGeocodingProvider

__all__ = [
    "GeocodingProviderChain",
    "NominatimProvider",
    "GooglePlacesGeocodingProvider",
]
