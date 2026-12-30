"""
Figures worked out by the server and put in the feed.

A sum that depends on the clock or on several readings is done here, once, and
again each time the feed is read, so that a page or a model has the figure and
does no sum of its own. What a feed has no reading for is left out: nothing is
guessed. The fields are named in the feeds' cards (providers/cards.py).
"""

from datetime import datetime
from typing import Any, Dict, Optional


def _figure(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def plan(view: Dict, now: Optional[datetime] = None) -> Dict:
    """The day's plan (providers/itinerary.py, ``view``) with the minutes until
    each thing, the next one, and the days left of the trip. Clock times are the
    box's own, as in the plan."""
    now = now or datetime.now()
    day = view.get("day")
    if day:
        def until(item):
            if not item.get("time"):
                return None
            hour, minute = map(int, item["time"].split(":"))
            # As a clock shows it: at 9:15:40 it is 45 minutes until 10:00
            return (hour - now.hour) * 60 + minute - now.minute
        day = {**day, "items": [{**item, "minutes_until": until(item)} for item in day["items"]]}
    ahead = [item for item in (day or {}).get("items", [])
             if item["minutes_until"] is not None and item["minutes_until"] > 0]
    following = min(ahead, key=lambda item: item["minutes_until"], default=None)
    return {**view, "day": day, "worked_out": {
        "next": following and {key: following[key] for key in ("name", "time", "minutes_until")},
        "days_left": view["total_days"] - day["number"] if day and view.get("on_trip") else None,
    }}


def power(data: Dict) -> Dict:
    """The power system's readings with what all its solar chargers make."""
    made = [one["power"] for one in data.get("solar") or [] if isinstance(one, dict) and _figure(one.get("power"))]
    return {**data, "worked_out": {"solar_watts": round(sum(made), 1)}} if made else data


def weather(data: Dict) -> Dict:
    """The weather with the coldest of the next 24 hours, and the first of them at
    freezing. Both sources give the hours from now on, and temperatures in °C."""
    forecast = data.get("forecast")
    hours = [hour for hour in ((forecast.get("hourly") if isinstance(forecast, dict) else None) or [])[:24]
             if isinstance(hour, dict) and _figure(hour.get("air_temperature"))]
    if not hours:
        return data

    def said(hour):
        return {key: hour[key] for key in ("air_temperature", "local_day", "local_hour") if key in hour}
    freezing = next((hour for hour in hours if hour["air_temperature"] <= 0), None)
    return {**data, "worked_out": {
        "coldest_24h": said(min(hours, key=lambda hour: hour["air_temperature"])),
        "freezes_at": freezing and said(freezing),
    }}
