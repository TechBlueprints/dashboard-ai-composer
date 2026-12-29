"""
Refresh policies — when does a feed's spool envelope need regenerating?

Reuses the cache predicate system (providers/cache/predicates): the same
"time=1h, distance=5mi" spec syntax that used to describe HTTP-path cache
expiry now describes *spool refresh* policy. Predicates are OR-combined
(refresh when the TTL elapses OR we've moved), matching create_predicate.

Extra keys handled here rather than by predicates:

    motion=stopped   Gate, not trigger: even if time/distance say "stale",
                     don't refresh while moving. (A moving RV has flaky
                     connectivity and the answer would be outdated on arrival.)
    daily=true       Also stale when the envelope is from a previous day
                     (ports the old "activities cache expires at midnight"
                     rule and the new-day retry loop).

A feed with an empty spec never self-refreshes (trigger/startup only).
"""

from datetime import datetime
from typing import Callable, Dict, Optional

from providers.cache.predicates import create_predicate


def _iso_to_epoch(iso: Optional[str]) -> Optional[float]:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso).timestamp()
    except (ValueError, TypeError):
        return None


class RefreshPolicy:
    """Decides whether a spool envelope is due for a refresh."""

    def __init__(
        self,
        spec: str = "",
        get_location: Optional[Callable] = None,
        get_motion_state: Optional[Callable[[], Dict]] = None,
    ):
        self._spec = (spec or "").strip()
        self._get_motion_state = get_motion_state
        self._motion_gate = None      # "stopped" -> only refresh while stopped
        self._daily = False
        self._predicate = None

        predicate_parts = []
        for part in self._spec.split(","):
            part = part.strip()
            if not part:
                continue
            key, has_value, value = (s.strip().lower() for s in part.partition("="))
            if not has_value and key == "daily":
                self._daily = True
            elif not has_value:
                predicate_parts.append(key)  # "never", "always"
            elif key == "motion":
                if value != "stopped":
                    raise ValueError(f"motion={value}: only motion=stopped is known")
                self._motion_gate = value
            elif key == "daily":
                self._daily = value in ("true", "1", "yes")
            else:
                predicate_parts.append(f"{key}={value}")

        if predicate_parts:
            self._predicate = create_predicate(
                ", ".join(predicate_parts),
                get_location=get_location,
                get_motion_state=get_motion_state,
            )

    @property
    def spec(self) -> str:
        return self._spec

    def needs_refresh(self, envelope: Optional[Dict]) -> bool:
        """True if the feed should be fetched now.

        A missing envelope is always due (first fetch). The motion gate is
        applied last: it can veto a due refresh, never cause one.
        """
        if envelope is None:
            due = True
        else:
            due = self._is_stale(envelope)

        if due and self._motion_gate == "stopped" and self._is_moving():
            return False
        return due

    # ---------------------------------------------------------------- internal

    def _is_stale(self, envelope: Dict) -> bool:
        # A stand-in written while the real fetch was still running. Seeing it
        # here means that fetch ended without a result.
        if (envelope.get("source") or {}).get("partial"):
            return True

        if self._daily and self._from_previous_day(envelope):
            return True

        if self._predicate is None:
            return False  # no self-refresh policy — trigger-driven only

        return self._predicate.is_expired(self._entry_from_envelope(envelope))

    @staticmethod
    def _entry_from_envelope(envelope: Dict) -> Dict:
        """Map a spool envelope onto the entry shape predicates expect."""
        source = envelope.get("source") or {}
        entry = {
            "data": envelope.get("data"),
            "timestamp": _iso_to_epoch(envelope.get("updated")),
        }
        lat, lon = source.get("lat"), source.get("lon")
        if lat is not None and lon is not None:
            entry["metadata"] = {"location": {"lat": lat, "lon": lon}}
        return entry

    @staticmethod
    def _from_previous_day(envelope: Dict) -> bool:
        updated = envelope.get("updated") or ""
        today = datetime.now().strftime("%Y-%m-%d")
        return bool(updated) and updated[:10] != today

    def _is_moving(self) -> bool:
        if not self._get_motion_state:
            return False
        try:
            motion = self._get_motion_state() or {}
            return bool(motion.get("is_moving", False))
        except Exception:
            return False

    def __repr__(self):
        flags = []
        if self._motion_gate:
            flags.append(f"motion={self._motion_gate}")
        if self._daily:
            flags.append("daily")
        return f"RefreshPolicy({self._spec!r})"
