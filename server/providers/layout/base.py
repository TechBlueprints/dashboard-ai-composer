"""Layout provider interface."""

from abc import ABC, abstractmethod
from typing import Dict, Optional


class LayoutProvider(ABC):
    """Produces layout/v1 documents for a dashboard + form factor.

    The `context` dict carries what a smart backend needs to make choices:

        {
          "pane_catalog": [{"name", "description", "feeds", "minSize"}, ...],
          "looks": [{"name", "themes", "settings"}, ...] or None,   # catalog.py, "Looks"
          "available_feeds": ["weather", "victron", ...],   # spooled now
          "viewport": {"width": 1920, "height": 1080},       # optional hint
        }
    """

    @property
    @abstractmethod
    def name(self) -> str:
        ...

    @abstractmethod
    def get_layout(self, dashboard: str, form_factor: str,
                   context: Optional[Dict] = None) -> Optional[Dict]:
        """Return a valid layout document, or None if this provider can't."""
        ...
