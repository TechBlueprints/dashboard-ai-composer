"""Where the dashboard is.

The factory builds them from [location] in dashboard.conf. The chain asks its
sources in order and passes on the first answer:

    [location]
    provider = location-chain
    sources = peplink-gps, manual, ip-geolocation
"""

from .base import BaseLocationProvider, LocationProviderChain
from .ip_geolocation import IPGeolocationProvider
from .itinerary import ItineraryLocationProvider
from .manual import ManualProvider
from .peplink_gps import PeplinkGPSProvider
from .cell_tower import CellTowerProvider

__all__ = [
    "BaseLocationProvider",
    "LocationProviderChain",
    "IPGeolocationProvider",
    "ItineraryLocationProvider",
    "ManualProvider",
    "PeplinkGPSProvider",
    "CellTowerProvider",
]
