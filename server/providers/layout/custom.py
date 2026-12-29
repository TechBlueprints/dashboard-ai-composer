"""
Layouts set from outside (an assistant, through dashboard_mcp.py), kept apart from
the hand-written ones.

A layout set this way never touches /etc/dashboard/layouts: that directory is
the repo's, a deploy overwrites it, and it is what the screen falls back to.
Each form factor has one file, <custom_dir>/<dashboard>.<formfactor>.json:

    {"entries": [{"saved_at": "...", "by": "assistant", "note": "...", "layout": {...}}, ...]}

The last entry is the one in effect. An entry whose layout is null means "the
hand-written layout", so going back to it can be undone like any other change.

Config:
    [layout]
    custom_dir = /var/lib/dashboard-mcp    (absent: no custom layouts at all)
"""

import json
import os
import re
import threading
from datetime import datetime
from typing import Dict, List, Optional

KEEP_ENTRIES = 20
_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


class CustomLayoutStore:
    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It keeps the layouts set through the MCP server, and the last twenty "
            "before them."
        ),
    }
    def __init__(self, directory: str):
        self._dir = directory
        self._lock = threading.Lock()

    def path(self, dashboard: str, form_factor: str) -> str:
        for name in (dashboard, form_factor):
            if not _NAME.match(name or ""):
                raise ValueError(f"not a usable name: {name!r}")
        return os.path.join(self._dir, f"{dashboard}.{form_factor}.json")

    def entries(self, dashboard: str, form_factor: str) -> List[Dict]:
        """Every kept change, oldest first. Raises ValueError for a file that
        cannot be read, so a write never replaces a history it could not see."""
        path = self.path(dashboard, form_factor)
        try:
            with open(path) as f:
                entries = json.load(f)["entries"]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise ValueError(f"unreadable custom layout {path}: {e}")
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            raise ValueError(f"unreadable custom layout {path}: entries is not a list of objects")
        return entries

    def current(self, dashboard: str, form_factor: str) -> Optional[Dict]:
        """The entry in effect, or None when the hand-written layout is."""
        entries = self.entries(dashboard, form_factor)
        return entries[-1] if entries and entries[-1].get("layout") else None

    def push(self, dashboard: str, form_factor: str, layout: Optional[Dict],
             by: str = "", note: str = "") -> None:
        """Put a layout in effect; None puts the hand-written one back."""
        with self._lock:
            entries = self.entries(dashboard, form_factor)
            entries.append({
                "saved_at": datetime.now().isoformat(timespec="seconds"),
                "by": by, "note": note, "layout": layout,
            })
            self._write(dashboard, form_factor, entries[-KEEP_ENTRIES:])

    def pop(self, dashboard: str, form_factor: str) -> Optional[Dict]:
        """Take the last change back. Returns its entry, None if there is none."""
        with self._lock:
            entries = self.entries(dashboard, form_factor)
            if not entries:
                return None
            last = entries.pop()
            self._write(dashboard, form_factor, entries)
            return last

    def replace(self, dashboard: str, form_factor: str, entries: List[Dict]) -> None:
        """Put a whole history back, as entries() gave it."""
        with self._lock:
            self._write(dashboard, form_factor, entries)

    def _write(self, dashboard: str, form_factor: str, entries: List[Dict]) -> None:
        path = self.path(dashboard, form_factor)
        os.makedirs(self._dir, exist_ok=True)
        tmp = f"{path}.tmp"
        with open(tmp, "w") as f:
            json.dump({"entries": entries}, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
