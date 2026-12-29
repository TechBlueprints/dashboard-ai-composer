"""
Trip itinerary: one JSON file with the plan for each day.

The file ([itinerary] file, for example /etc/dashboard/itinerary.json) is
written by hand or by a generator; the dashboard only reads it. It is read again
whenever it changes, so replacing it needs no restart. The format is described
in docs/ITINERARY.md. Every key is optional: whatever is missing
or malformed is left out rather than guessed.

Used by the `itinerary` feed (agenda pane), by the `itinerary` location source
(tonight's hotel) and, through `parks`, by the photo ranking.
"""

import json
import os
import re
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

# What the agenda may show. Anything else in an item (a confirmation number, a
# guest's name) stays in the file: the API has no login.
_ITEM_KEYS = ("name", "type", "category", "description", "confirmed", "warning",
              "source", "park", "place", "pass", "party")
_STATUSES = {"ok", "signin_needed", "blocked", "error"}
_TIME = re.compile(r"^(\d{1,2}):(\d{2})$")


def _clock(value: Any) -> Optional[str]:
    """'9:05' -> '09:05'; None for anything that is not a 24-hour time."""
    match = _TIME.match(str(value or "").strip())
    if not match or int(match[1]) > 23 or int(match[2]) > 59:
        return None
    return f"{int(match[1]):02d}:{match[2]}"


def _dicts(value: Any) -> List[Dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


class Itinerary:
    """Reader for one itinerary file. Dates are 'YYYY-MM-DD', local to the box."""

    def __init__(self, path: str):
        self.path = path
        self._stamp = None
        self._data: Dict = {}
        self._lock = threading.Lock()  # the feeds and the location thread share this
        self.error = ""

    def data(self) -> Dict:
        """The file's content; {} when there is none. A file that cannot be
        read keeps the last good content and sets `error`."""
        with self._lock:
            return self._load()

    def _load(self) -> Dict:
        try:
            stat = os.stat(self.path)
        except OSError:
            self._stamp, self._data, self.error = None, {}, ""
            return self._data
        stamp = (stat.st_mtime_ns, stat.st_size)
        if stamp != self._stamp:
            self._stamp = stamp
            try:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError("the top level is not an object")
                self._data, self.error = data, ""
            except (OSError, ValueError) as e:
                self.error = f"{type(e).__name__}: {e}"
        return self._data

    def days(self) -> List[Dict]:
        """The planned days, in date order."""
        return sorted((d for d in _dicts(self.data().get("days")) if d.get("date")),
                      key=lambda d: str(d["date"]))

    def hotel(self, date: Optional[str] = None) -> Optional[Dict]:
        """Where we stay on `date`: the hotel for that night, or on the last
        day the one we check out of. None outside the trip."""
        date = date or _today()
        hotels = _dicts(self.data().get("hotels"))
        for h in hotels:
            if str(h.get("check_in", "")) <= date < str(h.get("check_out", "")):
                return h
        return next((h for h in hotels if h.get("check_out") == date), None)

    def view(self, date: Optional[str] = None) -> Dict:
        """What the agenda pane shows for `date`.

        `day` is None when the file has no such day: another day's plan is
        never shown in its place.
        """
        date = date or _today()
        data, days = self.data(), self.days()
        dates = [str(d["date"]) for d in days]
        status = data.get("status")
        return {
            "date": date,
            "trip_name": data.get("trip_name", ""),
            "as_of": data.get("as_of"),
            "status": status if status in _STATUSES else None,
            "on_trip": bool(dates) and dates[0] <= date <= dates[-1],
            "total_days": len(days),
            "day": self._day_view(days[dates.index(date)], dates.index(date) + 1)
                   if date in dates else None,
        }

    def _day_view(self, day: Dict, number: int) -> Dict:
        parks = day.get("parks")
        if not isinstance(parks, list):
            parks = [day.get("park")]
        reservation = day.get("park_reservation")
        return {
            "number": number,
            "label": day.get("label", ""),
            "parks": [p for p in parks if p and isinstance(p, str)],
            "park_hours": day.get("park_hours", ""),
            # None = the file does not say; the pane then claims neither
            "park_reservation": reservation if isinstance(reservation, bool) else None,
            "items": self._items(day),
        }

    def _items(self, day: Dict) -> List[Dict]:
        """The day's items plus its flight, by time; those without one last."""
        items = []
        for raw in _dicts(day.get("items")):
            if raw.get("name"):
                item = {k: raw[k] for k in _ITEM_KEYS if raw.get(k) not in (None, "")}
                items.append({**item, "time": _clock(raw.get("time")),
                              "end": _clock(raw.get("end"))})
        if not any(i.get("type") == "flight" for i in items):
            flights = self.data().get("flights")
            for way in ("arrival", "departure"):
                flight = flights.get(way) if isinstance(flights, dict) else None
                if isinstance(flight, dict) and flight.get("date") == day["date"]:
                    verb = "arrives at" if way == "arrival" else "leaves from"
                    name = f"{flight.get('flight') or 'Flight'} {verb} {flight.get('airport') or 'the airport'}"
                    items.append({"name": name, "type": "flight", "confirmed": True,
                                  "description": flight.get("airline", ""),
                                  "time": _clock(flight.get("time")), "end": None})
        return sorted(items, key=lambda i: (i["time"] is None, i["time"] or ""))


_readers: Dict[str, Itinerary] = {}


def get_itinerary(path: Optional[str]) -> Optional[Itinerary]:
    """The shared reader for a file, or None when no file is configured."""
    if not path:
        return None
    return _readers.setdefault(path, Itinerary(path))
