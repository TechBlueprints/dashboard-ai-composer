"""
School Calendar Provider.

Fetches a school district's calendar from its website's events API
([school_calendar] url in dashboard.conf).
Parses term dates, no-school days, and upcoming events.
"""

import json
import re
import urllib.request
from datetime import datetime, timedelta
from typing import Optional, Dict, List

from ..failures import say
from ..interfaces import EducationProvider

#: "Day" is in their names, and school is on
_NOT_OFF = re.compile(r"first day|last day|make.?up|board", re.I)


class SchoolCalendarProvider(EducationProvider):
    """School calendar provider for fetching district calendar data.
    
    Fetches and parses school calendar events including:
    - Term dates (start/end of terms)
    - No-school days (holidays, breaks)
    - School year boundaries
    - Upcoming events
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "A district's calendar entries, with the term worked out from the dates."
        ),
    }
    
    #: Which district's calendar is the deployment's to say
    #: ([school_calendar] url); there is no default.
    REQUIRED_SETTINGS = ("calendar_url",)

    def __init__(self, calendar_url: str):
        """Initialize the school calendar provider.

        Args:
            calendar_url: The district's calendar events API URL, e.g.
                https://www.district.example/api/calendars/<id>/events
        """
        self._base_url = calendar_url

    def _fetch_events(self, start_date: str, end_date: str) -> Optional[List[Dict]]:
        """Fetch one window of events. Returns None on fetch/parse failure."""
        sep = "&" if "?" in self._base_url else "?"
        url = (f"{self._base_url}{sep}start_date={start_date}&end_date={end_date}"
               f"&view_source=full-calendar")
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", "AirstreamDashboard/1.0")
            with urllib.request.urlopen(req, timeout=10) as resp:
                payload = json.loads(resp.read().decode())
        except Exception as e:
            say("school calendar", e, "the days read before stay")
            return None
        # SmartSites API envelope; tolerate a bare event list too
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            return (payload.get("data") or {}).get("events", [])
        return None
    
    @property
    def name(self) -> str:
        return "school-calendar"
    
    def get_dashboard_data(self) -> Dict:
        """Get calendar data formatted for dashboard display.
        
        Returns dict with:
        - term_dates: List of term start/end dates
        - no_school_days: List of holidays and breaks
        - upcoming_events: Events in next 30 days
        - school_year_start: First day of school
        - school_year_end: Last day of school
        - next_no_school: Next upcoming no-school day
        - days_until_break: Days until next no-school day
        - current_term_end: End date of current term
        - is_summer: Whether it's currently summer break
        """
        # Midnight, as the calendar's days are: counted from the time of day,
        # tomorrow was 0 days away and today was over
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

        # Fetch the school-year range in two windows: the API returns an empty
        # result for any span over ~12 months, and -180..+300 days is ~16.
        today_str = today.strftime("%Y-%m-%d")
        past = self._fetch_events((today - timedelta(days=180)).strftime("%Y-%m-%d"), today_str)
        future = self._fetch_events(today_str, (today + timedelta(days=300)).strftime("%Y-%m-%d"))

        # Half of the year would say that no day off is coming, for hours
        if past is None or future is None:
            return {"error": "Failed to fetch calendar"}

        # Merge, dropping the boundary day's duplicates
        events = list(past or [])
        seen = {(e.get("id"), e.get("start_date")) for e in events}
        events.extend(e for e in (future or [])
                      if (e.get("id"), e.get("start_date")) not in seen)

        if not events:
            return {"error": "No calendar data available"}
        
        # Parse events
        term_dates = []
        no_school_days = []
        upcoming_events = []
        school_year_start = None
        school_year_end = None
        
        for event in events:
            title = event.get("title", "").lower()
            event_date = event.get("start_date")
            
            if not event_date:
                continue
            
            # School year boundaries
            if "first day of school" in title or "school begins" in title:
                school_year_start = event_date
            if "end of term 4" in title or "last day of school" in title:
                school_year_end = event_date
            
            # Term dates
            if "end of term" in title or "start of term" in title or "midterm" in title:
                term_type = "end_of_term" if "end" in title else "midterm" if "midterm" in title else "start_of_term"
                term_dates.append({
                    "title": event.get("title"),
                    "date": event_date,
                    "type": term_type
                })
            
            # No school days (holidays, breaks)
            if (any(kw in title for kw in ["day", "break", "recess", "no school", "holiday"])
                    and not _NOT_OFF.search(title)):
                no_school_days.append({
                    "title": event.get("title"),
                    "date": event_date,
                    # A break's last day; the same day for a day off
                    "end_date": event.get("end_date") or event_date
                })
            
            # Upcoming events (next 30 days)
            try:
                event_dt = datetime.strptime(event_date, "%Y-%m-%d")
                if event_dt >= today and event_dt <= today + timedelta(days=30):
                    upcoming_events.append({
                        "title": event.get("title"),
                        "date": event_date,
                        "all_day": event.get("all_day", True),
                        "days_until": (event_dt - today).days
                    })
            except ValueError:
                pass
        
        # Sort by date
        no_school_days.sort(key=lambda x: x["date"])
        upcoming_events.sort(key=lambda x: x["date"])
        term_dates.sort(key=lambda x: x["date"])
        
        # Find next no-school day
        next_no_school = None
        days_until_break = None
        today_str = today.strftime("%Y-%m-%d")
        
        for day in no_school_days:
            if day["date"] >= today_str:
                next_no_school = day
                try:
                    next_dt = datetime.strptime(day["date"], "%Y-%m-%d")
                    days_until_break = (next_dt - today).days
                except ValueError:
                    pass
                break
        
        # Find current term start and end
        current_term_start = school_year_start  # Default to start of school year
        current_term_end = None
        
        # Find the most recent past term end (that's when current term started)
        # and the next upcoming term end
        for term in term_dates:
            if term["type"] == "end_of_term":
                if term["date"] < today_str:
                    # This past term end is when current term started
                    current_term_start = term["date"]
                elif term["date"] >= today_str and current_term_end is None:
                    # First future term end is current term's end
                    current_term_end = term["date"]
        
        # The trailing window can only contain LAST year's "Last Day of School"
        # until the district publishes this year's — drop a stale end date that
        # precedes the (newer) year start so it can't mislabel the school year.
        if school_year_start and school_year_end and school_year_end < school_year_start:
            school_year_end = None

        # Check if summer
        # Summer = after last day of school AND before next first day.
        # An active term, or a year start that's already passed, means school
        # is in session regardless of any stale end date.
        is_summer = False
        if not current_term_end:
            ended = school_year_end and school_year_end < today_str
            # "Restarted" needs a start date newer than the end date that has
            # already passed — last fall's start doesn't cancel this June's end.
            restarted = (school_year_start and school_year_end
                         and school_year_start > school_year_end
                         and school_year_start <= today_str)
            if ended and not restarted:
                is_summer = True
        
        return {
            "term_dates": term_dates,
            "no_school_days": no_school_days,
            "upcoming_events": upcoming_events,
            "school_year_start": school_year_start,
            "school_year_end": school_year_end,
            "next_no_school": next_no_school,
            "days_until_break": days_until_break,
            "current_term_start": current_term_start,
            "current_term_end": current_term_end,
            "is_summer": is_summer
        }
    
    def get_user_info(self) -> Optional[Dict]:
        """Not applicable for school calendar."""
        return None
    
    def get_courses(self) -> List[Dict]:
        """Not applicable for school calendar."""
        return []
    
    def get_assignments(self, course_id: str = None, 
                        status: str = None) -> List[Dict]:
        """Not applicable for school calendar."""
        return []
    
    def get_messages(self, limit: int = 10) -> List[Dict]:
        """Not applicable for school calendar."""
        return []
