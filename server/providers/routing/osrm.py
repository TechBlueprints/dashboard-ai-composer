"""
OSRM Routing Provider

Provides driving time and distance calculations using the Open Source
Routing Machine (OSRM) public API or self-hosted instance.

Default uses the public demo server at router.project-osrm.org.
For production, consider self-hosting OSRM.
"""

import json
import math
import time
import urllib.request
import urllib.error
from typing import Optional, Dict, List
from ..interfaces import RoutingProvider


def _log(msg: str) -> None:
    print(f"[osrm] {msg}", flush=True)


class OSRMProvider(RoutingProvider):
    """OSRM-based routing provider for drive time calculations."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Drive times from a routing server, or from straight-line distance when "
            "it does not answer."
        ),
    }
    
    def __init__(self, base_url: str = None, batch_size: int = 100):
        """Initialize OSRM provider.
        
        Args:
            base_url: OSRM server URL. Defaults to public demo server.
            batch_size: Max destinations per batch request (API limit ~100)
        """
        self._base_url = base_url or "https://router.project-osrm.org"
        self.batch_size = batch_size
    
    @property
    def name(self) -> str:
        return "osrm"
    
    def get_drive_time(self, origin_lat: float, origin_lon: float,
                       dest_lat: float, dest_lon: float) -> Optional[Dict]:
        """Get drive time between two points using OSRM route API."""
        url = (
            f"{self._base_url}/route/v1/driving/"
            f"{origin_lon},{origin_lat};{dest_lon},{dest_lat}"
            f"?overview=false"
        )
        
        t0 = time.time()
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", "AirstreamDashboard/1.0")

            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode())
            elapsed = time.time() - t0

            if data.get("code") != "Ok" or not data.get("routes"):
                _log(f"route → code={data.get('code')!r} no-routes in {elapsed:.1f}s")
                return None

            route = data["routes"][0]
            dur = route.get("duration", 0)
            dist = route.get("distance", 0)
            _log(f"route: {dur/60:.1f}min, {dist/1609.34:.1f}mi in {elapsed:.1f}s")
            return {
                "duration_seconds": dur,
                "distance_meters": dist,
            }
        except Exception as e:
            elapsed = time.time() - t0
            _log(f"route FAILED in {elapsed:.1f}s — {type(e).__name__}: {e}")
            return None
    
    def get_drive_times_batch(self, origin_lat: float, origin_lon: float,
                              destinations: List[Dict],
                              timeout: int = 30) -> List[Optional[Dict]]:
        """Get drive times from origin to multiple destinations using OSRM table API.
        
        Args:
            origin_lat, origin_lon: Starting point
            destinations: List of dicts with 'lat' and 'lon' keys
            timeout: Request timeout in seconds
            
        Returns:
            List of results (same order as destinations), each with:
            {duration_seconds, distance_meters} or None on failure
        """
        if not destinations:
            return []
        
        # Build coordinates string: origin first, then all destinations
        coords = [(origin_lon, origin_lat)]
        for d in destinations:
            lat = d.get("lat")
            lon = d.get("lon")
            if lat is not None and lon is not None:
                coords.append((lon, lat))
            else:
                coords.append((None, None))
        
        # Filter valid coords for API call
        valid_indices = [i for i, (lon, lat) in enumerate(coords) if lon is not None]
        valid_coords = [coords[i] for i in valid_indices]
        
        if len(valid_coords) < 2:
            return [None] * len(destinations)
        
        coords_str = ";".join(f"{lon},{lat}" for lon, lat in valid_coords)
        url = f"{self._base_url}/table/v1/driving/{coords_str}?sources=0&annotations=duration,distance"
        
        t0 = time.time()
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", "AirstreamDashboard/1.0")

            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode())
            elapsed = time.time() - t0

            if data.get("code") != "Ok":
                _log(f"table[{len(destinations)} dests]: code={data.get('code')!r} "
                     f"in {elapsed:.1f}s (msg={data.get('message','')!r})")
                return [None] * len(destinations)

            durations = data.get("durations", [[]])[0]  # Row 0 = from origin
            distances = data.get("distances", [[]])[0]

            # Map results back to original order
            results = [None] * len(destinations)
            valid_dest_indices = valid_indices[1:]  # Skip origin at index 0

            for result_idx, orig_idx in enumerate(valid_dest_indices):
                dest_idx = orig_idx - 1  # Convert to destination index
                if dest_idx < len(destinations):
                    duration = durations[result_idx + 1] if result_idx + 1 < len(durations) else None
                    distance = distances[result_idx + 1] if result_idx + 1 < len(distances) else None

                    if duration is not None:
                        results[dest_idx] = {
                            "duration_seconds": duration,
                            "distance_meters": distance or 0,
                        }

            n_routed = sum(1 for r in results if r is not None)
            _log(f"table[{len(destinations)} dests]: {n_routed} routed, "
                 f"{len(destinations)-n_routed} no-route in {elapsed:.1f}s")
            return results

        except urllib.error.HTTPError as e:
            elapsed = time.time() - t0
            _log(f"table[{len(destinations)} dests] HTTP {e.code} in {elapsed:.1f}s — {e}")
            return [None] * len(destinations)
        except urllib.error.URLError as e:
            elapsed = time.time() - t0
            _log(f"table[{len(destinations)} dests] URLError in {elapsed:.1f}s — {e}")
            return [None] * len(destinations)
        except Exception as e:
            elapsed = time.time() - t0
            _log(f"table[{len(destinations)} dests] FAILED in {elapsed:.1f}s — "
                 f"{type(e).__name__}: {e}")
            return [None] * len(destinations)
    
    def _estimated(self, pois: List[Dict], origin_lat: float, origin_lon: float,
                   speed_mph: float, max_minutes: float) -> List[Dict]:
        """Those of `pois` within reach, going by the straight line to them. A
        place without a position cannot be measured, and is left out."""
        near = []
        for poi in pois:
            if poi.get("lat") is None or poi.get("lon") is None:
                continue
            miles = self._haversine_miles(origin_lat, origin_lon, poi["lat"], poi["lon"])
            minutes = (miles / speed_mph) * 60
            if minutes <= max_minutes:
                near.append({**poi, "drive_time_minutes": round(minutes, 1),
                             "drive_time_estimated": True})
        return near

    def filter_by_drive_time(self, origin_lat: float, origin_lon: float,
                             pois: List[Dict], max_minutes: int = 30,
                             fallback_speed_mph: float = 30.0) -> List[Dict]:
        """Filter POIs by maximum drive time.
        
        Processes in batches to respect API limits.
        Falls back to haversine estimate if OSRM fails.
        
        Args:
            origin_lat, origin_lon: Starting point
            pois: List of POI dicts with 'lat' and 'lon' keys
            max_minutes: Maximum drive time in minutes
            fallback_speed_mph: Assumed speed for fallback estimate
            
        Returns:
            List of POIs within max drive time, with drive_time_minutes added
        """
        if not pois:
            return []
        
        filtered = []
        osrm_failed_batches = 0
        total_batches = (len(pois) + self.batch_size - 1) // self.batch_size

        # Process in batches
        for i in range(0, len(pois), self.batch_size):
            batch = pois[i:i + self.batch_size]
            batch_num = (i // self.batch_size) + 1

            drive_data = self.get_drive_times_batch(origin_lat, origin_lon, batch)

            if all(d is None for d in drive_data):
                osrm_failed_batches += 1
                _log(f"filter: batch {batch_num}/{total_batches} OSRM failed; "
                     f"using haversine fallback @ {fallback_speed_mph} mph "
                     f"for {len(batch)} POIs")
                # Fall back to haversine estimate for this batch
                filtered.extend(self._estimated(batch, origin_lat, origin_lon,
                                                fallback_speed_mph, max_minutes))
            else:
                # Use OSRM results
                for poi, result in zip(batch, drive_data):
                    if result:
                        drive_minutes = result["duration_seconds"] / 60
                        if drive_minutes <= max_minutes:
                            poi_copy = poi.copy()
                            poi_copy["drive_time_minutes"] = round(drive_minutes, 1)
                            poi_copy["drive_distance_meters"] = result.get("distance_meters")
                            filtered.append(poi_copy)
                    else:
                        # No route for THIS destination — its coordinate didn't
                        # snap to the road network. Common for geocoded place
                        # centroids (Nominatim returns a park polygon center or
                        # rural building), which silently killed every
                        # LLM-discovered POI. Estimate by haversine like the
                        # batch-level fallback instead of dropping.
                        filtered.extend(self._estimated([poi], origin_lat, origin_lon,
                                                        fallback_speed_mph, max_minutes))

        return filtered
    
    def _haversine_miles(self, lat1: float, lon1: float, 
                         lat2: float, lon2: float) -> float:
        """Calculate distance between two points using Haversine formula."""
        R = 3959  # Earth's radius in miles
        
        lat1_rad = math.radians(lat1)
        lat2_rad = math.radians(lat2)
        dlat = math.radians(lat2 - lat1)
        dlon = math.radians(lon2 - lon1)
        
        a = (math.sin(dlat / 2) ** 2 + 
             math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon / 2) ** 2)
        c = 2 * math.asin(math.sqrt(a))
        
        return R * c
