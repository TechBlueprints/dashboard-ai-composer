"""poi.family_photos_only: only places one of our own photos pictures are listed."""

from types import SimpleNamespace

import pytest

from spool import feeds
from spool.store import SpoolStore

HOTEL = (28.50, -81.30)
TILE = {"name": "EPCOT · 2023", "is_memory": True, "category": "memory",
        "lat": HOTEL[0], "lon": HOTEL[1], "photo_url": "/p?id=sphere", "photo_source": "Sam"}


@pytest.fixture
def run(monkeypatch, tmp_path):
    """run(only) does one search that finds a place we photographed and one we
    did not. Returns (the list, what was on screen meanwhile, pictures fetched)."""
    def _run(only, fill=False):
        store = SpoolStore(str(tmp_path / f"{only}-{fill}"))
        config = {"poi.family_photos_only": only, "poi.fill_during_search": fill}
        get = lambda key, default=None: config.get(key, default)
        ctx = SimpleNamespace(
            config=SimpleNamespace(get=get, get_int=get, get_float=get, get_bool=get),
            anchor_latlon=lambda: HOTEL, moving_too_fast=lambda: False,
            llm_ready=lambda: True, log=lambda *a: None, store=store,
            reverse_geocode=lambda lat, lon: "Bay Lake, Florida",
            manual_location_name="", manual_location_sub="", _last_known_location_name="")
        immich = SimpleNamespace(in_fixed_area=lambda lat, lon: True,
                                 select=lambda pool, limit: list(pool)[:limit or None])
        meanwhile, fetched = [], []

        def search(_ctx, lat, lon, on_batch=None):
            places = [{"name": n, "lat": lat, "lon": lon} for n in ("Bakery", "Boathouse")]
            on_batch(places)
            meanwhile.append(names(store))
            return {"location_name": "Here", "location_sub": "", "activities": places}

        def ours(_ctx, activities, pool, used):
            for a in activities:
                if a["name"] == "Bakery":
                    a.update(photo_url="/p?id=bakery", photo_source="Alex", memory_photo=True)

        def from_outside(_ctx, activities):
            for a in activities:
                if not a.get("photo_url"):
                    fetched.append(a["name"])
                    a.update(photo_url="https://example.org/x.jpg", photo_source="flickr")

        monkeypatch.setattr(feeds, "_fetch_activities_data", search)
        monkeypatch.setattr(feeds, "_immich_pool", lambda *a: (immich, [], None))
        monkeypatch.setattr(feeds, "_attach_memory_photos", ours)
        monkeypatch.setattr(feeds, "_memory_tiles", lambda *a: [dict(TILE)])
        monkeypatch.setattr(feeds, "fetch_photos_for_activities", from_outside)
        result = feeds._make_activities_fetch(ctx)()
        return result[0]["activities"], meanwhile, fetched

    return _run


def names(store):
    return [a["name"] for a in (store.data("activities") or {}).get("activities", [])]


def test_only_places_with_one_of_our_photos_are_listed(run):
    listed, _, _ = run(True)
    assert sorted(a["name"] for a in listed) == ["Bakery", "EPCOT · 2023"]
    assert all(a.get("memory_photo") or a.get("is_memory") for a in listed)
    assert {a["photo_source"] for a in listed} == {"Alex", "Sam"}


def test_no_picture_is_fetched_from_outside(run):
    assert run(True)[2] == []


@pytest.mark.parametrize("fill", [False, True])
def test_the_list_is_written_once_when_it_is_complete(run, fill):
    """Never the places as found, which include the ones that will not stay."""
    listed, meanwhile, _ = run(True, fill=fill)
    assert meanwhile == [[]]
    assert len(listed) == 2


def test_off_by_default(run):
    """The Airstream and the home dashboards keep fetched pictures."""
    listed, meanwhile, fetched = run(False, fill=True)  # fill: in one step
    assert meanwhile == [["Bakery", "Boathouse"]]
    assert fetched == ["Boathouse"]
