"""
Google Photos photo provider (personal library) for POI enrichment.

Searches each configured account's *personal* Google Photos library with
Google's own search, then keeps photos taken within a radius of the POI. This
is the only path that reads a full personal library since Google removed the
Library API's read scopes (April 2025) — see docs/PROVIDERS.md.

It wraps the maintained, MIT-licensed ``gpwc`` (google_photos_web_client)
package, which talks to Google Photos' internal web API. We depend on it rather
than re-implement the wire format so upstream absorbs protocol churn.

Requirements / deployment notes
-------------------------------
* ``gpwc`` needs **Python 3.10+** (it uses ``match``/``case``). On an older
  interpreter this module still imports cleanly but reports itself unavailable,
  so the rest of the photo chain keeps working. Run the spool/ingest that uses
  this provider on a 3.10+ host.
* Auth is a Netscape ``cookies.txt`` exported from a browser logged into Google
  Photos. A single cookies file can hold several accounts (Google's account
  switcher); pick each with its ``account_index`` — the ``N`` in
  ``photos.google.com/u/N/``.

Config (see registry wiring):
    secrets: google-photos.cookies_file   -> cookies_file
    config:  google-photos.accounts       -> accounts       (e.g. "0,1,2,3,4")
             google-photos.max_radius_km  -> max_radius_km
             google-photos.max_edge       -> max_edge
             google-photos.exclude_archived / exclude_videos / require_geo
             google-photos.max_pages
"""

from __future__ import annotations

import math
import os
from typing import Dict, List, Optional, Tuple

from ..base import BasePhotoProvider

try:  # gpwc requires Python 3.10+; degrade gracefully everywhere else.
    from gpwc import Client as _GpwcClient
    from gpwc import payloads as _gpwc_payloads

    _GPWC_IMPORT_ERROR: Optional[BaseException] = None
except Exception as exc:  # pragma: no cover - depends on interpreter/deps
    _GpwcClient = None
    _gpwc_payloads = None
    _GPWC_IMPORT_ERROR = exc


AccountSpec = Tuple[str, int]  # (cookies_path, account_index)


# ---------------------------------------------------------------------------
# Pure helpers (no network, unit-tested; safe on any Python version)
# ---------------------------------------------------------------------------

def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _normalize_latlon(coords) -> Optional[Tuple[float, float]]:
    """Coerce gpwc geo coordinates into (lat, lon) decimal degrees.

    Google returns coordinates as a 2-element list. Be defensive about two
    things the wire format doesn't guarantee for us:
      * E7 fixed-point integers (e.g. 447654321 -> 44.7654321), and
      * lat/lon ordering.
    Returns None if the value can't be made into a sane (lat, lon).
    """
    if not coords or len(coords) < 2:
        return None
    try:
        a = float(coords[0])
        b = float(coords[1])
    except (TypeError, ValueError):
        return None
    # E7 fixed-point -> degrees. Real E7 coordinates are ~9-digit integers, so
    # only rescale when a value is genuinely large; middling values (e.g. 999)
    # are implausible for either encoding and get rejected below.
    if abs(a) <= 180 and abs(b) <= 180:
        pass  # already decimal degrees
    elif abs(a) >= 1e5 or abs(b) >= 1e5:
        a /= 1e7
        b /= 1e7
    else:
        return None
    # Latitude is bounded to [-90, 90]; if the first value can't be a latitude
    # but the second can, they're swapped.
    if abs(a) > 90 and abs(b) <= 90:
        a, b = b, a
    if abs(a) > 90 or abs(b) > 180:
        return None
    return (a, b)


def _fife_url(base: Optional[str], max_edge: int) -> Optional[str]:
    """Build a display rendition from a FIFE base URL.

    FIFE (lh3.googleusercontent.com/...) URLs take a size directive after '='.
    Strip any existing directive and request a rendition that fits within
    ``max_edge`` on each side, preserving aspect ratio.
    """
    if not base:
        return None
    root = base.split("=", 1)[0]
    if not root:
        return None
    return f"{root}=w{max_edge}-h{max_edge}"


def _parse_account_specs(cookies_file: str, accounts: str) -> List[AccountSpec]:
    """Resolve configured cookies + accounts into concrete (path, index) specs.

    ``cookies_file`` is a comma-separated list of cookie file paths. Any single
    entry may pin its account index with a trailing ``@N`` (e.g.
    ``/etc/gp.cookies@2``).

    ``accounts`` is a comma-separated list of account indices to apply when a
    *single* cookies file holds a multi-login session (e.g. "0,1,2,3,4"). It is
    ignored when multiple files are given or when any entry pins its own index.

    Non-existent files are dropped. Order is preserved and duplicates removed.
    """
    entries: List[Tuple[str, Optional[int]]] = []
    for raw in (cookies_file or "").split(","):
        raw = raw.strip()
        if not raw:
            continue
        idx: Optional[int] = None
        if "@" in raw:
            path_part, _, idx_part = raw.rpartition("@")
            if path_part and idx_part.isdigit():
                raw, idx = path_part.strip(), int(idx_part)
        entries.append((os.path.expanduser(raw), idx))

    if not entries:
        return []

    specs: List[AccountSpec] = []
    single_unpinned = len(entries) == 1 and entries[0][1] is None
    if single_unpinned:
        path = entries[0][0]
        for tok in (accounts or "0").split(","):
            tok = tok.strip()
            if tok.isdigit():
                specs.append((path, int(tok)))
        if not specs:
            specs.append((path, 0))
    else:
        for path, idx in entries:
            specs.append((path, idx if idx is not None else 0))

    # Drop missing files, dedupe, preserve order.
    seen = set()
    resolved: List[AccountSpec] = []
    for path, idx in specs:
        key = (path, idx)
        if key in seen:
            continue
        seen.add(key)
        if os.path.isfile(path):
            resolved.append(key)
    return resolved


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------

class GooglePhotosProvider(BasePhotoProvider):
    """Search personal Google Photos libraries for POI images via gpwc."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It searches a library with the service's own search and keeps the photos "
            "taken near the place."
        ),
    }

    def __init__(
        self,
        cookies_file: Optional[str] = None,
        accounts: str = "0",
        max_radius_km=25.0,
        max_edge=1600,
        exclude_archived=True,
        exclude_videos=True,
        require_geo=True,
        max_pages=1,
        per_account_limit=100,
    ):
        self.cookies_file = cookies_file or ""
        self.accounts = accounts if accounts is not None else "0"
        self.max_radius_km = _as_float(max_radius_km, 25.0)
        self.max_edge = _as_int(max_edge, 1600)
        self.exclude_archived = _as_bool(exclude_archived, True)
        self.exclude_videos = _as_bool(exclude_videos, True)
        self.require_geo = _as_bool(require_geo, True)
        self.max_pages = max(1, _as_int(max_pages, 1))
        self.per_account_limit = max(1, _as_int(per_account_limit, 100))

        self._specs = _parse_account_specs(self.cookies_file, self.accounts)
        # (path, idx) -> Client | None. None means "tried and failed, skip".
        self._clients: Dict[AccountSpec, object] = {}
        self._warned_unavailable = False

    @property
    def name(self) -> str:
        return "google-photos"

    @property
    def available(self) -> bool:
        """True when the gpwc backend imported (i.e. Python 3.10+ with deps)."""
        return _GpwcClient is not None

    @property
    def configured(self) -> bool:
        """True when we can actually run: backend available + a real cookies file."""
        return self.available and bool(self._specs)

    # -- internal ----------------------------------------------------------

    def _warn_unavailable_once(self) -> None:
        if self._warned_unavailable:
            return
        self._warned_unavailable = True
        print(
            "google-photos provider unavailable: gpwc did not import "
            f"({_GPWC_IMPORT_ERROR}). Needs Python 3.10+ and "
            "requirements-google-photos.txt."
        )

    def _client_for(self, spec: AccountSpec):
        if spec in self._clients:
            return self._clients[spec]
        path, idx = spec
        client = None
        try:
            client = _GpwcClient(path, log_level="ERROR", account_index=idx)
        except Exception as exc:  # expired cookies, bad index, network, ...
            print(f"google-photos: account {idx} ({path}) unavailable: {exc}")
            client = None
        self._clients[spec] = client
        return client

    def _item_to_candidate(
        self,
        item,
        spec: AccountSpec,
        lat: Optional[float],
        lon: Optional[float],
    ) -> Optional[Dict]:
        if self.exclude_videos and getattr(item, "video_duration", None):
            return None
        if self.exclude_archived and getattr(item, "is_archived", False):
            return None

        url = _fife_url(getattr(item, "thumbnail_url", None), self.max_edge)
        if not url:
            return None

        geo = getattr(item, "geo_location", None)
        coords = _normalize_latlon(getattr(geo, "coordinates", None)) if geo else None

        distance = None
        if lat is not None and lon is not None:
            if coords is None:
                # No GPS on the item (screenshots/scans/receipts land here).
                if self.require_geo:
                    return None
            else:
                distance = _haversine_km(lat, lon, coords[0], coords[1])
                if distance > self.max_radius_km:
                    return None

        return {
            "url": url,
            "coords": coords,
            "distance": distance,
            "media_key": getattr(item, "media_key", None),
            "account": spec[1],
        }

    def _collect(
        self,
        spec: AccountSpec,
        query: str,
        lat: Optional[float],
        lon: Optional[float],
    ) -> List[Dict]:
        client = self._client_for(spec)
        if client is None:
            return []
        out: List[Dict] = []
        page_id = None
        for _ in range(self.max_pages):
            try:
                response = _gpwc_payloads.GetSearchPage(query=query, page_id=page_id).execute(client)
            except Exception as exc:
                print(f"google-photos: search failed for account {spec[1]}: {exc}")
                break
            data = getattr(response, "data", None)
            items = getattr(data, "items", None) or []
            for item in items:
                cand = self._item_to_candidate(item, spec, lat, lon)
                if cand is not None:
                    out.append(cand)
                    if len(out) >= self.per_account_limit:
                        return out
            page_id = getattr(data, "next_page_id", None)
            if not page_id:
                break
        return out

    def _gather(
        self,
        query: str,
        lat: Optional[float],
        lon: Optional[float],
    ) -> List[Dict]:
        if not self.available:
            self._warn_unavailable_once()
            return []
        if not self.configured or not query:
            return []

        candidates: List[Dict] = []
        for spec in self._specs:
            try:
                candidates.extend(self._collect(spec, query, lat, lon))
            except Exception:
                continue

        if lat is not None and lon is not None:
            geo_hits = [c for c in candidates if c["distance"] is not None]
            if geo_hits:
                geo_hits.sort(key=lambda c: c["distance"])
                candidates = geo_hits
            # else: fall back to Google-relevance order (only reachable when
            # require_geo is False, since geo-less items are dropped otherwise).

        # De-dupe by media_key, preserve order.
        seen = set()
        unique: List[Dict] = []
        for cand in candidates:
            key = cand.get("media_key")
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            unique.append(cand)
        return unique

    # -- PhotoProvider interface -------------------------------------------

    def search(
        self,
        query: str,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        category: Optional[str] = None,
    ) -> Optional[str]:
        candidates = self._gather(query, lat, lon)
        return candidates[0]["url"] if candidates else None

    def search_multiple(
        self,
        query: str,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        limit: int = 10,
    ) -> List[str]:
        candidates = self._gather(query, lat, lon)
        return [c["url"] for c in candidates[:limit]]
