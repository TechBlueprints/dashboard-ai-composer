"""
The photo wall's feed: many more of the family's photos of the area.

The activities feed weaves forty of the family's photos into the places
nearby. A second display that shows photos and little else (the LCARS
board, frontend/src/lcars/LcarsBoardPane.tsx) has room for far more, so this
feed gives it up to ``poi.photo_wall_limit`` of them (1000 on the travel
dashboard), from the same pool and by the same selection: the photos Immich
has from around here, or from the fixed photo area, today's park first.

It streams. A thousand photos cannot be named from the map before anything
is shown. So:

1. The fetch lists the photos and writes them at once, each under a quick
   name (its Disney park, or "Family photo"), or the name the map gave it on
   an earlier list. That takes as long as Immich takes to list them.
2. A thread then goes down the list a dozen at a time: it names them from
   the map (feeds._name_memory_tiles) and writes the feed again. The screen
   shows the list in the same order.

The photos have no captions. Until the evening of 2026-12-24 the thread also
had each photo captioned by the house LLM, and the board drew the caption
under the picture. The owner: "Drop the captioning. It's not working for
us." So a photo has no ``description``: the place text the naming step
leaves in that field is not published either. The captions written until
then stay in photo-captions.json, which the activities feed still uses for
its own family photos (``poi.caption_photos``).

Feed data::

    {"location_name": "...", "matching": 4210, "limit": 1000, "pending": 688,
     "photos": [{"id", "name", "category": "memory", "lat", "lon", "year",
                 "photo_url", "photo_source", "is_memory": true,
                 "video_url"?, "ratio"?, "named"?, "osm_tag"?}, ...]}

``pending`` is how many are still to be named from the map. After a restart
a list left unfinished is taken up again (AreaPhotos.policy).
"""

from __future__ import annotations

import random
import threading
import time
from datetime import date
from typing import Dict, List, Optional

from .policy import RefreshPolicy

FEED = "area-photos"
DEFAULT_POLICY = "time=12h, distance=1mi, motion=stopped, daily=true"

# Photos named between two writes of the feed.
BATCH = 12
# The feed is not written more often than this while the thread works.
WRITE_EVERY_SECONDS = 30


def quick_name(poi: Dict) -> str:
    """A photo's name before the map has been asked: its Disney park, or
    just "Family photo", because Immich's own place names are often wrong."""
    from providers.poi.parks import park_at
    place = park_at(poi.get("lat"), poi.get("lon")) or "Family photo"
    return f"{place} · {poi['year']}" if poi.get("year") else place


def entry(poi: Dict) -> Dict:
    """One photo as the feed has it."""
    out = {
        "id": poi.get("asset_id"),
        "name": poi.get("name", "") if poi.get("_named") else quick_name(poi),
        "category": "memory",
        "lat": poi.get("lat"),
        "lon": poi.get("lon"),
        "year": poi.get("year"),
        "photo_url": poi.get("photo_url"),
        "photo_source": poi.get("photo_source", "immich"),
        "is_memory": True,
    }
    if poi.get("_named"):
        out["named"] = True
        if poi.get("osm_tag"):
            out["osm_tag"] = poi["osm_tag"]
    for key in ("video_url", "ratio"):
        if poi.get(key):
            out[key] = poi[key]
    return out


class _Policy(RefreshPolicy):
    """The feed's own policy, and two things more: nothing is due while the
    thread is at work, and a list a restart left unfinished is due at once."""

    def __init__(self, inner, owner: "AreaPhotos"):
        self._inner = inner
        self._owner = owner

    @property
    def spec(self) -> str:
        return getattr(self._inner, "spec", "")

    def needs_refresh(self, envelope: Optional[Dict]) -> bool:
        if self._owner.working():
            return False
        if (envelope is not None and not self._owner.started
                and (envelope.get("data") or {}).get("pending")):
            return True
        return self._inner.needs_refresh(envelope)

    def __repr__(self):
        return f"AreaPhotosPolicy({self._inner!r})"


class AreaPhotos:
    """The feed's fetch, and the thread that fills the list in."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.started = False       # a list was started by this process
        self._gen = 0              # a newer list ends the thread of an older one
        self._thread: Optional[threading.Thread] = None

    def working(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def policy(self, inner) -> RefreshPolicy:
        return _Policy(inner, self)

    # ------------------------------------------------------------------ fetch

    def fetch(self):
        from . import feeds as F
        ctx = self.ctx
        lat, lon = ctx.anchor_latlon()
        if lat is None or ctx.moving_too_fast():
            return None
        if self.working():
            return None
        limit = ctx.config.get_int("poi.photo_wall_limit", 0)
        if limit <= 0:
            return None

        provider, pool, _ = F._immich_pool(ctx, lat, lon)
        if not provider or not pool:
            return None
        if F._in_fixed_photo_area(provider, lat, lon):
            parks = F._todays_parks(ctx, provider, lat, lon)
            picked = F._select_todays_parks_first(provider, pool, limit, parks)
        else:
            picked = provider.select(F._filter_by_distance(ctx, pool, lat, lon), limit)
        if not picked:
            return None
        # The selection comes grouped (today's park, then the rest) and newest
        # first. The screen goes down the list, so mix it: the same order all
        # day, so that the photos are named in the order they are shown.
        picked = list(picked)
        random.Random(date.today().isoformat()).shuffle(picked)

        self._known(picked)
        meta = {
            "location_name": (ctx.reverse_geocode(lat, lon)
                              or ctx.manual_location_name or ""),
            "matching": len(pool),
            "limit": limit,
        }
        source = {"provider": "immich", "lat": lat, "lon": lon}
        ctx.log(f"Photo wall: {len(picked)} of {len(pool)} photos, "
                f"{sum(1 for p in picked if p.get('_named'))} named already")

        self.started = True
        self._gen += 1
        if any(not p.get("_named") for p in picked):
            self._thread = threading.Thread(
                target=self._stream, name="area-photos",
                args=(self._gen, picked, meta, source, lat, lon), daemon=True)
            self._thread.start()
        return self._data(picked, meta), source

    def _known(self, pois: List[Dict]) -> None:
        """What the list on disk already knows: a photo's name from the map."""
        before = {p.get("id"): p
                  for p in ((self.ctx.store.data(FEED) or {}).get("photos") or [])
                  if p.get("named")}
        for p in pois:
            old = before.get(p.get("asset_id"))
            if old and old.get("name"):
                p["name"] = old["name"]
                if old.get("osm_tag"):
                    p["osm_tag"] = old["osm_tag"]
                p["_named"] = True

    def _data(self, pois: List[Dict], meta: Dict) -> Dict:
        photos = [entry(p) for p in pois]
        return {
            **meta,
            "pending": sum(1 for p in pois if not p.get("_named")),
            "photos": photos,
        }

    # ----------------------------------------------------------------- stream

    def _work(self, chunk: List[Dict]) -> None:
        """Name a dozen photos from the map. With the map servers away they
        keep their quick names (feeds._name_memory_tiles) and are not asked
        about again on this list."""
        from . import feeds as F
        try:
            F._name_memory_tiles(self.ctx, chunk)
        except Exception as e:
            self.ctx.log(f"Photo wall naming skipped: {e}")
        for p in chunk:
            p["_named"] = True

    def _stream(self, gen, pois, meta, source, lat, lon) -> None:
        from . import feeds as F
        ctx = self.ctx
        written = time.time()

        def stale() -> bool:
            return self._gen != gen or F._anchor_moved_since(ctx, lat, lon) is not None

        def write() -> None:
            nonlocal written
            written = time.time()
            ctx.store.write(FEED, self._data(pois, meta), source=source)

        try:
            todo = [p for p in pois if not p.get("_named")]
            for start in range(0, len(todo), BATCH):
                if stale():
                    return
                self._work(todo[start:start + BATCH])
                if time.time() - written >= WRITE_EVERY_SECONDS:
                    write()
            if not stale():
                write()
                ctx.log(f"Photo wall: {len(pois)} photos named")
        except Exception as e:
            ctx.log(f"Photo wall stream stopped: {type(e).__name__}: {e}")
