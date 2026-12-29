"""
Static layout provider — hand-written layout/v1 documents from disk.

Layout files live at <layouts_dir>/<dashboard>.<formfactor>.json. A deploy
puts the deployment's layouts/ folder at /etc/dashboard/layouts/; a server
started from a checkout reads that folder itself (checkout_layouts_dir).
These are the deterministic offline fallback AND the few-shot examples in
the LLM layout prompt.

Config:
    [layout]
    layouts_dir = /etc/dashboard/layouts   (default)
    custom_dir = /var/lib/dashboard-mcp    (optional: a valid layout set through
                                            dashboard_mcp.py is served in place
                                            of the hand-written one, custom.py)
"""

import json
import os
from typing import Dict, Optional

from .base import LayoutProvider
from .custom import CustomLayoutStore
from .schema import CATALOGUE_LOOKS, validate_layout

DEFAULT_LAYOUTS_DIR = "/etc/dashboard/layouts"

_CHECKOUT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def checkout_layouts_dir(checkout: str = _CHECKOUT) -> str:
    """Where a checkout's hand-written layouts lie: in the deployment folder
    deploy.sh would take, or in the example's where there is none."""
    deployment = os.environ.get("DASHBOARD_DEPLOYMENT") or os.path.join(checkout, "deployment")
    if not os.path.isdir(deployment):
        deployment = os.path.join(checkout, "examples", "deployment")
    return os.path.join(deployment, "layouts")


class StaticLayoutProvider(LayoutProvider):
    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "The layout written by hand, or the one set through the MCP server, after "
            "the same checks."
        ),
    }
    def __init__(self, config=None, layouts_dir: Optional[str] = None,
                 log_func=None):
        self._log = log_func or (lambda msg: print(msg, flush=True))
        if layouts_dir:
            self._dir = layouts_dir
        else:
            configured = config.get("layout.layouts_dir", "") if config else ""
            if configured:
                self._dir = configured
            elif os.path.isdir(DEFAULT_LAYOUTS_DIR):
                self._dir = DEFAULT_LAYOUTS_DIR
            else:
                self._dir = checkout_layouts_dir()
        custom_dir = config.get("layout.custom_dir", "") if config else ""
        self._custom = CustomLayoutStore(custom_dir) if custom_dir else None

    @property
    def name(self) -> str:
        return "static-layout"

    def get_layout(self, dashboard: str, form_factor: str,
                   context: Optional[Dict] = None) -> Optional[Dict]:
        catalog = (context or {}).get("pane_catalog") or None
        looks = (context or {}).get("looks", CATALOGUE_LOOKS)
        doc = self._custom_layout(dashboard, form_factor, catalog, looks)
        if doc:
            return doc

        path = os.path.join(self._dir, f"{dashboard}.{form_factor}.json")
        try:
            with open(path) as f:
                doc = json.load(f)
        except FileNotFoundError:
            self._log(f"[layout] no static layout at {path}")
            return None
        except (OSError, json.JSONDecodeError) as e:
            self._log(f"[layout] unreadable static layout {path}: {e}")
            return None

        ok, errors = validate_layout(doc, catalog=catalog, looks=looks)
        if not ok:
            # A broken static layout is a deploy bug — be loud, serve nothing,
            # and let the chain surface the failure rather than rendering junk.
            self._log(f"[layout] INVALID static layout {path}: {'; '.join(errors)}")
            return None
        return doc

    def stamp(self, dashboard: str, form_factor: str) -> tuple:
        """Another value when the file of this layout was written again, or the one set from
        outside: cheap enough to ask for every few seconds."""
        paths = [os.path.join(self._dir, f"{dashboard}.{form_factor}.json")]
        if self._custom:
            try:
                paths.append(self._custom.path(dashboard, form_factor))
            except ValueError:
                pass
        stamps = []
        for path in paths:
            try:
                found = os.stat(path)
                stamps.append((found.st_ino, found.st_mtime_ns, found.st_size))
            except OSError:
                stamps.append(None)
        return tuple(stamps)

    def _custom_layout(self, dashboard: str, form_factor: str,
                       catalog: Optional[list], looks=CATALOGUE_LOOKS) -> Optional[Dict]:
        """The layout set from outside, if there is one and it still holds
        against today's pane catalog; the hand-written one stands in if not."""
        if not self._custom:
            return None
        try:
            entry = self._custom.current(dashboard, form_factor)
            if not entry:
                return None
            ok, errors = validate_layout(entry["layout"], catalog=catalog, looks=looks)
        except (ValueError, TypeError) as e:
            self._log(f"[layout] custom layout not used: {e}")
            return None
        if not ok:
            self._log(f"[layout] custom layout for {dashboard}.{form_factor} "
                      f"not used: {'; '.join(errors)}")
            return None
        return {**entry["layout"], "_meta": {"provider": "static-layout (custom)"}}

    def validate_all(self, dashboards, form_factors) -> Dict[str, list]:
        """Startup check: validate every expected layout file.

        Returns {filename: [errors]} for any invalid/missing files.
        """
        problems = {}
        for dashboard in dashboards:
            for form_factor in form_factors:
                fname = f"{dashboard}.{form_factor}.json"
                path = os.path.join(self._dir, fname)
                if not os.path.exists(path):
                    problems[fname] = ["missing"]
                    continue
                try:
                    with open(path) as f:
                        doc = json.load(f)
                except (OSError, json.JSONDecodeError) as e:
                    problems[fname] = [f"unreadable: {e}"]
                    continue
                ok, errors = validate_layout(doc)
                if not ok:
                    problems[fname] = errors
        return problems
