"""
Immich personal-photo POI provider.

Turns geotagged photos from a self-hosted Immich instance (a shared family
account holding all members' libraries) into POIs to revisit — a photo you took
at a place becomes a place pin with that photo attached. It selects **people**
and **landscape** photos via Immich's CLIP smart search (two calls, each already
spanning everyone's shared photos), then keeps only those taken within the search
radius of the current location (every asset carries EXIF lat/lon).

These POIs deliberately bypass the LLM discovery/ranking/enrichment path — they're
already curated by being your own photos. The photo is served through the
dashboard_server ``/api/immich-photo`` proxy (Immich thumbnails need an API key),
so ``photo_url`` is pre-set here and survives the pipeline's photo-fetch pass.

Integration: instantiated out-of-band and interleaved into the activities feed by
``server/spool/feeds.py`` — it is not added to the ``[poi] sources`` category chain.

Auth: one or more Immich API keys (``x-api-key``). Immich's search API only
returns each key's **own** assets — partner-shared photos are invisible to it —
so pass *every* family member's key (comma-separated) to cover everyone's
libraries, including recent photos. A single family/archive key alone sees only
its own (often historical) assets.
    secrets: immich.endpoint, immich.token (comma-separated keys)
"""

from __future__ import annotations

import base64
import bisect
import json
import math
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from typing import Dict, List, Optional

from ..failures import say
from .base import BasePOIProvider

MEMORY_CATEGORY = "memory"
_KM_PER_MILE = 1.609344

# Recency weighting: a photo's selection weight halves every this-many years, so
# recent photos dominate the pick with a naturally thinning tail of older ones.
# Smaller = more recent-heavy; larger = a fatter tail.
DEFAULT_HALF_LIFE_YEARS = 2.0

# Fixed photo area: listing pages per account key (1000 photos each, newest
# first). A bound for when no state is known and the whole library is listed.
_AREA_PAGE_SIZE = 1000
_AREA_MAX_PAGES = 30

# Who is in a photo that only a CLIP search found is asked for photo by photo:
# so many at once, and no longer than this for one search. What is left is
# asked at the next one, since an answer is kept for a day.
_PEOPLE_AT_ONCE = 8
_PEOPLE_SECONDS = 20
_PEOPLE_KEPT_SECONDS = 86400
_PEOPLE_KEPT_MOST = 20000
_people_kept: Dict[tuple, tuple] = {}  # (endpoint, asset id) -> (when, people)
_people_lock = threading.Lock()


def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_area(latitude, longitude, radius_miles):
    """(lat, lon, radius_miles) of the fixed photo area, or None if any of the
    three is missing or not a usable number."""
    try:
        area = (float(latitude), float(longitude), float(radius_miles))
    except (TypeError, ValueError):
        return None
    lat, lon, radius = area
    if not all(math.isfinite(v) for v in area):
        return None
    if abs(lat) > 90 or abs(lon) > 180 or radius <= 0:
        return None
    return area


def _as_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class ImmichPOIProvider(BasePOIProvider):
    """Surface personal Google-Photos-style memories from Immich as POIs."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": (
            "It finds photos by what they show, which is the judgement of the photo "
            "library's own picture model. With that model down it finds none."
        ),
    }

    DEFAULT_PEOPLE_TERMS = "portrait, people, family, group of people, candid"
    DEFAULT_LANDSCAPE_TERMS = "landscape, mountains, lake, forest, sunset, beach, canyon"

    def __init__(
        self,
        endpoint: Optional[str] = None,
        api_key: Optional[str] = None,
        max_radius_km=40,
        people_terms: Optional[str] = None,
        landscape_terms: Optional[str] = None,
        people_limit=1000,
        landscape_limit=1000,
        timeout=15,
        recency_half_life=DEFAULT_HALF_LIFE_YEARS,
        dedup_km=0.25,
        dedup_per="hour",
        min_detail=0.07,
        family_names=None,
        family_match="faces",
        area_latitude=None,
        area_longitude=None,
        area_radius_miles=None,
        people_ratio=0,
        now=None,
    ):
        self.endpoint = (endpoint or "").rstrip("/")
        # One key per family member — Immich search only sees a key's own assets.
        self.api_keys = [k.strip() for k in (api_key or "").split(",") if k.strip()]
        # Drop featureless photos (blank walls, solid colors, accidental shots):
        # thumbhash header AC-scale sum below this is near-uniform. 0 disables.
        self.min_detail = _as_float(min_detail, 0.07)
        self.max_radius_km = _as_float(max_radius_km, 40.0)
        # Optional fixed photo area; only applies while the dashboard is in it.
        self.area = _parse_area(area_latitude, area_longitude, area_radius_miles)
        self.people_terms = people_terms or self.DEFAULT_PEOPLE_TERMS
        self.landscape_terms = landscape_terms or self.DEFAULT_LANDSCAPE_TERMS
        # CLIP ranks the whole state-scoped library; a shallow topK gets
        # crowded out by the home metro's photo volume and leaves nothing
        # within drive range of a campsite. Depth is cheap (vector topK).
        self.people_limit = _as_int(people_limit, 1000)
        self.landscape_limit = _as_int(landscape_limit, 1000)
        self.timeout = _as_int(timeout, 15)
        # Recency-weighted selection (exponential decay by age) + de-clustering.
        self.recency_half_life = _as_float(recency_half_life, DEFAULT_HALF_LIFE_YEARS)
        self.dedup_km = _as_float(dedup_km, 0.25)
        # De-cluster granularity: "hour" keeps one photo per spot per hour
        # (distinct moments of a camp day each surface; burst shots collapse),
        # "day" one per photo-day, "year" one per visit-year, "spot" the old
        # newest-only-per-location behavior.
        self.dedup_per = (dedup_per or "hour").lower()
        # Photos with people in them for each one without (4 = four to one), as
        # far as the pool has them. 0: no preference. The fixed area's listing
        # says who is in a photo; for any other pool each photo is asked for
        # (_ask_who_is_in).
        self.people_ratio = max(0.0, _as_float(people_ratio, 0.0))
        self.now = now  # injectable for tests; else datetime.now(utc) at call time
        self._owners: Optional[Dict[str, str]] = None  # ownerId -> profile name
        # "Family in the photo" = Immich face recognition found someone in it.
        # family_match: "faces" (default) — any detected face counts, since the
        # library is the family's own and its faces may not be named yet;
        # "named" — only people given a name in Immich.
        # family_names (comma-separated) restricts it further to those names.
        self.family_names = {n.strip().lower() for n in (family_names or "").split(",")
                             if n.strip()}
        self.family_match = (family_match or "faces").strip().lower()
        self._asset_keys: Dict[str, str] = {}             # asset id -> key that found it
        self._family_cache: Dict[str, Optional[bool]] = {}

    @property
    def name(self) -> str:
        return "immich"

    @property
    def configured(self) -> bool:
        return bool(self.endpoint and self.api_keys)

    def supports_category(self, category: str) -> bool:
        # Integrated out-of-band (interleaved in feeds), never via the category
        # chain — so if it were ever added to [poi] sources it stays inert there.
        return category == MEMORY_CATEGORY

    # -- Immich HTTP -------------------------------------------------------

    def _api_base(self) -> str:
        return self.endpoint if self.endpoint.endswith("/api") else self.endpoint + "/api"

    def _smart_search(self, query: str, size: int,
                      state: Optional[str] = None, city: Optional[str] = None,
                      api_key: Optional[str] = None) -> List[Dict]:
        """One CLIP smart-search call for one account key → asset dicts.

        CLIP ranks globally, so without a geo scope the top results are dominated
        by wherever you have the most photos. Passing state/city (Immich's own
        reverse-geocoded values) scopes the ranking to the current region, which
        is what makes local photos actually surface.
        """
        url = f"{self._api_base()}/search/smart"
        payload = {
            "query": query,
            "size": int(size),
            "type": "IMAGE",
            "withExif": True,
        }
        if state:
            payload["state"] = state
        if city:
            payload["city"] = city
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

    def _list_photos(self, state: Optional[str], api_key: str) -> List[Dict]:
        """Every photo of one account key (newest first), scoped to a state.

        Used for the fixed photo area, where a CLIP search's topK would leave
        out photos. Stops at the first failed page, keeping what it has.
        """
        assets: List[Dict] = []
        page = 1
        for _ in range(_AREA_MAX_PAGES):
            payload = {"type": "IMAGE", "withExif": True,
                       "size": _AREA_PAGE_SIZE, "page": page}
            if state:
                payload["state"] = state
            if self.people_ratio > 0:
                payload["withPeople"] = True
            req = urllib.request.Request(f"{self._api_base()}/search/metadata",
                                         data=json.dumps(payload).encode(), method="POST")
            req.add_header("x-api-key", api_key or "")
            req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    found = (json.loads(resp.read().decode()) or {}).get("assets") or {}
                assets += found.get("items") or []
                page = int(found.get("nextPage") or 0)
            except Exception as e:
                say("immich: search by date", e, "the pictures found so far")
                break
            if not page:
                break
        return assets

    def _asset_detail(self, asset_id: str) -> Optional[Dict]:
        """``GET /assets/{id}`` — the full AssetResponseDto, which (unlike a
        search hit) carries ``people`` from face recognition. Tries the key
        whose search surfaced the asset first, then the others; None if no
        key can read it."""
        keys = list(self.api_keys)
        own = self._asset_keys.get(asset_id)
        if own in keys:
            keys.remove(own)
            keys.insert(0, own)
        failed = None
        for key in keys:
            req = urllib.request.Request(f"{self._api_base()}/assets/{asset_id}")
            req.add_header("x-api-key", key or "")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    detail = json.loads(resp.read().decode())
            except Exception as e:
                failed = e
                continue
            if isinstance(detail, dict):
                return detail
        if failed:
            say("immich: a picture's details", failed, "none of the keys gets them")
        return None

    def preview(self, asset_id: str) -> Optional[bytes]:
        """The photo as Immich's preview JPEG (about 1440 px), for captioning.
        Tries the key whose search surfaced the asset first; None if no key
        can read it."""
        keys = list(self.api_keys)
        own = self._asset_keys.get(asset_id)
        if own in keys:
            keys.remove(own)
            keys.insert(0, own)
        failed = None
        for key in keys:
            req = urllib.request.Request(
                f"{self._api_base()}/assets/{asset_id}/thumbnail?size=preview")
            req.add_header("x-api-key", key or "")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = resp.read()
            except Exception as e:
                failed = e
                continue
            if data:
                return data
        if failed:
            say("immich: a file", failed, "none of the keys gets it")
        return None

    def _is_family(self, person: Dict) -> bool:
        if person.get("isHidden"):
            return False
        name = str(person.get("name") or "").strip()
        if self.family_names:
            return name.lower() in self.family_names
        if self.family_match == "named":
            return bool(name)
        return True  # "faces": anyone Immich detected

    def has_family_in(self, asset_id: Optional[str]) -> Optional[bool]:
        """Does Immich see a family member in this photo (see family_match)?

        True / False from the asset's ``people`` list; None when the asset
        could not be fetched (so callers can treat "unknown" apart from
        "scenery"). One lookup per asset per provider instance.
        """
        if not asset_id or not self.configured:
            return None
        if asset_id not in self._family_cache:
            detail = self._asset_detail(asset_id)
            if detail is None:
                self._family_cache[asset_id] = None
            else:
                people = detail.get("people") or []
                self._family_cache[asset_id] = any(
                    self._is_family(pp) for pp in people if isinstance(pp, dict))
        return self._family_cache[asset_id]

    def _owner_map(self) -> Dict[str, str]:
        """ownerId -> Immich profile name (each person's, and a shared one), one
        /users/me call per key, fetched once per provider instance. (Mirrored
        in the photo provider — keep in sync.)"""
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

    def _ask_who_is_in(self, pois: List[Dict]) -> None:
        """Set has_people on the photos whose search did not say who is in them.

        A CLIP search's hits come without the people Immich recognised, so each
        photo is asked for by itself, newest first, a few at a time and for
        _PEOPLE_SECONDS at most. A photo with no answer by then goes without
        one, and is picked as one without people.
        """
        now = time.time()
        with _people_lock:
            known = {key: people for key, (when, people) in _people_kept.items()
                     if key[0] == self.endpoint and now - when < _PEOPLE_KEPT_SECONDS}

        def tell(poi: Dict, people: List) -> None:
            poi["has_people"] = any(self._is_family(p) for p in people if isinstance(p, dict))

        ask = []
        for poi in sorted((p for p in pois if "has_people" not in p), key=self._recency_key):
            people = known.get((self.endpoint, poi["asset_id"]))
            if people is None:
                ask.append(poi)
            else:
                tell(poi, people)
        if not ask:
            return

        def look(poi: Dict):
            detail = self._asset_detail(poi["asset_id"])
            return None if detail is None else (detail.get("people") or [])

        pool = ThreadPoolExecutor(max_workers=_PEOPLE_AT_ONCE)
        try:
            asked = {pool.submit(look, poi): poi for poi in ask}
            done, _ = wait(asked, timeout=_PEOPLE_SECONDS)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        found = {}
        for future in done:
            people = None if future.exception() else future.result()
            if people is not None:
                tell(asked[future], people)
                found[(self.endpoint, asked[future]["asset_id"])] = (now, people)
        with _people_lock:
            if len(_people_kept) + len(found) > _PEOPLE_KEPT_MOST:
                _people_kept.clear()
            _people_kept.update(found)

    # -- asset -> POI ------------------------------------------------------

    @staticmethod
    def _detail(asset: Dict) -> float:
        """Detail score from the asset's thumbhash header (l+p+q AC scales).

        Near-uniform photos (blank walls, solid colors) score ~0; real photos
        score ~0.1+. Free — thumbhash ships in every search result, no fetch.
        Returns a high value when thumbhash is missing so nothing is wrongly cut.
        """
        th = asset.get("thumbhash")
        if not th:
            return 1.0
        try:
            b = base64.b64decode(th + "=" * (-len(th) % 4))
            h24 = b[0] | (b[1] << 8) | (b[2] << 16)
            h16 = b[3] | (b[4] << 8)
            l = ((h24 >> 18) & 31) / 31
            p = ((h16 >> 3) & 63) / 63
            q = ((h16 >> 9) & 63) / 63
            return l + p + q
        except Exception:
            return 1.0

    @staticmethod
    def _asset_latlon(asset: Dict):
        exif = asset.get("exifInfo") or {}
        lat, lon = exif.get("latitude"), exif.get("longitude")
        if lat is None or lon is None:
            return None
        try:
            return float(lat), float(lon)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _asset_name(asset: Dict) -> str:
        exif = asset.get("exifInfo") or {}
        desc = (asset.get("description") or exif.get("description") or "").strip()
        if desc:
            return desc[:120]
        place = ", ".join(p for p in (exif.get("city"), exif.get("state")) if p)
        return place or "A photo from here"

    @staticmethod
    def _asset_ratio(asset: Dict) -> Optional[float]:
        """The photo's width over its height as it is shown, or None. EXIF
        gives the sensor's size; orientations 5 to 8 turn it on its side."""
        exif = asset.get("exifInfo") or {}
        try:
            width = float(exif.get("exifImageWidth") or 0)
            height = float(exif.get("exifImageHeight") or 0)
        except (TypeError, ValueError):
            return None
        if width <= 0 or height <= 0:
            return None
        if str(exif.get("orientation") or "").strip() in ("5", "6", "7", "8"):
            width, height = height, width
        return round(width / height, 3)

    @staticmethod
    def _asset_taken(asset: Dict):
        """Capture datetime (tz-aware) from EXIF, or None."""
        exif = asset.get("exifInfo") or {}
        dt_str = (exif.get("dateTimeOriginal") or asset.get("localDateTime")
                  or asset.get("fileCreatedAt"))
        if not dt_str:
            return None
        try:
            dt = datetime.fromisoformat(str(dt_str).replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    def _to_poi(self, asset: Dict, lat: float, lon: float, now: datetime) -> Optional[Dict]:
        coords = self._asset_latlon(asset)
        asset_id = asset.get("id")
        if not coords or not asset_id:
            return None
        a_lat, a_lon = coords
        taken = self._asset_taken(asset)
        age_years = (max(0.0, (now - taken).total_seconds() / (365.25 * 86400))
                     if taken else None)
        year = taken.year if taken else None
        day = taken.date().isoformat() if taken else None
        hour = taken.strftime("%Y-%m-%dT%H") if taken else None
        base = self._asset_name(asset)
        name = f"{base} · {year}" if year else base
        extra = {}
        # Live/motion photos (e.g. Pixel .MP.jpg) carry their extracted clip as
        # a linked asset — pass it along so the spotlight can play it.
        live_id = asset.get("livePhotoVideoId")
        if live_id:
            extra["video_url"] = f"/api/immich-video?id={live_id}"
        # Its shape, for a screen that fits photos to places of several shapes
        ratio = self._asset_ratio(asset)
        if ratio:
            extra["ratio"] = ratio
        # Listed with withPeople: who Immich's face recognition found
        if self.people_ratio > 0 and isinstance(asset.get("people"), list):
            extra["has_people"] = any(
                self._is_family(p) for p in asset["people"] if isinstance(p, dict))
        return self._make_poi(
            name=name,
            lat=a_lat, lon=a_lon, category=MEMORY_CATEGORY,
            center_lat=lat, center_lon=lon,
            source="immich",
            # Attribution chip shows whose library the photo came from.
            photo_source=self._owner_name(asset) or "immich",
            photo_url=f"/api/immich-photo?id={asset_id}",
            is_memory=True, asset_id=asset_id,
            age_years=age_years, year=year, day=day, hour=hour,
            **extra,
        )

    # -- POIProvider -------------------------------------------------------

    def _dedup_key(self, c: Dict):
        """Time bucket a photo competes in for its dedup radius (see dedup_per)."""
        if self.dedup_per == "spot":
            return None
        if self.dedup_per == "year":
            return c.get("year")
        if self.dedup_per == "day":
            return c.get("day") or c.get("year")
        return c.get("hour") or c.get("day") or c.get("year")

    def _decluster(self, cands: List[Dict], key=None) -> List[Dict]:
        """Drop near-duplicate spots (within dedup_km), keeping the newest photo
        per (location, time-bucket). Returned newest-first.

        Time-bucketed dedup matters at revisited places: a campground the
        family returns to every summer holds years of photos within one dedup
        radius, and location-only dedup would collapse them all into a single
        tile. The default "hour" bucket surfaces each distinct moment of a
        camp day (morning hike, evening campfire) while collapsing burst
        shots — undated photos share one bucket per spot. `key` replaces
        newest-first as the order photos are kept and returned in.
        """
        ordered = sorted(cands, key=key or self._recency_key)
        if self.dedup_km <= 0:
            return ordered
        dedup_mi = self.dedup_km / _KM_PER_MILE
        kept: List[Dict] = []
        coords_by_bucket: Dict = {}
        for c in ordered:
            coords = coords_by_bucket.setdefault(self._dedup_key(c), [])
            if all(self._calculate_distance(c["lat"], c["lon"], la, lo) >= dedup_mi
                   for la, lo in coords):
                kept.append(c)
                coords.append((c["lat"], c["lon"]))
        return kept

    @staticmethod
    def _recency_key(c: Dict):
        # Newest first; undated sink to the end; ties broken by proximity.
        age = c.get("age_years")
        return (age is None, age if age is not None else 0.0, c.get("distance_miles", 1e9))

    def _recency_weight(self, c: Dict, undated_age: float) -> float:
        if self.recency_half_life <= 0:
            return 1.0
        age = c.get("age_years")
        if age is None:
            age = undated_age
        return 0.5 ** (age / self.recency_half_life)

    def _select_recency_weighted(self, cands: List[Dict], limit: int) -> List[Dict]:
        """Pick `limit` photos weighted toward recent, with a thinning tail.

        Each photo's weight decays exponentially with age (half every
        recency_half_life years). We then systematically sample the pool
        proportional to cumulative weight, so most picks land in the recent
        (high-weight) region and a few fall in the sparse older tail — the shape
        emerges from the decay curve, not a fixed quota. Deterministic.
        """
        return self._weighted_pick(self._decluster(cands), limit)

    def _weighted_pick(self, pool: List[Dict], limit: int) -> List[Dict]:
        """The sampling above, on a pool already de-clustered and newest-first."""
        n = min(limit, len(pool)) if limit else len(pool)
        if n <= 0:
            return []
        if n >= len(pool):
            return pool

        oldest = max((c["age_years"] for c in pool if c.get("age_years") is not None),
                     default=0.0)
        weights = [self._recency_weight(c, oldest + 5.0) for c in pool]
        total = sum(weights)
        if total <= 0:
            return pool[:n]

        cum, running = [], 0.0
        for w in weights:
            running += w
            cum.append(running)

        chosen = set()
        for k in range(n):
            target = total * (k + 0.5) / n
            j = min(bisect.bisect_left(cum, target), len(pool) - 1)
            if j in chosen:  # collision: nudge to the nearest unused index
                lo, hi = j - 1, j + 1
                while lo >= 0 or hi < len(pool):
                    if hi < len(pool) and hi not in chosen:
                        j = hi
                        break
                    if lo >= 0 and lo not in chosen:
                        j = lo
                        break
                    lo -= 1
                    hi += 1
            chosen.add(j)
        return [pool[j] for j in sorted(chosen)]  # newest-first order

    def _select_people_first(self, cands: List[Dict], limit: int) -> List[Dict]:
        """Recency-weighted pick with people_ratio photos of people per other one.

        Of one moment at one spot the photo with people is kept. Each kind is
        picked as usual; when one runs short the other fills its place. The
        fewer kind is spread evenly through the result, since the spotlight
        steps through the list in order.
        """
        pool = self._decluster(cands, key=lambda c: (
            not c.get("has_people"), self._recency_key(c)))
        people = [c for c in pool if c.get("has_people")]
        others = [c for c in pool if not c.get("has_people")]
        n = min(limit, len(pool)) if limit else len(pool)
        n_others = min(round(n / (self.people_ratio + 1)), len(others))
        n_people = min(n - n_others, len(people))
        n_others = n - n_people
        placed = []
        for kind, count in ((people, n_people), (others, n_others)):
            if count:
                placed += [((i + 0.5) / count, c)
                           for i, c in enumerate(self._weighted_pick(kind, count))]
        return [c for _, c in sorted(placed, key=lambda x: x[0])]

    def in_fixed_area(self, lat, lon) -> bool:
        """True when a fixed photo area is configured and (lat, lon) is in it."""
        if self.area is None or lat is None or lon is None:
            return False
        a_lat, a_lon, radius = self.area
        return self._calculate_distance(a_lat, a_lon, lat, lon) <= radius

    def candidates(self, lat: float, lon: float, radius_meters: int = 40000,
                   state: Optional[str] = None, city: Optional[str] = None) -> List[Dict]:
        """All personal photos with GPS within the radius, deduped by asset id,
        as POI dicts. This is the raw pool — used both for the memory tiles and
        for matching personal photos onto nearby OSM/LLM POIs.

        While (lat, lon) is inside the fixed photo area, the pool is every
        photo in that circle instead, whatever the radius limits say.
        Distances are always from (lat, lon)."""
        if not self.configured or lat is None or lon is None:
            return []

        now = self.now or datetime.now(timezone.utc)
        radius_mi = self.max_radius_km / _KM_PER_MILE
        if radius_meters:
            radius_mi = min(radius_mi, radius_meters / 1609.34)
        fixed_area = self.in_fixed_area(lat, lon)

        # Search every account key — each only sees its own owned assets, so this
        # is how everyone's (incl. recent, partner-shared-in-UI) photos surface.
        assets: List[Dict] = []
        listed = set()  # the photos whose listing says who is in them
        for key in self.api_keys:
            found = self._list_photos(state, key) if fixed_area else []
            listed.update(a["id"] for a in found if a.get("id"))
            if not found:  # normal case, or the area listing came back empty
                found = (self._smart_search(self.people_terms, self.people_limit, state, city, key)
                         + self._smart_search(self.landscape_terms, self.landscape_limit, state, city, key))
            for asset in found:
                if asset.get("id"):
                    # Remember which key can read this asset (for /assets/{id}).
                    self._asset_keys.setdefault(asset["id"], key)
            assets += found

        # Only the owner's key is told who is in a photo; the same photo listed
        # for a partner has an empty people list. Any listing with people counts.
        peopled = {a["id"]: a["people"] for a in assets
                   if a.get("id") and a.get("people")}

        seen = set()
        pois: List[Dict] = []
        for asset in assets:
            aid = asset.get("id")
            if not aid or aid in seen:
                continue
            seen.add(aid)
            if aid in peopled:
                asset = {**asset, "people": peopled[aid]}
            elif aid not in listed:
                # A search's hit: no people named is no answer, not "nobody"
                asset = {k: v for k, v in asset.items() if k != "people"}
            if self.min_detail > 0 and self._detail(asset) < self.min_detail:
                continue  # featureless (blank/solid-color) — skip
            poi = self._to_poi(asset, lat, lon, now)
            if poi is None:
                continue
            if fixed_area:
                in_range = self.in_fixed_area(poi["lat"], poi["lon"])
            else:
                in_range = poi.get("distance_miles", 1e9) <= radius_mi
            if in_range:
                pois.append(poi)
        if self.people_ratio > 0:
            self._ask_who_is_in(pois)
        return pois

    def select(self, pool: List[Dict], limit: int) -> List[Dict]:
        """Recency-weighted, de-clustered pick from a candidate pool."""
        if self.people_ratio > 0 and any("has_people" in c for c in pool):
            return self._select_people_first(pool, limit)
        return self._select_recency_weighted(pool, limit)

    def search(self, lat: float, lon: float, category: str = MEMORY_CATEGORY,
               radius_meters: int = 40000, limit: int = 20,
               state: Optional[str] = None, city: Optional[str] = None) -> List[Dict]:
        return self.select(self.candidates(lat, lon, radius_meters, state, city), limit)
