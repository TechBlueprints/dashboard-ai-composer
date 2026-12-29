"""
Cell Tower Location Provider.

Gets location from cell tower triangulation via Google Geolocation API.
Requires Peplink router for cell tower info.
"""

import json
import time
import urllib.request
from typing import Optional, Dict

from ..failures import say
from ..hardware.peplink import PeplinkBase
from .base import BaseLocationProvider


class CellTowerProvider(PeplinkBase, BaseLocationProvider):
    """Cell tower geolocation provider.
    
    Uses Peplink router for cell tower info and Google Geolocation API
    for position triangulation. The session with the router is PeplinkBase's:
    this source is asked days apart, and signs in again when it has ended.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "A position looked up from the cell tower the router is on."
        ),
    }
    
    GOOGLE_GEO_URL = "https://www.googleapis.com/geolocation/v1/geolocate"
    
    #: Settings without which it is not built: the router's address and login
    #: are the deployment's, and there is no default.
    REQUIRED_SETTINGS = ("peplink_host", "peplink_username")

    #: How long an answer about one tower stands: a tower does not move, Google is paid
    #: by the question, and the position is asked for every few seconds. When no answer
    #: came, Google is asked again after a minute.
    ASK_AGAIN_SECONDS = 24 * 3600
    TRY_AGAIN_SECONDS = 60

    def __init__(self, peplink_host: str, peplink_username: str,
                 peplink_password: str = "", google_api_key: str = ""):
        """Initialize cell tower provider.
        
        Args:
            peplink_host: Peplink router IP/hostname
            peplink_username: Peplink API username
            peplink_password: Peplink API password
            google_api_key: Google Geolocation API key
        """
        super().__init__(host=peplink_host, username=peplink_username,
                         password=peplink_password)
        self.google_api_key = google_api_key
        self._asked = {}   # for each tower: when to ask again, and Google's answer
    
    @property
    def name(self) -> str:
        return "cell-tower"
    
    @property
    def priority(self) -> int:
        return 200  # Medium-high priority
    
    def _get_cell_tower_info(self) -> Optional[Dict]:
        """The tower the router's cellular connection is on."""
        wan_data = self._fetch_json("/api/status.wan.connection") or {}
        for wan in (wan_data.get("response") or {}).values():
            if isinstance(wan, dict) and wan.get("type") == "cellular":
                cellular = wan.get("cellular") or {}
                tower = cellular.get("cellTower") or {}
                if tower.get("cellId"):
                    return {
                        "cell_id": tower.get("cellId"),
                        "tac": tower.get("tac", 0),
                        "mcc": cellular.get("mcc"),
                        "mnc": cellular.get("mnc"),
                    }
        return None
    
    def get_location(self) -> Optional[Dict]:
        """Get location from cell tower triangulation."""
        if not self.google_api_key:
            return None
        
        tower = self._get_cell_tower_info()
        if not tower or not tower.get("mcc") or not tower.get("mnc"):
            return None
        
        now = time.monotonic()
        key = tuple(tower.values())
        again_at, answer = self._asked.get(key, (now, None))
        if now >= again_at:
            answer = self._ask_google(tower) or answer   # a tower does not move
            self._asked = {k: kept for k, kept in self._asked.items() if kept[0] > now}
            self._asked[key] = (
                now + (self.ASK_AGAIN_SECONDS if answer else self.TRY_AGAIN_SECONDS), answer)
        return dict(answer) if answer else None

    def _ask_google(self, tower: Dict) -> Optional[Dict]:
        """Where Google says the tower is."""
        try:
            # Call Google Geolocation API
            geo_url = f"{self.GOOGLE_GEO_URL}?key={self.google_api_key}"
            geo_data = json.dumps({
                "radioType": "lte",
                "cellTowers": [{
                    "mobileCountryCode": int(tower["mcc"]),
                    "mobileNetworkCode": int(tower["mnc"]),
                    "locationAreaCode": tower.get("tac", 0),
                    "cellId": tower.get("cell_id", 0)
                }],
                "considerIp": False
            }).encode()
            
            req = urllib.request.Request(
                geo_url,
                data=geo_data,
                headers={"Content-Type": "application/json"}
            )
            
            with urllib.request.urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read().decode())
                if "location" in result:
                    return {
                        "lat": result["location"]["lat"],
                        "lon": result["location"]["lng"],
                        "accuracy": result.get("accuracy", 1000),
                        "source": self.name,
                    }
                    
        except Exception as e:   # also a key for which Google's Geolocation API is not enabled (403)
            say("location: cell-tower", e, "no position from it")
        
        return None
