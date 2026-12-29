"""
Today's Disney park(s), and which park a photo was taken in.

This part is for Walt Disney World only: the four parks below are the only
areas it knows. Anywhere else ``park_at`` answers None and a plan without a
park favours nothing, so a dashboard that never goes there is not changed by it.

Used by the activities feed to put photos from today's park first while the
dashboard is inside its fixed photo area. ``todays_parks`` is the only place
that knows where the plan comes from (today, the travel itinerary file), so
another source can replace it without touching the ranking.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from math import asin, cos, radians, sin, sqrt
from typing import List, Optional

# Park -> (latitude, longitude, radius in miles). The smallest circle around
# the park's OpenStreetMap outline plus 0.05 mi for GPS error.
# The nearest pair, EPCOT and Hollywood Studios, are 0.3 mi apart edge to edge.
PARK_AREAS = {
    "Magic Kingdom": (28.4184, -81.5819, 0.45),
    "EPCOT": (28.3720, -81.5492, 0.47),
    "Hollywood Studios": (28.3577, -81.5602, 0.42),
    "Animal Kingdom": (28.3603, -81.5912, 0.65),
}

# "Animal Kingdom Lodge" and "Animal Kingdom Villas" are hotels, not the park.
_PARK_NAME = re.compile(
    "|".join(re.escape(name) for name in PARK_AREAS) + r"(?!\s+(?:lodge|villas))",
    re.IGNORECASE)
_BY_LOWER = {name.lower(): name for name in PARK_AREAS}


def todays_parks(itinerary_file: Optional[str], today: Optional[str] = None) -> List[str]:
    """Park names planned for today (local date), in visiting order.

    Reads the travel itinerary: ``{"days": [{"date": "2030-06-01", "park":
    "Magic Kingdom"}]}``. A day in several parks also has ``parks``, an ordered
    list of names, which is then used instead of ``park``.
    Returns [] for no file, a broken file, or a day without a park. Never
    raises: a bad plan must not cost the dashboard its activities.
    """
    if not itinerary_file:
        return []
    today = today or datetime.now().strftime("%Y-%m-%d")
    try:
        with open(itinerary_file, encoding="utf-8") as f:
            days = json.load(f)["days"]
        planned = [day["park"] if day.get("parks") is None else day["parks"]
                   for day in days if day.get("date") == today
                   and (day.get("parks") is not None or day.get("park"))]
    except FileNotFoundError:
        return []
    except Exception as e:
        print(f"[parks] cannot read {itinerary_file}: {type(e).__name__}: {e}", flush=True)
        return []

    parks: List[str] = []
    for value in planned:
        for text in value if isinstance(value, list) else [value]:
            for match in _PARK_NAME.findall(str(text or "")):
                park = _BY_LOWER[match.lower()]
                if park not in parks:
                    parks.append(park)
    return parks


def park_at(lat, lon) -> Optional[str]:
    """The park whose area contains (lat, lon), or None."""
    if lat is None or lon is None:
        return None
    for name, (p_lat, p_lon, radius) in PARK_AREAS.items():
        a, b = radians(p_lat), radians(lat)
        h = (sin((b - a) / 2) ** 2
             + cos(a) * cos(b) * sin(radians(lon - p_lon) / 2) ** 2)
        if 2 * 3959 * asin(sqrt(h)) <= radius:
            return name
    return None
