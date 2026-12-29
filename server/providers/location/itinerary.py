"""
Itinerary Location Provider.

Where we stay tonight, from the trip itinerary file. For a trip with a router
that has no GPS: the location follows the hotels, and once the trip is over it
returns None and the next source in the chain takes over.
"""

from typing import Dict, Optional

from ..itinerary import get_itinerary
from .base import BaseLocationProvider


class ItineraryLocationProvider(BaseLocationProvider):
    """The hotel, not the day's park: that is where the box is."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Tonight's lodging, read from the trip file."
        ),
    }

    def __init__(self, itinerary_file: Optional[str] = None):
        self._itinerary = get_itinerary(itinerary_file)

    @property
    def name(self) -> str:
        return "itinerary"

    @property
    def priority(self) -> int:
        return 50

    def get_location(self) -> Optional[Dict]:
        hotel = self._itinerary.hotel() if self._itinerary else None
        if not hotel or not hotel.get("lat") or not hotel.get("lon"):
            return None
        return {"lat": float(hotel["lat"]), "lon": float(hotel["lon"]),
                "accuracy": 0, "source": self.name, "name": hotel.get("name", "")}
