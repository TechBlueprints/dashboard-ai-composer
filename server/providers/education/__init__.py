"""A school's learning management system, and the district's calendar.

The factory builds them from [education] in dashboard.conf.
"""

from .canvas import CanvasProvider
from .school_calendar import SchoolCalendarProvider

__all__ = [
    "CanvasProvider",
    "SchoolCalendarProvider",
]
