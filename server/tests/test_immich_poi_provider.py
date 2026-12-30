"""
Tests for the Immich personal-photo POI provider and the feeds interleave helper.

Provider HTTP is mocked (no network); asset dicts mimic Immich's smart-search
response items.
"""

import base64
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from providers.poi.immich import ImmichPOIProvider
from spool.feeds import _interleave

NOW = datetime(2026, 7, 7, tzinfo=timezone.utc)

# Old Faithful, Yellowstone — reference POI.
POI_LAT, POI_LON = 44.4605, -110.8281


def _asset(aid, lat=None, lon=None, city=None, state=None, description=None,
           taken=None, thumbhash=None):
    exif = {"latitude": lat, "longitude": lon, "city": city, "state": state}
    if taken is not None:
        exif["dateTimeOriginal"] = taken  # ISO string, e.g. "2020-06-01T12:00:00Z"
    a = {"id": aid, "exifInfo": exif}
    if description is not None:
        a["description"] = description
    if thumbhash is not None:
        a["thumbhash"] = thumbhash
    return a


def _provider(**kw):
    kw.setdefault("endpoint", "http://nas:2283")
    kw.setdefault("api_key", "k")
    p = ImmichPOIProvider(**kw)
    p._owners = {}  # no /users/me network in unit tests
    return p


def _mock(provider, people=None, landscape=None, capture=None):
    """Return people assets for the people query, landscape for the other.

    If `capture` (a dict) is given, records the state/city passed per query.
    """
    def fake(query, size, state=None, city=None, api_key=None):
        if capture is not None:
            capture[query] = {"state": state, "city": city}
        return list(people or []) if query == provider.people_terms else list(landscape or [])
    provider._smart_search = fake


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------

def test_unconfigured_returns_empty():
    p = ImmichPOIProvider(endpoint="", api_key="")
    assert p.configured is False
    assert p.search(POI_LAT, POI_LON, "memory") == []


def test_missing_latlon_returns_empty():
    p = _provider()
    _mock(p, landscape=[_asset("a", 44.461, -110.828)])
    assert p.search(None, None, "memory") == []


def test_queries_every_account_key():
    # Each key sees only its own assets; the provider must query all and merge.
    p = _provider(api_key="k1, k2, k3")
    calls = []

    def fake(query, size, state=None, city=None, api_key=None):
        calls.append(api_key)
        # each key returns one distinct asset
        return [_asset(f"{api_key}-{query[:4]}", 44.461, -110.828)]
    p._smart_search = fake

    res = p.search(POI_LAT, POI_LON, "memory", limit=50)
    assert set(calls) == {"k1", "k2", "k3"}          # all keys queried
    assert len(calls) == 6                            # 3 keys x (people + landscape)
    # de-cluster keeps one per location (all same spot here) → at least ran across keys
    assert len(res) >= 1


def test_supports_only_memory_category():
    p = _provider()
    assert p.supports_category("memory") is True
    assert p.supports_category("restaurant") is False


def test_geo_filter_and_dedup():
    p = _provider(max_radius_km=40)
    near = _asset("near", 44.461, -110.828)     # ~0.03 mi
    mid = _asset("mid", 44.50, -110.80)          # ~5 mi
    far = _asset("far", 43.3, -120.0)            # far
    nogeo = _asset("nogeo", None, None)          # screenshot/scan
    _mock(p, people=[far, near, nogeo], landscape=[mid, near])  # near duplicated
    res = p.search(POI_LAT, POI_LON, "memory", radius_meters=int(40 * 1609.34), limit=10)
    ids = [r["asset_id"] for r in res]
    assert ids == ["near", "mid"]               # far + nogeo dropped; near deduped; closest first


def test_poi_shape():
    p = _provider()
    _mock(p, landscape=[_asset("a1", 44.461, -110.828, city="West Yellowstone", state="MT")])
    poi = p.search(POI_LAT, POI_LON, "memory")[0]
    assert poi["category"] == "memory"
    assert poi["source"] == "immich"
    assert poi["photo_source"] == "immich"
    assert poi["photo_url"] == "/api/immich-photo?id=a1"
    assert poi["is_memory"] is True
    assert poi["distance_miles"] < 1


def test_name_precedence():
    p = _provider()
    # description wins
    _mock(p, landscape=[_asset("a", 44.461, -110.828, city="West Yellowstone",
                               state="MT", description="Kids skipping stones")])
    assert p.search(POI_LAT, POI_LON, "memory")[0]["name"] == "Kids skipping stones"
    # else place name
    _mock(p, landscape=[_asset("b", 44.461, -110.828, city="West Yellowstone", state="MT")])
    assert p.search(POI_LAT, POI_LON, "memory")[0]["name"] == "West Yellowstone, MT"
    # else fallback
    _mock(p, landscape=[_asset("c", 44.461, -110.828)])
    assert p.search(POI_LAT, POI_LON, "memory")[0]["name"] == "A photo from here"


def test_radius_meters_overrides_config():
    p = _provider(max_radius_km=100)             # ~62 mi cap
    mid = _asset("mid", 44.50, -110.80)          # ~5 mi
    _mock(p, landscape=[mid])
    # 1-mile caller radius excludes the ~5 mi asset.
    assert p.search(POI_LAT, POI_LON, "memory", radius_meters=int(1 * 1609.34)) == []
    # generous radius keeps it.
    assert len(p.search(POI_LAT, POI_LON, "memory", radius_meters=int(40 * 1609.34))) == 1


def test_state_scope_passed_to_search():
    p = _provider()
    cap = {}
    _mock(p, landscape=[_asset("a", 44.461, -110.828)], capture=cap)
    p.search(POI_LAT, POI_LON, "memory", state="Montana")
    assert all(v["state"] == "Montana" for v in cap.values())


def test_limit_applied():
    # Distinct locations (so de-clustering keeps them), dated; cap to 3.
    p = _provider(now=NOW)
    assets = [_asset(f"a{i}", 44.30 + i * 0.05, -110.828, taken="2026-01-01T00:00:00Z")
              for i in range(10)]
    _mock(p, landscape=assets)
    assert len(p.search(POI_LAT, POI_LON, "memory", limit=3)) == 3


# ---------------------------------------------------------------------------
# Recency-weighted selection (exponential decay by age)
# ---------------------------------------------------------------------------

def _aged_asset(aid, years_ago, lat_off):
    yr = 2026 - int(years_ago)
    return _asset(aid, 44.30 + lat_off, -110.828, taken=f"{yr}-07-01T00:00:00Z")


def test_recency_weighted_skews_recent_with_tail():
    # 20 photos evenly spread over ~10 years, one per distinct location.
    p = _provider(recency_half_life=2.0, now=NOW)
    assets = [_aged_asset(f"a{i}", years_ago=i * 0.5, lat_off=i * 0.03) for i in range(20)]
    _mock(p, landscape=assets)
    res = p.search(POI_LAT, POI_LON, "memory", radius_meters=int(2000 * 1609.34), limit=8)
    ages = [r["age_years"] for r in res]
    assert len(res) == 8
    assert ages == sorted(ages)                     # newest-first
    assert ages[0] < 1                              # includes the most recent
    assert sum(a < 5 for a in ages) > sum(a >= 5 for a in ages)  # mostly recent
    assert max(ages) > 4                            # but keeps an older tail


def test_recency_weight_monotonic_in_age():
    p = _provider(recency_half_life=2.0)
    w_new = p._recency_weight({"age_years": 0.0}, 100)
    w_2y = p._recency_weight({"age_years": 2.0}, 100)
    w_10y = p._recency_weight({"age_years": 10.0}, 100)
    assert w_new > w_2y > w_10y
    assert abs(w_2y - 0.5 * w_new) < 1e-9           # halves every half-life


def test_smaller_half_life_is_more_recent_heavy():
    assets = [_aged_asset(f"a{i}", years_ago=i * 0.5, lat_off=i * 0.03) for i in range(20)]
    tight = _provider(recency_half_life=1.0, now=NOW)
    loose = _provider(recency_half_life=6.0, now=NOW)
    _mock(tight, landscape=assets)
    _mock(loose, landscape=assets)
    rad = int(2000 * 1609.34)
    tight_ages = [r["age_years"] for r in tight.search(POI_LAT, POI_LON, "memory", radius_meters=rad, limit=8)]
    loose_ages = [r["age_years"] for r in loose.search(POI_LAT, POI_LON, "memory", radius_meters=rad, limit=8)]
    assert sum(tight_ages) < sum(loose_ages)        # tighter half-life → younger picks


def test_dedup_declusters_keeping_newest_within_hour():
    p = _provider(dedup_km=0.25, now=NOW)
    older = _asset("older", 44.461, -110.828, taken="2026-06-01T18:10:00Z")
    newer = _asset("newer", 44.461, -110.828, taken="2026-06-01T18:40:00Z")  # same spot+hour
    far = _asset("far", 44.60, -110.90, taken="2023-01-01T00:00:00Z")        # distinct spot
    _mock(p, landscape=[older, newer, far])
    ids = [r["asset_id"] for r in p.search(POI_LAT, POI_LON, "memory")]
    assert "newer" in ids and "older" not in ids     # burst shots collapse to newest
    assert "far" in ids
    assert len(ids) == 2


def test_dedup_keeps_distinct_moments_of_a_camp_day():
    """Morning/noon/evening photos at one spot each get a tile; a burst
    duplicate within one hour does not. Repeat-year visits also survive."""
    p = _provider(dedup_km=0.25, now=NOW)
    moments = [_asset(f"h{h}", 44.461, -110.828, taken=f"2026-07-01T{h:02d}:00:00Z")
               for h in (9, 12, 20)]                              # one day, 3 moments
    past = [_asset(f"v{y}", 44.461, -110.828, taken=f"{y}-07-01T12:00:00Z")
            for y in (2020, 2022)]                                # earlier years
    burst = _asset("burst", 44.4612, -110.8281, taken="2026-07-01T12:20:00Z")  # same hour as h12
    _mock(p, landscape=moments + past + [burst])
    ids = {r["asset_id"] for r in p.search(POI_LAT, POI_LON, "memory")}
    assert {"h9", "h20", "v2020", "v2022"} <= ids
    assert len(ids & {"h12", "burst"}) == 1          # one tile for that hour, not two
    assert len(ids) == 5


def test_dedup_per_day_mode_collapses_hours():
    p = _provider(dedup_km=0.25, dedup_per="day", now=NOW)
    hours = [_asset(f"h{h}", 44.461, -110.828, taken=f"2026-07-01T{h:02d}:00:00Z")
             for h in (9, 12, 20)]
    _mock(p, landscape=hours)
    ids = [r["asset_id"] for r in p.search(POI_LAT, POI_LON, "memory")]
    assert ids == ["h20"]                            # newest of the day at that spot


def test_dedup_per_year_mode_collapses_days():
    p = _provider(dedup_km=0.25, dedup_per="year", now=NOW)
    days = [_asset(f"d{d}", 44.461, -110.828, taken=f"2026-07-0{d}T12:00:00Z")
            for d in (1, 2, 3)]
    _mock(p, landscape=days)
    ids = [r["asset_id"] for r in p.search(POI_LAT, POI_LON, "memory")]
    assert ids == ["d3"]                             # newest of the year at that spot


def test_year_appended_to_name():
    p = _provider(now=NOW)
    _mock(p, landscape=[_asset("a", 44.461, -110.828, city="Bar Harbor", state="Maine",
                               taken="2016-08-01T00:00:00Z")])
    poi = p.search(POI_LAT, POI_LON, "memory")[0]
    assert poi["name"] == "Bar Harbor, Maine · 2016"
    assert poi["year"] == 2016
    assert round(poi["age_years"]) == 10


# ---------------------------------------------------------------------------
# Featureless-photo filter (thumbhash detail)
# ---------------------------------------------------------------------------

# Real featureless red-wall photo's thumbhash (scores ~0.05).
JUNK_THUMBHASH = "1NkGBQK/iXV3h3d3iIh3iH97tfNW"
# Crafted header with max l/p scales -> high detail score.
HIGH_THUMBHASH = base64.b64encode(bytes([0, 0, 0x7C, 0xF8, 0x01, 0x88, 0x88, 0x88])).decode()


def test_detail_score_separates_featureless():
    p = _provider()
    assert p._detail({"thumbhash": JUNK_THUMBHASH}) < 0.07
    assert p._detail({"thumbhash": HIGH_THUMBHASH}) > 0.1
    assert p._detail({}) >= 0.07                 # missing thumbhash -> keep


def test_candidates_drops_featureless_photos():
    p = _provider(now=NOW)                        # default min_detail 0.07
    _mock(p, landscape=[
        _asset("good", 44.461, -110.828, taken="2026-01-01T00:00:00Z", thumbhash=HIGH_THUMBHASH),
        _asset("junk", 44.462, -110.828, taken="2026-01-01T00:00:00Z", thumbhash=JUNK_THUMBHASH),
    ])
    ids = [c["asset_id"] for c in p.candidates(POI_LAT, POI_LON, radius_meters=int(2000 * 1609.34))]
    assert "good" in ids and "junk" not in ids


def test_min_detail_zero_keeps_everything():
    p = _provider(now=NOW, min_detail=0)
    _mock(p, landscape=[_asset("junk", 44.461, -110.828, taken="2026-01-01T00:00:00Z",
                               thumbhash=JUNK_THUMBHASH)])
    ids = [c["asset_id"] for c in p.candidates(POI_LAT, POI_LON, radius_meters=int(2000 * 1609.34))]
    assert ids == ["junk"]


# ---------------------------------------------------------------------------
# Candidate pool vs. selection
# ---------------------------------------------------------------------------

def test_candidates_returns_full_pool_then_select_limits():
    p = _provider(now=NOW, max_radius_km=5000)     # wide cap so none are geo-dropped
    assets = [_aged_asset(f"a{i}", years_ago=i * 0.5, lat_off=i * 0.03) for i in range(20)]
    _mock(p, landscape=assets)
    pool = p.candidates(POI_LAT, POI_LON, radius_meters=int(2000 * 1609.34))
    assert len(pool) == 20                     # full pool, not recency-limited
    assert len(p.select(pool, 5)) == 5         # selection caps


# ---------------------------------------------------------------------------
# Personal-photo -> nearby POI matching (feeds._attach_memory_photos)
# ---------------------------------------------------------------------------

class _Ctx:
    def __init__(self, feet=None, overrides=None, last=()):
        self._feet = feet                 # global poi.memory_photo_match_feet
        self._ov = overrides or {}         # per-key int overrides
        # the activities on screen, from the search before
        self.store = SimpleNamespace(data=lambda feed: {"activities": list(last)})

    class _Cfg:
        def __init__(self, feet, ov):
            self._feet = feet
            self._ov = ov

        def get_int(self, key, default):
            if key in self._ov:
                return self._ov[key]
            if key == "poi.memory_photo_match_feet":
                return self._feet if self._feet is not None else default
            return default

        def get_bool(self, key, default):
            return self._ov.get(key, default)

    @property
    def config(self):
        return self._Cfg(self._feet, self._ov)

    def log(self, *a):
        pass


def _pool_photo(aid, lat, lon):
    return {"asset_id": aid, "lat": lat, "lon": lon, "photo_url": f"/api/immich-photo?id={aid}"}


def test_attach_personal_photo_within_range():
    from spool.feeds import _attach_memory_photos
    pool = [_pool_photo("near", 44.46055, -110.8281),   # ~18 ft from the POI
            _pool_photo("far", 44.47, -110.83)]          # ~3400 ft
    acts = [{"name": "Museum", "lat": 44.4605, "lon": -110.8281}]
    used = set()
    _attach_memory_photos(_Ctx(500), acts, pool, used)
    assert acts[0]["photo_url"] == "/api/immich-photo?id=near"
    assert acts[0]["photo_source"] == "memory"
    assert acts[0]["memory_photo"] is True
    assert acts[0]["memory_asset_id"] == "near"  # for the people lookup later
    assert used == {"near"}                     # only the matched photo is reserved


def test_no_attach_beyond_range():
    from spool.feeds import _attach_memory_photos
    pool = [_pool_photo("far", 44.50, -110.80)]  # ~miles away
    acts = [{"name": "P", "lat": 44.4605, "lon": -110.8281}]
    used = set()
    _attach_memory_photos(_Ctx(500), acts, pool, used)
    assert "photo_url" not in acts[0]
    assert used == set()


def test_attach_reserves_photo_for_closest_poi():
    from spool.feeds import _attach_memory_photos
    photo = _pool_photo("shared", 44.4605, -110.8281)
    near = {"name": "Near", "lat": 44.46055, "lon": -110.8281}   # ~18 ft
    also = {"name": "Also", "lat": 44.46070, "lon": -110.8281}   # ~90 ft, still < 500
    used = set()
    _attach_memory_photos(_Ctx(500), [near, also], [photo], used)
    assert near.get("photo_url") == "/api/immich-photo?id=shared"
    assert "photo_url" not in also              # photo already reserved by `near`


# A photo ~1500 ft away (0.00412° of latitude ≈ 1500 ft).
_PHOTO_1500FT = 44.4605 + 0.00412


def test_category_aware_radius():
    from spool.feeds import _attach_memory_photos
    outdoor = {"name": "Park", "category": "outdoor", "lat": 44.4605, "lon": -110.8281}
    resto = {"name": "Cafe", "category": "restaurant", "lat": 44.4605, "lon": -110.8281}
    # ~1500 ft photo: within outdoor's 2500 ft, beyond restaurant's 500 ft.
    used = set()
    _attach_memory_photos(_Ctx(), [outdoor], [_pool_photo("p", _PHOTO_1500FT, -110.8281)], used)
    assert outdoor.get("photo_url") == "/api/immich-photo?id=p"
    used = set()
    _attach_memory_photos(_Ctx(), [resto], [_pool_photo("p", _PHOTO_1500FT, -110.8281)], used)
    assert "photo_url" not in resto


def test_per_category_override():
    from spool.feeds import _attach_memory_photos
    resto = {"name": "Cafe", "category": "restaurant", "lat": 44.4605, "lon": -110.8281}
    ctx = _Ctx(overrides={"poi.memory_photo_match_feet.restaurant": 2000})  # widen to 2000 ft
    used = set()
    _attach_memory_photos(ctx, [resto], [_pool_photo("p", _PHOTO_1500FT, -110.8281)], used)
    assert resto.get("photo_url") == "/api/immich-photo?id=p"


def test_global_zero_disables_matching():
    from spool.feeds import _attach_memory_photos
    outdoor = {"name": "Park", "category": "outdoor", "lat": 44.4605, "lon": -110.8281}
    used = set()
    _attach_memory_photos(_Ctx(0), [outdoor], [_pool_photo("p", 44.46055, -110.8281)], used)
    assert "photo_url" not in outdoor           # 0 disables even a co-located photo


# ---------------------------------------------------------------------------
# Family-in-the-photo (Immich people tags) and family-first POI ordering
# ---------------------------------------------------------------------------

def _person(name, hidden=False):
    return {"id": f"p-{name or 'anon'}", "name": name, "isHidden": hidden}


def _with_details(p, details):
    """Stub /assets/{id}: details maps asset id -> AssetResponseDto (None = 404)."""
    calls = []

    def fake(asset_id):
        calls.append(asset_id)
        return details.get(asset_id)
    p._asset_detail = fake
    return calls


_DETAILS = {
    "kids": {"people": [_person("Robin"), _person("")]},
    "crowd": {"people": [_person(""), _person("")]},     # faces, nobody named
    "hidden": {"people": [_person("Ex", hidden=True)]},
    "scenery": {"people": []},
    "nopeople": {},
}


def test_has_family_in_default_counts_any_detected_face():
    # In a library where nobody has been named yet, faces alone must do.
    p = _provider()
    _with_details(p, _DETAILS)
    assert p.has_family_in("kids") is True
    assert p.has_family_in("crowd") is True
    assert p.has_family_in("hidden") is False
    assert p.has_family_in("scenery") is False
    assert p.has_family_in("nopeople") is False


def test_has_family_in_named_mode_needs_a_name():
    p = _provider(family_match="named")
    _with_details(p, _DETAILS)
    assert p.has_family_in("kids") is True
    assert p.has_family_in("crowd") is False
    assert p.has_family_in("hidden") is False
    assert p.has_family_in("scenery") is False


def test_has_family_in_unknown_when_fetch_fails_and_is_cached():
    p = _provider()
    calls = _with_details(p, {"a": {"people": [_person("Sam")]}})
    assert p.has_family_in("missing") is None
    assert p.has_family_in("a") is True
    assert p.has_family_in("a") is True
    assert p.has_family_in("missing") is None
    assert calls == ["missing", "a"]            # one lookup per asset
    assert p.has_family_in(None) is None
    assert _provider(api_key="").has_family_in("a") is None   # unconfigured


def test_family_names_restricts_to_listed_people():
    p = _provider(family_names="Alex, sam")   # implies name matching
    _with_details(p, {
        "friend": {"people": [_person("Bob")]},
        "anon": {"people": [_person("")]},
        "us": {"people": [_person("Bob"), _person("SAM")]},
    })
    assert p.has_family_in("friend") is False
    assert p.has_family_in("anon") is False
    assert p.has_family_in("us") is True        # case-insensitive


def test_asset_detail_tries_the_key_that_found_the_asset_first(monkeypatch):
    import json as _json
    import io
    import providers.poi.immich as mod
    p = _provider(api_key="k1,k2,k3")
    p._asset_keys["a"] = "k2"
    tried = []

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        key = req.get_header("X-api-key")
        tried.append(key)
        if key != "k2" or not req.full_url.endswith("/api/assets/a"):
            raise OSError("403")
        return _Resp(_json.dumps({"id": "a", "people": []}).encode())
    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    assert p._asset_detail("a") == {"id": "a", "people": []}
    assert tried == ["k2"]
    tried.clear()
    assert p._asset_detail("other") is None     # unknown asset: every key tried
    assert tried == ["k1", "k2", "k3"]


def test_candidates_record_which_key_found_each_asset():
    p = _provider(api_key="k1,k2")
    a1, a2 = _asset("one", 44.461, -110.828), _asset("two", 44.462, -110.828)

    def fake(query, size, state=None, city=None, api_key=None):
        if query != p.landscape_terms:
            return []
        return [a1] if api_key == "k1" else [a2, a1]   # k2 also sees "one"
    p._smart_search = fake
    p.candidates(POI_LAT, POI_LON)
    assert p._asset_keys == {"one": "k1", "two": "k2"}


class _FamilyProvider:
    def __init__(self, verdicts):
        self.verdicts = verdicts
        self.asked = []

    def has_family_in(self, asset_id):
        self.asked.append(asset_id)
        return self.verdicts.get(asset_id)


def _acts():
    return [
        {"name": "Cafe", "memory_photo": True, "memory_asset_id": "scenery"},
        {"name": "Trail"},
        {"name": "Museum", "memory_photo": True, "memory_asset_id": "kids"},
        {"name": "Park"},
        {"name": "Pool", "memory_photo": True, "memory_asset_id": "gone"},
        {"name": "Zoo", "memory_photo": True, "memory_asset_id": "sam"},
    ]


def test_prefer_family_photos_orders_family_then_personal_then_rest():
    from spool.feeds import _prefer_family_photos
    prov = _FamilyProvider({"scenery": False, "kids": True, "sam": True})  # "gone" -> None
    out = _prefer_family_photos(_Ctx(), prov, _acts())
    assert [a["name"] for a in out] == ["Museum", "Zoo", "Cafe", "Pool", "Trail", "Park"]
    by = {a["name"]: a for a in out}
    assert by["Museum"]["family_photo"] is True and by["Zoo"]["family_photo"] is True
    assert by["Cafe"]["family_photo"] is False
    assert "family_photo" not in by["Pool"]     # lookup failed: unknown, not scenery
    assert "family_photo" not in by["Trail"]
    assert sorted(prov.asked) == ["gone", "kids", "sam", "scenery"]   # only attached photos


def test_prefer_family_photos_can_be_disabled():
    from spool.feeds import _prefer_family_photos
    prov = _FamilyProvider({"kids": True})
    ctx = _Ctx(overrides={"poi.family_photos_first": False})
    out = _prefer_family_photos(ctx, prov, _acts())
    assert [a["name"] for a in out] == [a["name"] for a in _acts()]
    assert prov.asked == []


def test_prefer_family_photos_without_provider_or_photos():
    from spool.feeds import _prefer_family_photos
    plain = [{"name": "A"}, {"name": "B"}]
    assert _prefer_family_photos(_Ctx(), None, plain) == plain
    assert _prefer_family_photos(_Ctx(), None, []) == []
    # Provider missing (immich unconfigured) but photos attached: personal
    # photos still lead, nobody is marked family.
    out = _prefer_family_photos(_Ctx(), None, _acts())
    assert [a["name"] for a in out] == ["Cafe", "Museum", "Pool", "Zoo", "Trail", "Park"]
    assert not any("family_photo" in a for a in out)


def test_prefer_family_photos_survives_lookup_exception():
    from spool.feeds import _prefer_family_photos

    class _Boom:
        def has_family_in(self, asset_id):
            raise RuntimeError("immich down")
    out = _prefer_family_photos(_Ctx(), _Boom(), _acts())
    assert [a["name"] for a in out] == ["Cafe", "Museum", "Pool", "Zoo", "Trail", "Park"]


# ---------------------------------------------------------------------------
# Interleave helper
# ---------------------------------------------------------------------------

def test_interleave_alternates():
    assert _interleave(["p0", "p1", "p2"], ["s0", "s1"]) == ["p0", "s0", "p1", "s1", "p2"]


def test_interleave_primary_remainder():
    assert _interleave(["p0", "p1", "p2", "p3"], ["s0"]) == ["p0", "s0", "p1", "p2", "p3"]


def test_interleave_secondary_remainder():
    assert _interleave(["p0"], ["s0", "s1", "s2"]) == ["p0", "s0", "s1", "s2"]


def test_interleave_empty_secondary_copies_primary():
    primary = ["p0", "p1"]
    out = _interleave(primary, [])
    assert out == primary and out is not primary


def test_live_photo_poi_carries_video_url():
    # Motion/live photos (e.g. Pixel .MP.jpg) pass their extracted clip along
    # so the spotlight can play it; plain photos carry no video_url.
    p = _provider()
    live = _asset("a", 44.461, -110.828)
    live["livePhotoVideoId"] = "clip-9"
    still = _asset("b", 44.50, -110.80)  # >dedup_km away so both survive
    _mock(p, landscape=[live, still])
    res = p.search(POI_LAT, POI_LON, "memory", limit=10)
    by_id = {r["asset_id"]: r for r in res}
    assert by_id["a"]["video_url"] == "/api/immich-video?id=clip-9"
    assert "video_url" not in by_id["b"]


def test_memory_tiles_drive_filter_runs_before_selection(monkeypatch):
    """Home-metro photos — inside the straight-line radius but far outside
    drive range — must not claim selection slots from campsite photos.
    (Select-then-filter left a near-empty rotation at a campsite.)"""
    from spool.feeds import _memory_tiles
    import providers.overpass
    monkeypatch.setattr(providers.overpass, "query", lambda *a, **k: None)

    camp_lat, camp_lon = 44.4605, -110.8281
    p = _provider()

    def photo(aid, lat, lon, hour):
        return {"asset_id": aid, "lat": lat, "lon": lon, "hour": hour,
                "photo_url": f"/api/immich-photo?id={aid}", "name": aid}

    home = [photo(f"home_{d}_{h}", 44.75 + d * 0.01, -110.55, f"2026-08-{d:02d}T{h:02d}")
            for d in range(1, 6) for h in range(24)]              # 120 far photos
    camp = [photo(f"camp{i}", camp_lat + i * 0.003, camp_lon, f"2026-07-0{i + 1}T12")
            for i in range(3)]                                    # 3 campsite photos

    class _Routing:
        def filter_by_drive_time(self, lat, lon, pois, max_minutes=30, **kw):
            out = []
            for c in pois:
                if abs(c["lat"] - camp_lat) < 0.1:  # only the campsite is drivable
                    kept = dict(c)
                    kept["drive_time_minutes"] = 5.0
                    out.append(kept)
            return out

    class _Providers:
        def routing(self):
            return _Routing()

        def geocoding(self):
            return None

    class Ctx(_Ctx):
        @property
        def providers(self):
            return _Providers()

    tiles = _memory_tiles(Ctx(), p, home + camp, set(), camp_lat, camp_lon)
    ids = {t["photo_url"].rsplit("=", 1)[-1] for t in tiles}
    assert {"camp0", "camp1", "camp2"} <= ids       # every campsite photo surfaced
    assert not any(i.startswith("home") for i in ids)
    assert all(t["drive_time"] == 5.0 for t in tiles)


def test_name_memory_tiles_from_osm(monkeypatch):
    # The nearest named OSM place within the radius renames the tile; the EXIF
    # city/state moves to the description. Out-of-range tiles keep their name.
    from spool.feeds import _name_memory_tiles
    import providers.overpass

    captured = {}

    def fake_query(ql, **kw):
        captured["ql"] = ql
        return {"elements": [
            # node ~120 ft north of tile A
            {"type": "node", "lat": 44.46083, "lon": -110.8281,
             "tags": {"leisure": "park", "name": "Juniper Park"}},
            # way with center, far from everything (> 1000 ft)
            {"type": "way", "center": {"lat": 44.475, "lon": -110.86},
             "tags": {"amenity": "school", "name": "Far School"}},
        ]}
    monkeypatch.setattr(providers.overpass, "query", fake_query)

    tile_a = {"name": "Alder Bend City, Vermont · 2021", "lat": 44.4605,
              "lon": -110.8281, "year": 2021}
    tile_b = {"name": "Bar Harbor, Maine · 2020", "lat": 44.50, "lon": -110.80,
              "year": 2020}
    _name_memory_tiles(_Ctx(), [tile_a, tile_b])

    assert tile_a["name"] == "Juniper Park · 2021"
    assert tile_a["description"] == "Alder Bend City, Vermont"
    assert tile_b["name"] == "Bar Harbor, Maine · 2020"          # nothing within range
    assert "description" not in tile_b
    assert "around:304" in captured["ql"]                  # 1000 ft ≈ 304 m
    assert 'nwr' in captured["ql"] and '"name"' in captured["ql"]


def test_name_memory_tiles_disabled_and_overpass_down(monkeypatch):
    from spool.feeds import _name_memory_tiles
    import providers.overpass

    tile = {"name": "Somewhere · 2022", "lat": 44.0, "lon": -110.0, "year": 2022}
    # disabled via config
    _name_memory_tiles(_Ctx(overrides={"poi.memory_name_match_feet": 0}), [tile])
    assert tile["name"] == "Somewhere · 2022"
    # overpass exhausted → None → names untouched
    monkeypatch.setattr(providers.overpass, "query", lambda *a, **k: None)
    _name_memory_tiles(_Ctx(), [tile])
    assert tile["name"] == "Somewhere · 2022"


def test_photo_source_is_owner_name():
    # Memory tiles attribute the photo to its owner's library.
    p = _provider()
    p._owners = {"o1": "Sam"}
    mine = _asset("a", 44.461, -110.828)
    mine["ownerId"] = "o1"
    theirs = _asset("b", 44.50, -110.80)  # unknown owner
    _mock(p, landscape=[mine, theirs])
    res = p.search(POI_LAT, POI_LON, "memory", limit=10)
    by_id = {r["asset_id"]: r for r in res}
    assert by_id["a"]["photo_source"] == "Sam"
    assert by_id["b"]["photo_source"] == "immich"


def test_describe_named_memory_tiles():
    # OSM-named tiles get the pipeline's LLM description; refusals leave the
    # tile's existing description alone.
    from spool.feeds import _describe_named_memory_tiles

    class FakePOIProvider:
        def _expand_descriptions_with_llm(self, pois):
            for p in pois:
                assert " · " not in p["name"]      # year suffix stripped
                assert p["category"] == "place"
            pois[0]["description"] = "A leafy neighborhood park with playgrounds."
            pois[0]["description_source"] = "ai"
            pois[1]["_llm_refused"] = True

    class _Providers:
        def poi(self):
            return FakePOIProvider()

    class Ctx:
        providers = _Providers()

        def log(self, *a):
            pass

    named = [
        {"name": "Juniper Park · 2021", "description": "Alder Bend City, Vermont", "year": 2021},
        {"name": "Obscure Marker · 2020", "description": "Bar Harbor, Maine", "year": 2020},
    ]
    _describe_named_memory_tiles(Ctx(), named)
    assert named[0]["description"] == "A leafy neighborhood park with playgrounds."
    assert named[0]["description_source"] == "ai"
    assert named[1]["description"] == "Bar Harbor, Maine"  # untouched on refusal


def test_name_memory_tiles_returns_renamed(monkeypatch):
    from spool.feeds import _name_memory_tiles
    import providers.overpass
    monkeypatch.setattr(providers.overpass, "query", lambda *a, **k: {"elements": [
        {"type": "node", "lat": 44.46083, "lon": -110.8281,
         "tags": {"leisure": "park", "name": "Juniper Park"}}]})
    tile_a = {"name": "Alder Bend, Vermont · 2021", "lat": 44.4605, "lon": -110.8281, "year": 2021}
    tile_b = {"name": "Bar Harbor, Maine · 2020", "lat": 44.50, "lon": -110.80, "year": 2020}
    renamed = _name_memory_tiles(_Ctx(), [tile_a, tile_b])
    assert renamed == [tile_a]


def test_describe_unwraps_family_friendly_wrapper():
    # Deployed conf wraps the pipeline (family-friendly); the expander lives
    # on the inner configurable provider.
    from spool.feeds import _describe_named_memory_tiles

    class InnerProvider:
        def _expand_descriptions_with_llm(self, pois):
            pois[0]["description"] = "Expanded via inner provider."
            pois[0]["description_source"] = "ai"

    class Wrapper:
        _inner = InnerProvider()

    class _Providers:
        def poi(self):
            return Wrapper()

    class Ctx:
        providers = _Providers()

        def log(self, *a):
            pass

    named = [{"name": "Juniper Park · 2021", "description": "Alder Bend", "year": 2021}]
    _describe_named_memory_tiles(Ctx(), named)
    assert named[0]["description"] == "Expanded via inner provider."


def test_describe_passes_osm_tag_and_town_to_expander():
    # The expander gets the facts we trust (matched OSM tag, OUR reverse
    # geocoded town, coordinates) instead of a bare name + empty description.
    from spool.feeds import _describe_named_memory_tiles

    seen = {}

    class InnerProvider:
        def _expand_descriptions_with_llm(self, pois):
            seen["proxies"] = [dict(p) for p in pois]
            pois[0]["description"] = "A reservoir resort with boat rentals."
            pois[0]["description_source"] = "ai"

    class Wrapper:
        _inner = InnerProvider()

    class Geocoder:
        def reverse_geocode(self, lat, lon):
            return "Brindle, Vermont"

    class _Providers:
        def poi(self):
            return Wrapper()

        def geocoding(self):
            return Geocoder()

    class Ctx:
        providers = _Providers()

        def log(self, *a):
            pass

    named = [{"name": "Example Lake Resort · 2022", "description": "Penfield",
              "year": 2022, "lat": 44.02, "lon": -72.35,
              "osm_tag": "tourism=resort"}]
    _describe_named_memory_tiles(Ctx(), named)
    proxy = seen["proxies"][0]
    assert proxy["name"] == "Example Lake Resort"
    assert proxy["description"] == ""
    assert proxy["osm_tag"] == "tourism=resort"
    assert proxy["town"] == "Brindle, Vermont"
    assert (proxy["lat"], proxy["lon"]) == (44.02, -72.35)
    assert named[0]["description"] == "A reservoir resort with boat rentals."


def test_unmatched_tiles_reverse_geocoded(monkeypatch):
    # Tiles with no nearby OSM place get their name re-geocoded by OUR chain
    # instead of trusting Immich's EXIF city (GeoNames mislabels neighborhoods).
    from spool.feeds import _name_memory_tiles
    import providers.overpass
    monkeypatch.setattr(providers.overpass, "query", lambda *a, **k: {"elements": []})

    class Geocoder:
        def reverse_geocode(self, lat, lon):
            return "Alder Bend City, Vermont"

    class _Providers:
        def geocoding(self):
            return Geocoder()

    class Ctx(_Ctx):
        providers = _Providers()

    tile = {"name": "Barlow, Vermont · 2022", "lat": 44.50, "lon": -73.00, "year": 2022}
    renamed = _name_memory_tiles(Ctx(), [tile])
    assert renamed == []
    assert tile["name"] == "Alder Bend City, Vermont · 2022"


class _TownGeocoder:
    def reverse_geocode(self, lat, lon):
        return "Bay Lake, Florida"


def _named(monkeypatch, elements, tiles, geocoder=_TownGeocoder(), last=()):
    """_name_memory_tiles with this Overpass answer (None = all mirrors failed)."""
    from spool.feeds import _name_memory_tiles
    import providers.overpass
    monkeypatch.setattr(providers.overpass, "query", lambda *a, **k: (
        None if elements is None else {"elements": elements}))
    ctx = _Ctx(last=last)
    ctx.providers = SimpleNamespace(geocoding=lambda: geocoder)
    return _name_memory_tiles(ctx, tiles)


def _tile(aid, spot, year=2024):
    return {"asset_id": aid, "photo_url": f"/api/immich-photo?id={aid}",
            "name": f"Four Corners, Florida · {year}", "lat": spot[0], "lon": spot[1],
            "year": year}


EPCOT = (28.3720, -81.5492)
OUTSIDE = (28.3900, -81.5300)        # in no park


@pytest.mark.parametrize("elements", [None, []])
@pytest.mark.parametrize("geocoder", [_TownGeocoder(), None])
def test_unmatched_tile_in_a_park_is_named_after_it(monkeypatch, elements, geocoder):
    """Overpass once refused the query and all 40 tiles were called
    "Bay Lake, Florida"."""
    park, hotel = _tile("a", EPCOT), _tile("b", OUTSIDE)
    undated = {**_tile("c", EPCOT), "year": None}
    assert _named(monkeypatch, elements, [park, hotel, undated], geocoder) == []
    assert park["name"] == "EPCOT · 2024"
    assert undated["name"] == "EPCOT"
    # Outside a park as before: the geocoder, or without one Immich's name.
    assert hotel["name"] == ("Bay Lake, Florida · 2024" if geocoder
                             else "Four Corners, Florida · 2024")


def test_matched_tile_in_a_park_keeps_the_osm_name(monkeypatch):
    tile = _tile("a", EPCOT)
    pavilion = {"type": "node", "lat": EPCOT[0], "lon": EPCOT[1],
                "tags": {"tourism": "attraction", "name": "Japan Pavilion"}}
    assert _named(monkeypatch, [pavilion], [tile], last=[
        {**tile, "is_memory": True, "name": "Old name", "description": "Old text."}]) == [tile]
    assert tile["name"] == "Japan Pavilion · 2024"
    assert tile["description"] == "Four Corners, Florida"


@pytest.mark.parametrize("dull", [
    {"amenity": "parking"}, {"amenity": "parcel_locker"}, {"amenity": "atm"},
    {"amenity": "toilets"}, {"shop": "laundry"},
    {"tourism": "information", "information": "board"}, {"tourism": "information"}])
def test_dull_places_never_name_a_photo(monkeypatch, dull):
    """Photos were once called "Guest Laundry" and "Disabled Parking Lot"."""
    here = {"type": "node", "lat": EPCOT[0], "lon": EPCOT[1], "tags": {**dull, "name": "Dull"}}
    near = {"type": "node", "lat": EPCOT[0] + 0.001, "lon": EPCOT[1],
            "tags": {"shop": "gift", "name": "Mitsukoshi"}}
    tile, alone = _tile("a", EPCOT), _tile("b", EPCOT)
    assert _named(monkeypatch, [here, near], [tile]) == [tile]
    assert tile["name"] == "Mitsukoshi · 2024" and tile["osm_tag"] == "shop=gift"
    assert _named(monkeypatch, [here], [alone]) == []
    assert alone["name"] == "EPCOT · 2024"


def test_a_visitor_center_names_a_photo(monkeypatch):
    center = {"type": "node", "lat": EPCOT[0], "lon": EPCOT[1],
              "tags": {"tourism": "information", "information": "visitor_centre",
                       "name": "Canyon Visitor Center"}}
    tile = _tile("a", EPCOT)
    _named(monkeypatch, [center], [tile])
    assert tile["name"] == "Canyon Visitor Center · 2024"


def test_overpass_down_keeps_what_the_last_list_knew(monkeypatch):
    known, plain, new = _tile("known", EPCOT), _tile("plain", OUTSIDE), _tile("new", EPCOT)
    last = [
        {**known, "is_memory": True, "name": "Japan Pavilion · 2024", "description": "A temple."},
        # Not matched the last time either: no description, so nothing to keep.
        {**plain, "is_memory": True, "name": "Family photo · 2024", "description": ""},
        # A place that borrowed the photo is not the photo's own tile.
        {"name": "Some museum", "photo_url": new["photo_url"], "description": "A museum."},
    ]
    # Not among the renamed ones: those get a new description from the AI.
    assert _named(monkeypatch, None, [known, plain, new], last=last) == []
    assert (known["name"], known["description"]) == ("Japan Pavilion · 2024", "A temple.")
    assert plain["name"] == "Bay Lake, Florida · 2024"
    assert "description" not in plain
    assert new["name"] == "EPCOT · 2024"


def test_overpass_down_does_not_keep_the_name_of_the_quick_list(monkeypatch):
    """The family photos shown during a first search are "Family photo", and
    have a caption when one was written on an earlier day."""
    tile = _tile("a", OUTSIDE)
    last = [{**tile, "is_memory": True, "name": "Family photo · 2024",
             "description": "Two children in a hotel pool."}]
    _named(monkeypatch, None, [tile], last=last)
    assert tile["name"] == "Bay Lake, Florida · 2024"


def test_empty_overpass_answer_does_not_bring_old_names_back(monkeypatch):
    tile = _tile("a", OUTSIDE)
    last = [{**tile, "is_memory": True, "name": "Closed cafe · 2024", "description": "A cafe."}]
    _named(monkeypatch, [], [tile], last=last)
    assert tile["name"] == "Bay Lake, Florida · 2024"


# ---------------------------------------------------------------------------
# Fixed photo area (immich.area_latitude / area_longitude / area_radius_miles)
# ---------------------------------------------------------------------------

AREA = {"area_latitude": "28.3772", "area_longitude": "-81.5707",
        "area_radius_miles": "5"}
SPRINGS = (28.3712, -81.5184)       # inside the circle, ~3.2 mi from its centre
KINGDOM = (28.4191, -81.5817)       # inside, ~5 mi from SPRINGS
AIRPORT = (28.4312, -81.3081)       # outside, ~16 mi from the centre


def _area_provider(photos=None, **kw):
    """Provider with the listing and the CLIP searches mocked separately."""
    p = _provider(**{**AREA, **kw})
    p.calls = []

    def listing(state, api_key):
        p.calls.append(("list", state))
        return list(photos or [])

    def smart(query, size, state=None, city=None, api_key=None):
        p.calls.append(("smart", state))
        return list(photos or [])
    p._list_photos = listing
    p._smart_search = smart
    return p


def _area_photos():
    return [_asset("springs", *SPRINGS), _asset("kingdom", *KINGDOM),
            _asset("airport", *AIRPORT)]


def test_area_anchor_inside_uses_circle_not_range():
    p = _area_provider(_area_photos(), max_radius_km=1)
    pool = p.candidates(*SPRINGS, radius_meters=1609, state="Florida")
    by_id = {c["asset_id"]: c for c in pool}
    assert set(by_id) == {"springs", "kingdom"}
    assert p.calls == [("list", "Florida")]
    # Distance is from the dashboard, not from the centre (~2.9 mi away).
    assert by_id["springs"]["distance_miles"] < 0.01
    assert 4.5 < by_id["kingdom"]["distance_miles"] < 5.5


def test_area_excludes_photos_near_anchor_but_outside_circle():
    edge = (28.3772, -81.4900)                     # ~4.9 mi east of the centre
    p = _area_provider([_asset("out", 28.3772, -81.4850)])
    assert p.in_fixed_area(*edge)
    assert p.candidates(*edge) == []


def test_area_anchor_outside_is_normal_range():
    p = _area_provider(_area_photos())
    pool = p.candidates(*AIRPORT, radius_meters=int(5 * 1609.34), state="Florida")
    assert [c["asset_id"] for c in pool] == ["airport"]
    assert {c[0] for c in p.calls} == {"smart"}


@pytest.mark.parametrize("override", [
    {"area_latitude": None}, {"area_longitude": None}, {"area_radius_miles": None},
    {"area_latitude": ""}, {"area_latitude": "north"}, {"area_latitude": "91"},
    {"area_longitude": "-181"}, {"area_radius_miles": "0"},
    {"area_radius_miles": "-5"}, {"area_radius_miles": "nan"},
    {"area_radius_miles": "inf"},
])
def test_area_missing_or_invalid_is_normal_range(override):
    p = _area_provider(_area_photos(), **override)
    assert p.area is None
    pool = p.candidates(*SPRINGS, radius_meters=1609)
    assert [c["asset_id"] for c in pool] == ["springs"]
    assert {c[0] for c in p.calls} == {"smart"}


def test_area_falls_back_to_clip_search_when_listing_is_empty():
    p = _area_provider(_area_photos())
    p._list_photos = lambda state, api_key: []
    pool = p.candidates(*SPRINGS, radius_meters=1609)
    assert {c["asset_id"] for c in pool} == {"springs", "kingdom"}


def test_list_photos_pages_and_keeps_partial_result(monkeypatch):
    import io
    import json
    import urllib.request
    p = _provider()
    pages = {1: ("a", "2"), 2: ("b", None)}
    sent = []

    def fake_urlopen(req, timeout=None):
        body = json.loads(req.data)
        sent.append(body)
        if body["page"] not in pages:
            raise OSError("down")
        aid, nxt = pages[body["page"]]
        return io.BytesIO(json.dumps(
            {"assets": {"items": [{"id": aid}], "nextPage": nxt}}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    assert [a["id"] for a in p._list_photos("Florida", "k")] == ["a", "b"]
    assert [b["page"] for b in sent] == [1, 2]
    assert all(b["state"] == "Florida" and b["withExif"] for b in sent)

    pages[1] = ("a", "9")                          # the second page fails
    assert [a["id"] for a in p._list_photos(None, "k")] == ["a"]
    assert "state" not in sent[-1]


def test_area_config_keys_reach_the_provider():
    from providers.registry import get_registry
    keys = get_registry().get_config_map("poi", "immich")
    assert {k: keys[k] for k in AREA} == {k: f"immich.{k}" for k in AREA}


class _AreaRouting:
    """Everything is a 50-minute drive; `lost` has no route at all."""
    def __init__(self):
        self.asked = []

    def filter_by_drive_time(self, lat, lon, pois, max_minutes=30, **kw):
        self.asked.append(len(pois))
        return [{**c, "drive_time_minutes": 50.0} for c in pois
                if max_minutes >= 50 and c["asset_id"] != "lost"]


def _area_ctx(routing, **overrides):
    from types import SimpleNamespace

    class Ctx(_Ctx):
        providers = SimpleNamespace(routing=lambda: routing, geocoding=lambda: None)
    return Ctx(overrides={"poi.memory_name_match_feet": 0, **overrides})


def _tile_ids(tiles):
    return {t["photo_url"].rsplit("=", 1)[-1] for t in tiles}


def _tile_pool():
    return [{"asset_id": aid, "name": aid, "lat": SPRINGS[0] + i * 0.004,
             "lon": SPRINGS[1], "distance_miles": 1.0, "age_years": 1.0 + i,
             "photo_url": f"/api/immich-photo?id={aid}"}
            for i, aid in enumerate(["near", "mid", "lost"])]


def test_area_drive_time_shown_but_drops_nothing():
    from spool.feeds import _memory_tiles
    routing = _AreaRouting()
    tiles = _memory_tiles(_area_ctx(routing), _provider(**AREA), _tile_pool(), set(), *SPRINGS)
    assert _tile_ids(tiles) == {"near", "mid", "lost"}
    times = {t["name"]: t["drive_time"] for t in tiles}
    assert times == {"near": 50.0, "mid": 50.0, "lost": None}


def test_area_routes_only_the_selected_photos():
    from spool.feeds import _memory_tiles
    routing = _AreaRouting()
    ctx = _area_ctx(routing, **{"poi.photo_poi_limit": 2})
    assert len(_memory_tiles(ctx, _provider(**AREA), _tile_pool(), set(), *SPRINGS)) == 2
    assert routing.asked == [2]


def test_outside_area_drive_time_filter_still_applies():
    from spool.feeds import _memory_tiles
    for provider, anchor in ((_provider(**AREA), AIRPORT), (_provider(), SPRINGS)):
        tiles = _memory_tiles(_area_ctx(_AreaRouting()), provider, _tile_pool(), set(), *anchor)
        assert tiles == []


@pytest.mark.parametrize("area, expected", [(AREA, {"kingdom"}), ({}, set())])
def test_area_bypasses_max_activity_distance(monkeypatch, area, expected):
    """End to end through the activities sweep, with a 2-mile distance limit."""
    import threading
    from types import SimpleNamespace
    from spool import feeds

    provider = _provider(**area)
    tile = {"name": "kingdom", "lat": KINGDOM[0], "lon": KINGDOM[1],
            "photo_url": "/api/immich-photo?id=kingdom", "is_memory": True}
    monkeypatch.setattr(feeds, "_fetch_activities_data", lambda *a, **k: {
        "location_name": "Here", "location_sub": None, "activities": []})
    monkeypatch.setattr(feeds, "_immich_pool", lambda *a: (provider, [], None))
    monkeypatch.setattr(feeds, "_memory_tiles", lambda *a: [dict(tile)])

    class InlineThread:
        def __init__(self, target, daemon=None):
            self.start = target
    monkeypatch.setattr(threading, "Thread", InlineThread)

    written = {}
    ctx = SimpleNamespace(
        config=SimpleNamespace(
            get=lambda key, default=None: default,
            get_float=lambda key, default=None:
                2.0 if key == "thresholds.max_activity_distance" else default,
            get_int=lambda key, default=None: default,
            get_bool=lambda key, default=None: default),
        anchor_latlon=lambda: SPRINGS, moving_too_fast=lambda: False,
        llm_ready=lambda: True, log=lambda *a: None,
        store=SimpleNamespace(write=lambda name, data, source=None:
                              written.update(data)))
    feeds._make_activities_fetch(ctx)()
    assert _tile_ids(written["activities"]) == expected


# -- photos with people, four to one (immich.people_ratio) ------------------


def _crowd(n_people, n_others, spread=0.01):
    """Photos far enough apart that none is a near-duplicate of another."""
    return [{"asset_id": f"{'p' if i < n_people else 'o'}{i}", "age_years": float(i % 7),
             "lat": SPRINGS[0] + i * spread, "lon": SPRINGS[1],
             "distance_miles": 1.0, "has_people": i < n_people}
            for i in range(n_people + n_others)]


def _kinds(photos):
    return "".join("P" if p["has_people"] else "." for p in photos)


@pytest.mark.parametrize("n_people, n_others, limit, people", [
    (100, 100, 40, 32),     # four to one
    (10, 100, 40, 10),      # too few with people: the others fill in
    (100, 3, 40, 37),       # and the other way round
    (100, 100, 5, 4),
    (3, 2, 0, 3),           # no limit: everything
])
def test_people_ratio_counts(n_people, n_others, limit, people):
    picked = _provider(people_ratio="4").select(_crowd(n_people, n_others), limit)
    assert len(picked) == (min(limit, n_people + n_others) or n_people + n_others)
    assert _kinds(picked).count("P") == people
    assert len({p["asset_id"] for p in picked}) == len(picked)


def test_people_ratio_spreads_the_others_evenly():
    kinds = _kinds(_provider(people_ratio=4).select(_crowd(100, 100), 40))
    assert max(len(run) for run in kinds.split(".")) <= 5
    assert ".." not in kinds


def test_people_ratio_keeps_the_photo_with_people_of_one_moment():
    same = {"lat": SPRINGS[0], "lon": SPRINGS[1], "hour": "2025-01-01T10", "distance_miles": 1.0}
    pool = [{**same, "asset_id": "view", "age_years": 1.0, "has_people": False},
            {**same, "asset_id": "us", "age_years": 1.1, "has_people": True}]
    assert [p["asset_id"] for p in _provider(people_ratio=4).select(pool, 5)] == ["us"]
    assert [p["asset_id"] for p in _provider().select(pool, 5)] == ["view"]


def test_people_ratio_leaves_a_pool_without_the_answer_alone():
    pool = [{k: v for k, v in p.items() if k != "has_people"} for p in _crowd(20, 20)]
    ids = [[p["asset_id"] for p in prov.select(pool, 10)]
           for prov in (_provider(people_ratio=4), _provider())]
    assert ids[0] == ids[1]


def test_people_seen_by_any_account_count():
    """Only the owner's key is told who is in a photo that others can list."""
    def listing(state, api_key):
        us = _asset("us", *SPRINGS)
        view = _asset("view", *KINGDOM)
        hidden = _asset("stranger", SPRINGS[0] + 0.01, SPRINGS[1])
        return [{**us, "people": [_person("")] if api_key == "owner" else []},
                {**view, "people": []},
                {**hidden, "people": [_person("", hidden=True)]}]
    p = _provider(**AREA, api_key="partner,owner", people_ratio=4)
    p._list_photos = listing
    pool = {c["asset_id"]: c["has_people"] for c in p.candidates(*SPRINGS)}
    assert pool == {"us": True, "view": False, "stranger": False}


@pytest.fixture
def nobody_known(monkeypatch):
    """No answers kept from another test."""
    from providers.poi import immich
    monkeypatch.setattr(immich, "_people_kept", {})
    return immich


def _searched(photos, details, **kw):
    """A provider outside any fixed area: a CLIP search finds `photos`, and
    `details` says who is in each when it is asked for by itself."""
    p = _provider(people_ratio=4, **kw)
    p._smart_search = lambda query, size, state=None, city=None, api_key=None: list(photos)
    p.asked = []

    def detail(asset_id):
        p.asked.append(asset_id)
        people = details.get(asset_id)
        return None if people is None else {"id": asset_id, "people": people}
    p._asset_detail = detail
    return p


def test_people_are_asked_for_photo_by_photo_outside_a_fixed_area(nobody_known):
    # A search's hit has an empty list of people whoever is in the photo
    photos = [{**_asset(aid, SPRINGS[0] + i * 0.01, SPRINGS[1]), "people": []}
              for i, aid in enumerate(["us", "view", "stranger", "lost"])]
    photos.append(_asset("far", POI_LAT, POI_LON))
    details = {"us": [_person("")], "view": [], "stranger": [_person("", hidden=True)]}
    p = _searched(photos, details)
    pool = {c["asset_id"]: c.get("has_people") for c in p.candidates(*SPRINGS)}
    assert pool == {"us": True, "view": False, "stranger": False, "lost": None}
    assert "far" not in p.asked                    # out of range: not asked for
    # Kept for the next search, but for the one that got no answer
    again = _searched(photos, details)
    assert {c["asset_id"]: c.get("has_people") for c in again.candidates(*SPRINGS)} == pool
    assert again.asked == ["lost"]


def test_people_ratio_holds_for_a_searched_pool(nobody_known):
    photos = [_asset(f"{'p' if i % 2 else 'o'}{i}", SPRINGS[0] + i * 0.003, SPRINGS[1],
                     taken=f"2025-01-{1 + i % 28:02d}T10:00:00Z") for i in range(60)]
    p = _searched(photos, {a["id"]: [_person("")] if a["id"][0] == "p" else [] for a in photos})
    assert _kinds(p.select(p.candidates(*SPRINGS), 25)).count("P") == 20


def test_people_not_answered_in_time_are_left_out(nobody_known, monkeypatch):
    import threading
    monkeypatch.setattr(nobody_known, "_PEOPLE_SECONDS", 0.3)
    p = _searched([_asset("slow", *SPRINGS), _asset("us", SPRINGS[0] + 0.01, SPRINGS[1])],
                  {"us": [_person("")]})
    quick, held = p._asset_detail, threading.Event()
    p._asset_detail = lambda aid: held.wait(5) and None if aid == "slow" else quick(aid)
    try:
        pool = {c["asset_id"]: c.get("has_people") for c in p.candidates(*SPRINGS)}
    finally:
        held.set()
    assert pool == {"slow": None, "us": True}


def test_nobody_is_asked_for_without_a_ratio(nobody_known):
    p = _searched([_asset("us", *SPRINGS)], {"us": [_person("")]})
    p.people_ratio = 0
    assert "has_people" not in p.candidates(*SPRINGS)[0]
    assert p.asked == []


def test_people_are_only_asked_for_with_a_ratio(monkeypatch):
    import io
    import json
    import urllib.request
    sent = []

    def fake_urlopen(req, timeout=None):
        sent.append(json.loads(req.data))
        return io.BytesIO(b'{"assets": {"items": []}}')
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    _provider(people_ratio=4)._list_photos("Florida", "k")
    _provider()._list_photos("Florida", "k")
    assert [b.get("withPeople") for b in sent] == [True, None]


def test_attach_prefers_a_near_photo_with_people():
    from spool.feeds import _attach_memory_photos
    near, us = _pool_photo("near", POI_LAT, POI_LON), _pool_photo("us", POI_LAT + 0.0005, POI_LON)
    far = {**_pool_photo("far", POI_LAT + 0.5, POI_LON), "has_people": True}
    for flag, expected in ((True, "us"), (False, "near")):
        act = {"name": "x", "category": "kids", "lat": POI_LAT, "lon": POI_LON}
        _attach_memory_photos(_Ctx(), [act], [near, {**us, "has_people": flag}, far], set())
        assert act["memory_asset_id"] == expected


def test_people_ratio_config_key_reaches_the_provider():
    from providers.registry import get_registry
    assert get_registry().get_config_map("poi", "immich")["people_ratio"] == "immich.people_ratio"
