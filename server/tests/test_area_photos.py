"""The photo wall's feed (spool/area_photos.py): listed at once, then named
a batch at a time, each batch written to the feed. No captions."""

from types import SimpleNamespace

from providers.poi.immich import ImmichPOIProvider
from spool import area_photos, feeds
from spool.area_photos import FEED, AreaPhotos
from spool.policy import RefreshPolicy

HERE = (28.50, -81.30)


class _Config:
    def __init__(self, tmp_path, **values):
        self.values = {"paths.cache_dir": str(tmp_path), "poi.caption_photos": True,
                       "photo-caption.llms": "openwebui", "poi.photo_wall_limit": 1000,
                       "poi.memory_name_match_feet": 0, **values}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def get_bool(self, key, default=False):
        return bool(self.values.get(key, default))

    def get_int(self, key, default=0):
        return int(self.values.get(key, default))

    def get_float(self, key, default=0.0):
        return float(self.values.get(key, default))


class _LLM:
    def __init__(self, answer="Two children wave from a boat on a calm lagoon in the park."):
        self.answer, self.calls = answer, []

    def complete(self, prompt, **kwargs):
        self.calls.append(prompt)
        return self.answer


class _Store:
    def __init__(self):
        self.writes, self.envelope = [], None

    def write(self, feed, data, source=None, persist=True):
        assert feed == FEED
        self.writes.append(data)
        self.envelope = {"data": data, "source": source or {}}

    def data(self, feed, default=None):
        return self.envelope["data"] if self.envelope and feed == FEED else default

    def touch(self, feed):
        pass


class _Immich:
    configured = True

    def __init__(self, n):
        self.pool = [{"asset_id": f"a{i}", "name": f"Bay Lake, Florida · {2010 + i % 15}",
                      "year": 2010 + i % 15, "lat": 28.51 + i * 1e-4, "lon": -81.32,
                      "photo_url": f"/api/immich-photo?id=a{i}", "photo_source": "Sam",
                      "ratio": 1.333} for i in range(n)]
        self.previews = []

    def select(self, pool, limit):
        return pool[:limit] if limit else pool

    def preview(self, asset_id):
        self.previews.append(asset_id)
        return b"jpeg"


def _ctx(tmp_path, llm, ready=True, **values):
    store = _Store()
    logs = []
    return SimpleNamespace(
        config=_Config(tmp_path, **values), store=store, log=logs.append, logs=logs,
        providers=SimpleNamespace(llm=lambda purpose: llm),
        anchor_latlon=lambda: HERE, moving_too_fast=lambda: False,
        get_anchor=lambda: {"latitude": HERE[0], "longitude": HERE[1]},
        reverse_geocode=lambda lat, lon: "Bay Lake, Florida",
        manual_location_name="", llm_ready=lambda *a, **k: ready)


def _wall(monkeypatch, ctx, immich):
    feeds._PHOTO_CAPTIONS.clear()
    monkeypatch.setattr(feeds, "_immich_pool", lambda c, lat, lon: (immich, list(immich.pool), "Florida"))
    monkeypatch.setattr(feeds, "_in_fixed_photo_area", lambda *a: False)
    monkeypatch.setattr(feeds, "_filter_by_distance", lambda c, pool, lat, lon: pool)
    monkeypatch.setattr(feeds, "_anchor_moved_since", lambda *a: None)
    monkeypatch.setattr(area_photos, "WRITE_EVERY_SECONDS", 0)
    return AreaPhotos(ctx)


def test_photos_are_listed_before_any_is_named(monkeypatch, tmp_path):
    llm, immich = _LLM(), _Immich(30)
    ctx = _ctx(tmp_path, llm)
    wall = _wall(monkeypatch, ctx, immich)
    # Hold the thread back: what the fetch returns is the list as first shown
    monkeypatch.setattr(wall, "_stream", lambda *a: None)
    data, source = wall.fetch()
    wall._thread.join(5)

    assert len(data["photos"]) == 30 and data["pending"] == 30
    assert data["matching"] == 30 and data["limit"] == 1000
    first = data["photos"][0]
    # A quick name, not Immich's town
    assert first["name"].startswith(("Magic Kingdom", "Family photo"))
    assert first["ratio"] == 1.333 and first["is_memory"] and first["category"] == "memory"
    assert source["lat"] == HERE[0]


def test_the_thread_names_a_batch_at_a_time_and_writes_each(monkeypatch, tmp_path):
    llm, immich = _LLM(), _Immich(30)
    ctx = _ctx(tmp_path, llm)
    wall = _wall(monkeypatch, ctx, immich)
    wall.fetch()
    wall._thread.join(20)
    assert not wall.working()

    # 30 photos, a dozen at a time: three batches, each written, then the last
    assert [w["pending"] for w in ctx.store.writes][:3] == [18, 6, 0]
    assert all(p["named"] for p in ctx.store.writes[-1]["photos"])
    # The order shown is the order named: the first batch is the first dozen
    assert all(p.get("named") for p in ctx.store.writes[0]["photos"][:12])
    assert not any(p.get("named") for p in ctx.store.writes[0]["photos"][12:])


def test_photos_have_no_captions(monkeypatch, tmp_path):
    """The owner, 2026-12-24: "Drop the captioning." The house LLM is not
    asked, a caption an earlier day wrote is not published, and neither is
    the place text the naming step leaves in a photo's description."""
    llm, immich = _LLM(), _Immich(14)
    ctx = _ctx(tmp_path, llm)
    wall = _wall(monkeypatch, ctx, immich)
    feeds._photo_captions(ctx).put("a0", "Bay Lake, Florida", "A caption from an earlier day.")

    def name(c, tiles):
        for tile in tiles:
            tile["description"] = "Bay Lake, Florida"
    monkeypatch.setattr(feeds, "_name_memory_tiles", name)
    data, _ = wall.fetch()
    wall._thread.join(20)

    assert not llm.calls and not immich.previews
    for listed in (data, *ctx.store.writes):
        assert "captioned" not in listed
        assert not any("description" in p or "description_source" in p for p in listed["photos"])


def test_a_second_list_names_nothing_again(monkeypatch, tmp_path):
    llm, immich = _LLM(), _Immich(14)
    ctx = _ctx(tmp_path, llm)
    wall = _wall(monkeypatch, ctx, immich)
    wall.fetch()
    wall._thread.join(20)

    asked = []
    monkeypatch.setattr(feeds, "_name_memory_tiles", lambda c, tiles: asked.extend(tiles))
    again = AreaPhotos(ctx)
    data, _ = again.fetch()
    assert data["pending"] == 0 and again._thread is None and not asked


def test_map_servers_away_the_list_is_still_finished(monkeypatch, tmp_path):
    llm, immich = _LLM(), _Immich(5)
    ctx = _ctx(tmp_path, llm)
    wall = _wall(monkeypatch, ctx, immich)

    def down(c, tiles):
        raise OSError("no route to the map servers")
    monkeypatch.setattr(feeds, "_name_memory_tiles", down)
    wall.fetch()
    wall._thread.join(20)
    assert ctx.store.writes[-1]["pending"] == 0
    assert any("naming skipped" in line for line in ctx.logs)


def test_policy_takes_up_an_unfinished_list_after_a_restart(monkeypatch, tmp_path):
    ctx = _ctx(tmp_path, _LLM())
    wall = AreaPhotos(ctx)
    policy = wall.policy(RefreshPolicy(""))  # never due by itself
    assert policy.needs_refresh(None) is True
    assert policy.needs_refresh({"data": {"pending": 0}, "source": {}}) is False
    assert policy.needs_refresh({"data": {"pending": 40}, "source": {}}) is True
    wall.started = True
    assert policy.needs_refresh({"data": {"pending": 40}, "source": {}}) is False


def test_feed_is_registered_only_with_a_limit(monkeypatch):
    from unittest.mock import MagicMock
    from providers.config import DefaultsConfigProvider
    from spool.feeds import FeedContext
    monkeypatch.setattr(feeds, "_provider_available", lambda *a, **k: True)

    def names(**extra):
        config = DefaultsConfigProvider({"location.provider": "manual", **extra})
        ctx = FeedContext(config=config, secrets=SimpleNamespace(get=lambda *a: None),
                          providers=MagicMock(), store=SimpleNamespace(write=lambda *a, **k: None),
                          log=lambda *a: None, get_gps=dict, get_motion=dict, get_anchor=dict)
        return [f.name for f in feeds.build_feeds(ctx)]
    assert FEED not in names(**{"poi.enable_photo_poi": "true"})
    assert FEED in names(**{"poi.enable_photo_poi": "true", "poi.photo_wall_limit": "1000"})


def test_ratio_is_the_photo_as_shown():
    ratio = ImmichPOIProvider._asset_ratio
    assert ratio({"exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000}}) == 1.333
    # Orientation 6: the sensor's wide side is the photo's height
    assert ratio({"exifInfo": {"exifImageWidth": 4000, "exifImageHeight": 3000, "orientation": "6"}}) == 0.75
    assert ratio({"exifInfo": {}}) is None and ratio({}) is None
