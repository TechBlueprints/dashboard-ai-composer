"""Photos from today's Disney park lead inside the fixed photo area."""

import json
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from providers.poi import parks as parks_mod
from providers.poi.immich import ImmichPOIProvider
from providers.poi.parks import PARK_AREAS, park_at, todays_parks
from spool import feeds
from spool.policy import RefreshPolicy

MK, EP, HS, AK = "Magic Kingdom", "EPCOT", "Hollywood Studios", "Animal Kingdom"
RESORT = (28.4035, -81.5560)      # Fort Wilderness: in the area, in no park
ELSEWHERE = (44.50, -73.00)  # Alder Bend City
DAY = "2030-01-02"


def _itinerary(tmp_path, park, date=DAY):
    path = tmp_path / "itinerary.json"
    path.write_text(json.dumps({"days": [
        {"date": "2030-01-01", "park": AK}, {"date": date, "park": park}]}))
    return str(path)


# --- the plan ---------------------------------------------------------------

@pytest.mark.parametrize("park, expected", [
    ("EPCOT", [EP]),
    ("Disney's Hollywood Studios", [HS]),
    ("magic kingdom park", [MK]),
    ("Hollywood Studios, then EPCOT", [HS, EP]),
    ([EP, MK, EP], [EP, MK]),
    ("Disney Springs", []),
    ("Animal Kingdom Lodge", []),
    ("", []), (None, []), (7, []),
])
def test_todays_parks_reads_the_park_field(tmp_path, park, expected):
    assert todays_parks(_itinerary(tmp_path, park), DAY) == expected


@pytest.mark.parametrize("day, expected", [
    ({"park": HS, "parks": [EP, HS]}, [EP, HS]),
    ({"parks": [MK]}, [MK]),
    ({"park": HS, "parks": None}, [HS]),
    ({"park": HS, "parks": []}, []),
    ({"park": HS, "parks": ["Disney Springs", EP, 3]}, [EP]),
    ({}, []),
])
def test_parks_list_wins_over_park(tmp_path, day, expected):
    path = tmp_path / "itinerary.json"
    path.write_text(json.dumps({"days": [{"date": DAY, **day}]}))
    assert todays_parks(str(path), DAY) == expected


def test_todays_parks_uses_the_local_date(tmp_path):
    today = datetime.now().strftime("%Y-%m-%d")
    assert todays_parks(_itinerary(tmp_path, EP, date=today)) == [EP]


def test_no_plan_for_the_day(tmp_path):
    assert todays_parks(_itinerary(tmp_path, EP), "2030-02-01") == []


@pytest.mark.parametrize("content", [
    "", "{not json", "[]", "{}", '{"days": null}', '{"days": ["x"]}', '{"days": 3}'])
def test_broken_file_means_no_park(tmp_path, content):
    path = tmp_path / "itinerary.json"
    path.write_text(content)
    assert todays_parks(str(path), DAY) == []


def test_missing_file_or_unset_key_means_no_park(tmp_path):
    assert todays_parks(str(tmp_path / "nope.json"), DAY) == []
    assert todays_parks("", DAY) == []
    assert todays_parks(None, DAY) == []


# --- the park areas ---------------------------------------------------------

def test_park_areas_do_not_overlap():
    items = list(PARK_AREAS.items())
    for i, (_, (lat, lon, r)) in enumerate(items):
        for _, (lat2, lon2, r2) in items[i + 1:]:
            assert feeds._haversine_miles(lat, lon, lat2, lon2) > r + r2


@pytest.mark.parametrize("lat, lon, expected", [
    (28.4194, -81.5812, MK),    # Cinderella Castle
    (28.3753, -81.5494, EP),    # Spaceship Earth
    (28.3680, -81.5495, EP),    # World Showcase, south side
    (28.3595, -81.5597, HS),    # Tower of Terror side
    (28.3579, -81.5905, AK),    # Tree of Life
    (28.3712, -81.5184, None),  # Disney Springs
    (28.3653, -81.5598, None),  # Swan hotel, between EPCOT and Studios
    (None, None, None),
])
def test_park_at(lat, lon, expected):
    assert park_at(lat, lon) == expected


# --- selection --------------------------------------------------------------

def _provider():
    return ImmichPOIProvider(
        endpoint="http://nas", api_key="k", area_latitude="28.3772",
        area_longitude="-81.5707", area_radius_miles="5")


def _photos(where, n, age=1.0):
    lat, lon = PARK_AREAS[where][:2] if where in PARK_AREAS else RESORT
    return [{"asset_id": f"{where}-{i}", "name": f"{where} {i}", "lat": lat, "lon": lon,
             "age_years": age + i / 100, "hour": f"{where}{i}",
             "photo_url": f"/api/immich-photo?id={where}-{i}"} for i in range(n)]


def _parks_of(items):
    return [park_at(p["lat"], p["lon"]) for p in items]


def test_todays_park_leads_and_the_rest_stays():
    # The park's photos are far older and fewer than everyone else's.
    pool = _photos(MK, 200, age=0.1) + _photos("resort", 200, age=0.1) + _photos(EP, 100, age=9)
    got = _parks_of(feeds._select_todays_parks_first(_provider(), pool, 40, [EP]))
    assert len(got) == 40
    assert got[:24] == [EP] * 24
    assert EP not in got[24:] and MK in got[24:] and None in got[24:]


def test_first_park_gets_the_strongest_boost():
    pool = _photos(EP, 100) + _photos(HS, 100) + _photos(MK, 100)
    got = _parks_of(feeds._select_todays_parks_first(_provider(), pool, 40, [HS, EP]))
    assert got == [HS] * 16 + [EP] * 8 + [MK] * 16
    pool += _photos("resort", 100)
    got = _parks_of(feeds._select_todays_parks_first(_provider(), pool, 40, [HS, EP, MK]))
    assert (got[:15], got[15:21], got[21:24]) == ([HS] * 15, [EP] * 6, [MK] * 3)


@pytest.mark.parametrize("n_park, n_rest, expected", [
    (3, 100, (3, 37)), (100, 4, (36, 4)), (0, 100, (0, 40)), (5, 5, (5, 5))])
def test_unused_tiles_are_passed_on(n_park, n_rest, expected):
    pool = _photos(EP, n_park) + _photos(MK, n_rest)
    got = _parks_of(feeds._select_todays_parks_first(_provider(), pool, 40, [EP]))
    assert (got.count(EP), got.count(MK)) == expected


def test_no_park_is_the_ordinary_selection():
    p, pool = _provider(), _photos(MK, 100) + _photos(EP, 100)
    assert feeds._select_todays_parks_first(p, pool, 40, []) == p.select(pool, 40)


# --- through the whole activities sweep -------------------------------------

def _sweep(monkeypatch, itinerary_file, anchor=RESORT):
    """Run the feed with a mocked pipeline; returns the spooled activities."""
    provider = _provider()
    monkeypatch.setattr(provider, "has_family_in", lambda aid: aid.startswith(MK))
    pool = _photos(MK, 60) + _photos(EP, 60)
    if anchor is ELSEWHERE:
        pool = [{**p, "lat": anchor[0], "lon": anchor[1]} for p in pool]
    pois = [{"name": "plain", "lat": anchor[0], "lon": anchor[1], "photo_url": "x"},
            {"name": "castle", "category": "kids", "lat": PARK_AREAS[MK][0], "lon": PARK_AREAS[MK][1]},
            {"name": "sphere", "category": "kids", "lat": PARK_AREAS[EP][0], "lon": PARK_AREAS[EP][1]}]
    monkeypatch.setattr(feeds, "_fetch_activities_data", lambda *a, **k: {
        "location_name": "Here", "location_sub": None, "activities": pois})
    monkeypatch.setattr(feeds, "_immich_pool", lambda *a: (provider, pool, None))
    monkeypatch.setattr(feeds, "_filter_by_distance", lambda ctx, acts, *a: acts)
    monkeypatch.setattr(feeds, "fetch_photos_for_activities", lambda ctx, acts: acts)

    class InlineThread:
        def __init__(self, target, daemon=None):
            self.start = target
    monkeypatch.setattr(threading, "Thread", InlineThread)

    written = {}
    config = SimpleNamespace(
        get=lambda key, default=None: itinerary_file if key == "itinerary.file" else default,
        get_float=lambda key, default=None: default,
        get_int=lambda key, default=None: 0 if key == "poi.memory_name_match_feet" else default,
        get_bool=lambda key, default=None: default)
    ctx = SimpleNamespace(
        config=config, anchor_latlon=lambda: anchor, moving_too_fast=lambda: False,
        llm_ready=lambda: True, log=lambda *a: None,
        providers=SimpleNamespace(routing=lambda: None, geocoding=lambda: None,
                                  poi=lambda: None),
        store=SimpleNamespace(write=lambda name, data, source=None: written.update(data)))
    feeds._make_activities_fetch(ctx)()
    return written["activities"]


def _today_file(tmp_path, park):
    return _itinerary(tmp_path, park, date=datetime.now().strftime("%Y-%m-%d"))


def test_boost_survives_family_ordering_and_interleaving(monkeypatch, tmp_path):
    acts = _sweep(monkeypatch, _today_file(tmp_path, EP))
    # EPCOT's POI leads although only the Magic Kingdom one has family in it.
    assert [a["name"] for a in acts if not a.get("is_memory")] == ["sphere", "castle", "plain"]
    tiles = _parks_of(a for a in acts if a.get("is_memory"))
    assert tiles == [EP] * 24 + [MK] * 16
    assert _parks_of(acts[:2]) == [EP, EP]


@pytest.mark.parametrize("park", ["Disney Springs", None])
def test_non_park_day_keeps_the_ordinary_order(monkeypatch, tmp_path, park):
    ordinary = _sweep(monkeypatch, "")
    assert [a["name"] for a in ordinary if not a.get("is_memory")][0] == "castle"
    assert _sweep(monkeypatch, _today_file(tmp_path, park)) == ordinary


def test_anchor_outside_the_area_ignores_the_plan(monkeypatch, tmp_path):
    ordinary = _sweep(monkeypatch, "", anchor=ELSEWHERE)
    planned = _sweep(monkeypatch, _today_file(tmp_path, EP), anchor=ELSEWHERE)
    assert planned == ordinary


def test_new_day_changes_the_park_without_moving(monkeypatch, tmp_path):
    path = tmp_path / "itinerary.json"
    path.write_text(json.dumps({"days": [
        {"date": "2030-01-01", "park": MK}, {"date": "2030-01-02", "park": EP}]}))

    def lead_on(day):
        monkeypatch.setattr(parks_mod, "datetime", SimpleNamespace(
            now=lambda: datetime.fromisoformat(day)))
        acts = _sweep(monkeypatch, str(path))
        return _parks_of(a for a in acts if a.get("is_memory"))[0]
    assert lead_on("2030-01-01T23:59") == MK
    assert lead_on("2030-01-02T00:01") == EP


def test_activities_feed_is_due_when_the_date_changes(monkeypatch):
    """The registered default policy, two minutes across midnight, not moved."""
    specs = {}
    from spool.feeds import FeedContext
    monkeypatch.setattr(FeedContext, "policy",
                        lambda self, name, spec: specs.setdefault(name, spec))
    monkeypatch.setattr(feeds, "_provider_available", lambda *a, **k: True)
    from providers.config import DefaultsConfigProvider
    config = DefaultsConfigProvider({"location.provider": "manual", "poi.provider": "osm"})
    ctx = FeedContext(config=config, secrets=SimpleNamespace(get=lambda *a: None), providers=MagicMock(),
        store=SimpleNamespace(write=lambda *a, **k: None),
        log=lambda *a: None, get_gps=dict, get_motion=dict, get_anchor=dict)
    feeds.build_feeds(ctx)

    policy = RefreshPolicy(specs["activities"], get_location=lambda: RESORT,
                           get_motion_state=lambda: {"is_moving": False})
    from spool import policy as policy_mod
    now = datetime.now()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(policy_mod, "datetime", SimpleNamespace(
        now=lambda: now, fromisoformat=lambda s: now - timedelta(minutes=2)))
    source = {"lat": RESORT[0], "lon": RESORT[1]}

    def envelope(updated):
        return {"updated": updated.isoformat(timespec="seconds"), "source": source, "data": {}}
    assert policy.needs_refresh(envelope(midnight - timedelta(minutes=1))) is True
    assert policy.needs_refresh(envelope(now)) is False
