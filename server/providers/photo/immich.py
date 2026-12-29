"""
Immich personal-photo provider for the Airstream banner.

Surfaces the family's *own* Airstream from a self-hosted Immich instance via
CLIP smart search, instead of generic stock photos. One search per account key
(Immich search only sees a key's own assets — partner-shared photos are
invisible — so every family member's key is queried), results are round-robin
interleaved across accounts and deduped by asset id.

The query is CLIP-tuned and provider-configured: ``search``/``search_multiple``
deliberately ignore the caller's query (and lat/lon — the banner shows the whole
library, not the current area). The chain hands one generic keyword query to
every provider, which is wrong for CLIP ranking; binding the CLIP query here
lets a mixed chain give each provider the query dialect it works best with.

With ``airstream_taken_after`` set to the day the trailer was bought, older
pictures are left out: what CLIP finds in them is other silver things.

Photos are served through the dashboard_server ``/api/immich-photo`` proxy
(Immich thumbnails need an API key header), so URLs are ``/api/immich-photo?id=<assetId>``.
    secrets: immich.endpoint, immich.token (comma-separated keys)
    config: photo.airstream_query, photo.airstream_taken_after, photo.airstream_size
"""

from __future__ import annotations

import json
import urllib.request
from itertools import zip_longest
from typing import Dict, List, Optional

from ..failures import say
from .base import BasePhotoProvider

DEFAULT_QUERY = "airstream outside shiny silver RV Camping"
DEFAULT_SIZE = 20  # per-key fetch size (smart search returns exactly this many)
# VIDEO assets longer than this are dropped — the banner rotates too fast for
# long clips and full-res playback files run tens of MB per minute.
DEFAULT_MAX_VIDEO_SECONDS = 60


def _as_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _duration_seconds(value) -> Optional[float]:
    """Immich asset duration → seconds. Handles 'H:MM:SS.mmm' strings and the
    raw millisecond numbers some responses carry; None if unparseable."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) / 1000.0
    s = str(value).strip()
    if ":" in s:
        try:
            secs = 0.0
            for part in s.split(":"):
                secs = secs * 60 + float(part)
            return secs
        except ValueError:
            return None
    try:
        return float(s) / 1000.0
    except ValueError:
        return None


class ImmichPhotoProvider(BasePhotoProvider):
    """Personal-library Airstream photos via Immich CLIP smart search."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": (
            "It finds photos by what they show, which is the judgement of the photo "
            "library's own picture model. With that model down it finds none."
        ),
    }

    def __init__(
        self,
        endpoint: Optional[str] = None,
        api_key: Optional[str] = None,
        query: Optional[str] = None,
        taken_after: Optional[str] = None,
        size=DEFAULT_SIZE,
        max_video_seconds=DEFAULT_MAX_VIDEO_SECONDS,
        timeout=15,
    ):
        self.endpoint = (endpoint or "").rstrip("/")
        # One key per family member — Immich search only sees a key's own assets.
        self.api_keys = [k.strip() for k in (api_key or "").split(",") if k.strip()]
        self.query = query or DEFAULT_QUERY
        self.taken_after = taken_after
        self.size = _as_int(size, DEFAULT_SIZE)
        self.max_video_seconds = _as_int(max_video_seconds, DEFAULT_MAX_VIDEO_SECONDS)
        self.timeout = _as_int(timeout, 15)
        self._owners: Optional[Dict[str, str]] = None  # ownerId -> profile name

    @property
    def name(self) -> str:
        return "immich"

    @property
    def configured(self) -> bool:
        return bool(self.endpoint and self.api_keys)

    # -- Immich HTTP -------------------------------------------------------

    def _api_base(self) -> str:
        return self.endpoint if self.endpoint.endswith("/api") else self.endpoint + "/api"

    def _smart_search(self, query: str, size: int,
                      api_key: Optional[str] = None) -> List[Dict]:
        """One CLIP smart-search call for one account key → asset dicts."""
        url = f"{self._api_base()}/search/smart"
        # No "type" filter: CLIP also ranks video thumbnails, so short clips and
        # live/motion photos surface alongside stills (handled in search_multiple).
        payload = {
            "query": query,
            "size": int(size),
        }
        if self.taken_after:
            payload["takenAfter"] = self.taken_after
        body = json.dumps(payload).encode()
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("x-api-key", api_key or "")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode())
        except Exception as e:
            say("immich: search", e, "none of its pictures")
            return []
        # SearchResponseDto: {"assets": {"items": [...], ...}, ...}
        return (((payload or {}).get("assets") or {}).get("items")) or []

    def _owner_map(self) -> Dict[str, str]:
        """ownerId -> Immich profile name (each person's, and a shared one), one
        /users/me call per key, fetched once per provider instance. (Mirrored
        in the POI provider — keep in sync.)"""
        if self._owners is None:
            owners: Dict[str, str] = {}
            for key in self.api_keys:
                req = urllib.request.Request(f"{self._api_base()}/users/me")
                req.add_header("x-api-key", key or "")
                try:
                    with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                        user = json.loads(resp.read().decode())
                except Exception as e:
                    say("immich: whose key", e, "its pictures have no name")
                    continue
                if user.get("id") and user.get("name"):
                    owners[user["id"]] = str(user["name"]).strip()
            self._owners = owners
        return self._owners

    def _owner_name(self, asset: Dict) -> Optional[str]:
        return self._owner_map().get(asset.get("ownerId") or "")

    # -- PhotoProvider interface --------------------------------------------

    def search_multiple(self, query: str, lat: Optional[float] = None,
                        lon: Optional[float] = None, limit: int = 10) -> List[Dict]:
        """Top Airstream photos across all accounts as photo objects.

        Ignores the caller's query/lat/lon (see module docstring) — uses the
        provider-configured CLIP query over the whole library. Returns
        ``{"url", "source"}`` dicts like the wikimedia provider (the banner
        frontend reads ``url`` and shows ``source`` as the attribution chip).
        """
        if not self.configured:
            return []
        per_key = max(self.size, _as_int(limit, DEFAULT_SIZE))
        per_key_results = [
            self._smart_search(self.query, per_key, api_key=key)
            for key in self.api_keys
        ]
        # Round-robin across accounts before dedup: first-seen on a concatenated
        # list would let one account's top hits fill the whole limit and hide the
        # other members' partner-invisible assets. CLIP order holds per account.
        photos: List[Dict] = []
        seen = set()
        for rank in zip_longest(*per_key_results):
            for asset in rank:
                aid = (asset or {}).get("id")
                if not aid or aid in seen:
                    continue
                seen.add(aid)
                entry = self._to_photo(asset)
                if entry is None:
                    continue
                photos.append(entry)
                if len(photos) >= limit:
                    return photos
        return photos

    def _to_photo(self, asset: Dict) -> Optional[Dict]:
        """Asset → banner entry, or None to drop it.

        The thumbnail proxy serves the poster for every kind. Playable media
        additionally carries video_url (the /api/immich-video proxy): VIDEO
        assets play themselves (dropped when longer than max_video_seconds or
        of unknown length); live/motion photos play their linked clip.
        """
        aid = asset.get("id")
        # Attribution chip shows whose library the photo came from.
        entry = {"url": f"/api/immich-photo?id={aid}",
                 "source": self._owner_name(asset) or self.name}
        if asset.get("type") == "VIDEO":
            duration = _duration_seconds(asset.get("duration"))
            if duration is None or duration > self.max_video_seconds:
                return None
            entry["video_url"] = f"/api/immich-video?id={aid}"
        elif asset.get("livePhotoVideoId"):
            entry["video_url"] = f"/api/immich-video?id={asset['livePhotoVideoId']}"
        return entry

    def search(self, query: str, lat: Optional[float] = None,
               lon: Optional[float] = None,
               category: Optional[str] = None) -> Optional[str]:
        results = self.search_multiple(query, lat, lon, limit=1)
        return results[0]["url"] if results else None
