"""poi.fill_during_search: what the screen shows while the activities search runs."""

from types import SimpleNamespace

import pytest

from providers.poi.parks import PARK_AREAS
from spool import feeds
from spool.policy import RefreshPolicy
from spool.store import SpoolStore

HOTEL = (28.50, -81.30)
AIRPORT = (28.43, -81.31)
EPCOT = PARK_AREAS["EPCOT"][:2]

POOL = [
    {"asset_id": "sphere", "name": "Bay Lake, Florida · 2023", "year": 2023,
     "lat": EPCOT[0], "lon": EPCOT[1], "photo_url": "/p?id=sphere", "category": "memory"},
    {"asset_id": "pool", "name": "Four Corners, Florida · 2024", "year": 2024,
     "lat": HOTEL[0], "lon": HOTEL[1], "photo_url": "/p?id=pool", "category": "memory"},
]


@pytest.fixture
def run(monkeypatch, tmp_path):
    """run(...) does one fetch and returns (result, what was on screen meanwhile)."""
    store = SpoolStore(str(tmp_path))
    immich = SimpleNamespace(in_fixed_area=lambda lat, lon: True,
                             select=lambda pool, limit: list(pool)[:limit or None])

    def _run(fill=True, pool=POOL, found=("Museum",), anchor=HOTEL):
        meanwhile = []
        config = {"poi.fill_during_search": fill}
        get = lambda key, default=None: config.get(key, default)
        ctx = SimpleNamespace(
            config=SimpleNamespace(get=get, get_int=get, get_float=get, get_bool=get),
            anchor_latlon=lambda: anchor, moving_too_fast=lambda: False,
            llm_ready=lambda: True, log=lambda *a: None, store=store,
            reverse_geocode=lambda lat, lon: "Bay Lake, Florida",
            manual_location_name="", manual_location_sub="", _last_known_location_name="")

        def search(_ctx, lat, lon, on_batch=None):
            meanwhile.append(names(store))
            if not found:
                return None
            places = [{"name": n, "lat": lat, "lon": lon} for n in found]
            on_batch(places)
            meanwhile.append(names(store))
            return {"location_name": "Here", "location_sub": "", "activities": places}

        def add_photos(_ctx, activities):
            for a in activities:
                a["photo_url"] = "x"

        monkeypatch.setattr(feeds, "_fetch_activities_data", search)
        monkeypatch.setattr(feeds, "_immich_pool", lambda *a: (immich, pool, None))
        monkeypatch.setattr(feeds, "_memory_tiles", lambda *a: [])
        monkeypatch.setattr(feeds, "fetch_photos_for_activities", add_photos)
        try:
            result = feeds._make_activities_fetch(ctx)()
        except feeds.NothingFound as nothing:
            assert nothing.again_in == 900   # a search takes minutes: not every minute
            result = None
        if result:  # what the scheduler does with it
            store.write("activities", result[0], source=result[1])
        return result, meanwhile

    _run.store = store
    return _run


def names(store):
    return [a["name"] for a in (store.data("activities") or {}).get("activities", [])]


def test_first_search_shows_family_photos_until_the_list_is_complete(run):
    result, meanwhile = run()
    # Named after the park, never after the place Immich guesses.
    photos = ["EPCOT · 2023", "Family photo · 2024"]
    assert meanwhile == [photos, photos]
    assert names(run.store) == ["Museum"]
    assert result[0]["activities"][0]["photo_url"] == "x"
    assert "partial" not in run.store.read("activities")["source"]


def test_later_search_keeps_the_last_list_on_screen(run):
    run(found=("Old museum",))
    _, meanwhile = run(found=("New museum",))
    assert meanwhile == [["Old museum"], ["Old museum"]]
    assert names(run.store) == ["New museum"]


def test_another_place_starts_with_its_own_photos(run):
    run(found=("Hotel museum",))
    _, meanwhile = run(anchor=AIRPORT)
    assert meanwhile[0][0] == "EPCOT · 2023"


def test_without_family_photos_the_list_shows_before_its_pictures(run):
    _, meanwhile = run(pool=[])
    assert meanwhile == [[], ["Museum"]]


def test_failed_first_search_is_due_again_and_not_kept_on_disk(run, tmp_path):
    result, _ = run(found=())
    assert result is None
    assert names(run.store) == ["EPCOT · 2023", "Family photo · 2024"]
    policy = RefreshPolicy("time=1h, distance=1mi, daily=true", get_location=lambda: HOTEL)
    assert policy.needs_refresh(run.store.read("activities")) is True
    assert SpoolStore(str(tmp_path)).read("activities") is None


@pytest.mark.parametrize("fill", [True, False])
def test_the_last_stops_places_are_not_shown_at_this_one(run, fill, tmp_path):
    """Nothing was found here, and the places of a town hours away stayed, under its name."""
    run(fill=fill, pool=[], found=("Hotel museum",))
    result, _ = run(fill=fill, pool=[], found=(), anchor=AIRPORT)
    assert result is None and names(run.store) == []
    envelope = run.store.read("activities")
    assert envelope["data"]["location_name"] == "Bay Lake, Florida"
    assert (envelope["source"]["lat"], envelope["source"]["lon"]) == AIRPORT
    # Only until the next search: nothing of it is kept on disk
    assert SpoolStore(str(tmp_path)).data("activities")["activities"][0]["name"] == "Hotel museum"


@pytest.mark.parametrize("fill", [True, False])
def test_a_search_that_finds_nothing_leaves_this_places_list(run, fill):
    run(fill=fill, pool=[], found=("Museum",))
    run(fill=fill, pool=[], found=())
    assert names(run.store) == ["Museum"]


def test_off_by_default(run):
    """The Airstream and the school dashboard keep the two-step write."""
    _, meanwhile = run(fill=False)
    assert meanwhile == [[], ["Museum"]]
    assert "partial" not in run.store.read("activities")["source"]


@pytest.mark.parametrize("trip,order", [
    (True, ["nearby-place", "activities", "photos"]),
    (False, ["activities", "photos", "nearby-place"])])
def test_hotel_name_goes_before_the_search_on_a_trip(monkeypatch, tmp_path, trip, order):
    path = tmp_path / "itinerary.json"
    path.write_text('{"days": []}')
    config = {"itinerary.file": str(path) if trip else "", "layout.sources": "static",
              "location.provider": "location-chain", "poi.provider": "x",
              "photo.provider": "x", "geocoding.provider": "x"}
    get = lambda key, default=None: config.get(key, default)
    monkeypatch.setattr(feeds, "_warm_providers", lambda *a: None)
    ctx = SimpleNamespace(
        config=SimpleNamespace(get=get, get_int=get, get_float=get, get_bool=get),
        secrets={}, log=lambda *a: None, store=SpoolStore(str(tmp_path / "spool")),
        manual_location_name="", manual_location_sub="",
        policy=lambda name, spec: RefreshPolicy(spec, get_location=lambda: HOTEL),
        providers=SimpleNamespace(location=lambda: object(), weather=lambda: object()))
    specs = [f for f in feeds.build_feeds(ctx) if f.serialize_group == "location"]
    assert [f.name for f in specs] == order
    gates = {f.name: f.network_gate for f in specs}
    assert gates == {"activities": "internet", "photos": "internet",
                     "nearby-place": "" if trip else "internet"}
