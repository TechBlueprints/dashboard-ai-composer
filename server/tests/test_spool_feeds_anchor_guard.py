"""Late writes from a sweep whose anchor has since moved must be dropped."""

from types import SimpleNamespace

from spool.feeds import _anchor_moved_since

CAMP = (43.80, -72.80)
DOWNTOWN = (44.50, -73.00)


def _ctx(anchor, threshold=1.0):
    config = SimpleNamespace(get_float=lambda key, default=None: threshold)
    return SimpleNamespace(
        config=config,
        anchor_latlon=lambda: anchor,
    )


def test_unmoved_anchor_returns_none():
    assert _anchor_moved_since(_ctx(CAMP), *CAMP) is None


def test_small_drift_returns_none():
    nudged = (CAMP[0] + 0.001, CAMP[1])
    assert _anchor_moved_since(_ctx(nudged), *CAMP) is None


def test_moved_anchor_returns_distance():
    moved = _anchor_moved_since(_ctx(CAMP), *DOWNTOWN)
    assert moved is not None and 48 < moved < 52


def test_no_anchor_returns_none():
    assert _anchor_moved_since(_ctx((None, None)), *DOWNTOWN) is None
