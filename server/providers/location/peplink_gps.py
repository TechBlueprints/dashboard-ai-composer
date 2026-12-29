"""
Peplink GPS Provider.

Gets GPS location from a Peplink router with GPS hardware.
"""

from typing import Optional, Dict

from ..hardware.peplink import PeplinkBase
from .base import BaseLocationProvider


class PeplinkGPSProvider(PeplinkBase, BaseLocationProvider):
    """Peplink router GPS provider.

    Reads GPS location from the Peplink router API.
    Inherits session management and authenticated fetching from PeplinkBase.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "The router's own GPS reading."
        ),
    }

    @property
    def name(self) -> str:
        return "peplink-gps"

    @property
    def priority(self) -> int:
        return 100  # High priority - most accurate

    def get_location(self) -> Optional[Dict]:
        """Get GPS location from Peplink router."""
        data = self._fetch_json("/api/info.location")
        if not data:
            return None

        if data.get("stat") == "ok" and "response" in data:
            if data["response"].get("gps") != False:
                loc = data["response"].get("location", {})
                if loc.get("latitude") and loc.get("longitude"):
                    return {
                        "lat": loc.get("latitude"),
                        "lon": loc.get("longitude"),
                        "accuracy": 10,  # GPS accuracy ~10m
                        "source": self.name,
                        "speed": loc.get("speed", 0),
                    }

        return None
