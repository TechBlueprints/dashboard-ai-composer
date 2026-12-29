"""
Cursor Agent CLI POI Provider.

Uses the Cursor Agent CLI (Composer 2.5) to suggest points of interest when
structured sources (OSM, Wikipedia, …) are sparse. Suggestions are geocoded to
verify coordinates before returning.

Requires cursor.auth_token in secrets.conf and the `agent` binary on PATH
(install via https://cursor.com/install).
"""

from typing import Optional, List, Dict

from .llm import LLMPOIProvider
from ..llm.cursor_cli import CursorCliProvider


class CursorPOIProvider(LLMPOIProvider):
    """POI provider backed by the Cursor Agent CLI."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": (
            "It asks a model, through an agent's command line, to suggest places."
        ),
    }

    def __init__(self, token: Optional[str] = None,
                 api_key: Optional[str] = None,
                 model: Optional[str] = None,
                 geocoding_provider=None,
                 web_search: bool = True):
        llm = CursorCliProvider(
            token=token,
            api_key=api_key,
            model=model or CursorCliProvider.DEFAULT_MODEL,
            web_search=web_search,
        )
        super().__init__(llm_provider=llm, geocoding_provider=geocoding_provider)

    @property
    def name(self) -> str:
        return "cursor"

    def supports_category(self, category: str) -> bool:
        return bool(
            self._llm and self._llm.binary
            and (self._llm.auth_token or self._llm.api_key)
        )
