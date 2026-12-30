"""
Spool store — per-feed JSON envelopes on disk with an in-memory manifest index.

Every feed is one file: <spool_dir>/<feed>.json. Writes are atomic
(tmp + os.replace) so readers never see a torn file. Each envelope:

    {
      "feed": "activities",
      "version": "a1b2c3d4e5f6",          # content hash of "data" (and "card")
      "updated": "2026-07-03T14:03:22-04:00",    # when this data was produced
      "source": {"provider": "...", "lat": ..., "lon": ...},
      "card": { ... },                     # how old it may be, its units and lines
      "data": { ... }                      # what the API serves
    }

A feed that hands on readings from another time than its fetch says so in its
source: "read", the time they are from. One that hands on a fixed copy from the
configuration has "stand_in": true. The manifest carries both, and the page says
on the screen when data is old (frontend/src/lib/feedAge.ts).

The card is the part of the feed's card a page needs (providers/cards.py); a
feed that has nothing to say there has none. It counts in the version, so a page
hears of a line that was moved.

The version is a truncated sha256 of the canonical-JSON data, NOT a counter:
a refresh that produces identical data does not bump the version, so the UI
never re-renders for nothing, and versions survive restarts with no state.

Feeds registered with persist=False ("volatile", e.g. gps/motion) live only
in memory but appear in the manifest and read() identically — high-frequency
feeds shouldn't burn flash writes.
"""

import hashlib
import json
import os
import threading
from datetime import datetime
from typing import Any, Dict, Optional


def content_version(data: Any) -> str:
    """Content hash of a feed's data — stable across identical refetches."""
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


class SpoolStore:
    """Thread-safe spool of per-feed envelopes with a manifest index."""

    def __init__(self, spool_dir: str, log_func=None, cards=None):
        self._dir = spool_dir
        self.cards = cards   # providers/cards.py; without them feeds go out bare
        self._unnamed: Dict[str, set] = {}   # what the log has said of a feed's fields
        self._log = log_func or (lambda msg: None)
        self._lock = threading.Lock()
        # feed -> envelope. All reads are served from memory; disk exists so
        # persisted feeds survive restarts.
        self._envelopes: Dict[str, Dict] = {}
        # feed -> True for feeds that skip disk (gps/motion)
        self._volatile: Dict[str, bool] = {}

        os.makedirs(self._dir, exist_ok=True)
        self._load_existing()

    # ------------------------------------------------------------------ write

    def write(self, feed: str, data: Any, source: Optional[Dict] = None,
              persist: bool = True, quiet: bool = False) -> bool:
        """Store a new envelope for a feed. `quiet` keeps it out of the log.

        Returns True if the feed's version changed (i.e. the data is new).
        The envelope's `updated` timestamp is refreshed either way, so refresh
        policies see the feed as freshly checked even when the data matched.

        Raises TypeError or ValueError for what is no JSON (a date, a set, not-a-number),
        and the feed stays as it was: no page could read it, and in `source` it would
        keep every page from the manifest.
        """
        now = datetime.now().astimezone().isoformat(timespec="seconds")

        envelope = self._with_card({
            "feed": feed,
            "version": "",
            "updated": now,
            "source": source or {},
            "data": data,
        })
        version = envelope["version"]
        json.dumps(envelope, allow_nan=False)

        with self._lock:
            prev = self._envelopes.get(feed)
            changed = prev is None or prev.get("version") != version
            self._envelopes[feed] = envelope
            self._volatile[feed] = not persist

            if persist:
                self._write_file(feed, envelope)

        if changed and not quiet:
            self._log(f"[spool] {feed} -> {version}")
        return changed

    def _with_card(self, envelope: Dict) -> Dict:
        """The envelope with its feed's card as it is now, and the version of both."""
        feed, data = envelope["feed"], envelope["data"]
        bare = {key: value for key, value in envelope.items() if key not in ("card", "data")}
        card = self.cards.sent(feed, data) if self.cards else None
        if self.cards:
            self._look_for_unnamed(feed, data)
        return {**bare, "version": content_version({"card": card, "data": data} if card else data),
                **({"card": card} if card else {}), "data": data}

    def _look_for_unnamed(self, feed: str, data: Any) -> None:
        """Say once of each field that the feed's card does not name it."""
        card = self.cards.of(feed)
        said = self._unnamed.setdefault(feed, set())
        new = [path for path in (card.unnamed(data) if card else ["(it has no card)"]) if path not in said]
        if new:
            said.update(new)
            more = f" and {len(new) - 10} more" if len(new) > 10 else ""
            self._log(f"[cards] {feed}: its card does not name {', '.join(new[:10])}{more}")

    def describe_again(self, feed: str) -> None:
        """Give a feed that is here already its card, which came after it."""
        with self._lock:
            if feed in self._envelopes:
                self._envelopes[feed] = self._with_card(self._envelopes[feed])

    def touch(self, feed: str) -> None:
        """Refresh a feed's `updated` timestamp without changing its data.

        Used when a fetch confirmed the existing data is still current (or
        when a fetch is intentionally skipped) so time-based policies don't
        refire immediately.
        """
        with self._lock:
            envelope = self._envelopes.get(feed)
            if not envelope:
                return
            envelope["updated"] = datetime.now().astimezone().isoformat(timespec="seconds")
            if not self._volatile.get(feed, False):
                self._write_file(feed, envelope)

    # ------------------------------------------------------------------- read

    def read(self, feed: str) -> Optional[Dict]:
        """Get a feed's envelope (or None if never written)."""
        with self._lock:
            return self._envelopes.get(feed)

    def data(self, feed: str, default: Any = None) -> Any:
        """Get a feed's data payload (or default if never written)."""
        envelope = self.read(feed)
        return envelope["data"] if envelope else default

    def manifest(self) -> Dict[str, Dict[str, Any]]:
        """{feed: {version, updated}} for every known feed, with what else a
        screen needs to know that data is old, where the feed's source has it:
        `read`, when its readings are from if that is not when they were
        fetched, and `stand_in`, if they are a fixed copy and no reading."""
        with self._lock:
            return {
                feed: {"version": env["version"], "updated": env["updated"],
                       **{key: value for key, value in (env.get("source") or {}).items()
                          if key in ("read", "stand_in") and value}}
                for feed, env in self._envelopes.items()
            }

    def manifest_etag(self) -> str:
        """Hash over feed versions only.

        Deliberately excludes `updated` timestamps: a refetch that produced
        identical data must not invalidate client ETags, or manifest polling
        would never 304.
        """
        with self._lock:
            versions = {feed: env["version"] for feed, env in self._envelopes.items()}
        return content_version(versions)

    def feeds(self):
        """Names of all known feeds."""
        with self._lock:
            return sorted(self._envelopes.keys())

    # ---------------------------------------------------------------- internal

    def _path(self, feed: str) -> str:
        # Feed names are dot-namespaced ("layout.landscape"); keep them as-is,
        # just guard against path separators.
        safe = feed.replace("/", "_").replace("\\", "_")
        return os.path.join(self._dir, f"{safe}.json")

    def _write_file(self, feed: str, envelope: Dict) -> None:
        """Atomic write: tmp file + rename. Readers never see a torn file."""
        path = self._path(feed)
        tmp = f"{path}.tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(envelope, f)
            os.replace(tmp, path)
        except OSError as e:
            self._log(f"[spool] write failed for {feed}: {e}")
            try:
                os.remove(tmp)
            except OSError:
                pass

    def _load_existing(self) -> None:
        """Rebuild the in-memory index from spool files at startup."""
        try:
            names = os.listdir(self._dir)
        except OSError:
            return

        loaded = 0
        for name in sorted(names):
            if not name.endswith(".json") or name.endswith(".tmp"):
                continue
            path = os.path.join(self._dir, name)
            try:
                with open(path) as f:
                    envelope = json.load(f)
            except (OSError, ValueError) as e:
                self._log(f"[spool] skipping unreadable {name}: {e}")
                continue
            if (not isinstance(envelope, dict) or "version" not in envelope
                    or "data" not in envelope
                    or not isinstance(envelope.get("source") or {}, dict)):
                self._log(f"[spool] skipping malformed {name}")
                continue
            feed = envelope.get("feed") or name[:-len(".json")]
            # A deployment's feed gets its card when its module registers it
            if self.cards and self.cards.of(feed):
                envelope = self._with_card({**envelope, "feed": feed})
            self._envelopes[feed] = envelope
            self._volatile[feed] = False
            loaded += 1

        if loaded:
            self._log(f"[spool] restored {loaded} feeds from {self._dir}")
