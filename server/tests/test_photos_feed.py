"""The photos feed must not spool an empty answer from rate-limited providers."""

from types import SimpleNamespace

import pytest

from spool.feeds import NothingFound, _make_photos_fetch


def _ctx(photos):
    chain = SimpleNamespace(name="chain", search_multiple=lambda *a, **k: photos)
    return SimpleNamespace(
        anchor_latlon=lambda: (28.50, -81.30),
        moving_too_fast=lambda: False,
        store=SimpleNamespace(data=lambda name: {"location_name": "Walt Disney World, Florida"}),
        providers=SimpleNamespace(photo=lambda: chain),
        log=lambda msg: None,
    )


def test_an_empty_answer_keeps_the_last_photos_and_waits():
    """Wikimedia says nothing when it has had enough of us: not asked every minute then."""
    with pytest.raises(NothingFound) as nothing:
        _make_photos_fetch(_ctx([]))()
    assert nothing.value.again_in == 300


def test_photos_are_spooled_with_their_location():
    photos = [{"url": "https://example.org/a.jpg"}]
    data, source = _make_photos_fetch(_ctx(photos))()
    assert data == {"photos": photos, "location_name": "Walt Disney World, Florida"}
    assert (source["lat"], source["lon"]) == (28.50, -81.30)
