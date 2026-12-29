"""Tests for spool refresh policies."""

from datetime import datetime, timedelta

import pytest

from spool.policy import RefreshPolicy


def _envelope(age_seconds=0, lat=None, lon=None, updated=None):
    if updated is None:
        updated = (datetime.now() - timedelta(seconds=age_seconds)).isoformat(
            timespec="seconds")
    source = {}
    if lat is not None:
        source = {"lat": lat, "lon": lon}
    return {"feed": "test", "version": "abc", "updated": updated,
            "source": source, "data": {}}


class TestMissingEnvelope:
    def test_missing_is_always_due(self):
        assert RefreshPolicy("time=1h").needs_refresh(None) is True

    def test_missing_but_moving_with_gate_is_not_due(self):
        moving = lambda: {"is_moving": True, "speed_mps": 30}
        policy = RefreshPolicy("time=1h, motion=stopped", get_motion_state=moving)
        assert policy.needs_refresh(None) is False


class TestTime:
    def test_fresh_not_due(self):
        assert RefreshPolicy("time=1h").needs_refresh(_envelope(age_seconds=60)) is False

    def test_stale_due(self):
        assert RefreshPolicy("time=1h").needs_refresh(_envelope(age_seconds=7200)) is True


class TestDistance:
    def test_moved_beyond_threshold_is_due(self):
        # Envelope from Alder Bend City; now in Quarry City (~25 miles)
        here = lambda: (44.20, -72.70)
        policy = RefreshPolicy("time=24h, distance=1mi", get_location=here)
        assert policy.needs_refresh(
            _envelope(age_seconds=60, lat=44.50, lon=-73.00)) is True

    def test_nearby_not_due(self):
        here = lambda: (44.50, -73.00)
        policy = RefreshPolicy("time=24h, distance=1mi", get_location=here)
        assert policy.needs_refresh(
            _envelope(age_seconds=60, lat=44.5002, lon=-73.0002)) is False

    def test_no_stored_location_does_not_expire(self):
        here = lambda: (43.3, -72.0)
        policy = RefreshPolicy("time=24h, distance=1mi", get_location=here)
        assert policy.needs_refresh(_envelope(age_seconds=60)) is False


class TestMotionGate:
    def test_stale_but_moving_is_vetoed(self):
        moving = lambda: {"is_moving": True, "speed_mps": 30}
        policy = RefreshPolicy("time=1h, motion=stopped", get_motion_state=moving)
        assert policy.needs_refresh(_envelope(age_seconds=7200)) is False

    def test_stale_and_stopped_is_due(self):
        stopped = lambda: {"is_moving": False, "speed_mps": 0}
        policy = RefreshPolicy("time=1h, motion=stopped", get_motion_state=stopped)
        assert policy.needs_refresh(_envelope(age_seconds=7200)) is True


class TestDaily:
    def test_previous_day_is_due(self):
        yesterday = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
        policy = RefreshPolicy("time=24h, daily=true")
        assert policy.needs_refresh(_envelope(updated=yesterday)) is True

    def test_same_day_defers_to_time(self):
        now = datetime.now().isoformat(timespec="seconds")   # a minute ago is yesterday, just after midnight
        policy = RefreshPolicy("time=24h, daily=true")
        assert policy.needs_refresh(_envelope(updated=now)) is False


class TestWords:
    """What stands alone in a rule counts; it was passed over without a word."""

    def test_daily_alone(self):
        yesterday = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
        for rule in ("daily", "time=30d, daily", "daily=true"):
            assert RefreshPolicy(rule).needs_refresh(_envelope(updated=yesterday)) is True, rule
            assert RefreshPolicy(rule).needs_refresh(_envelope()) is False, rule

    def test_always_and_never(self):
        assert RefreshPolicy("always").needs_refresh(_envelope()) is True
        assert RefreshPolicy("never").needs_refresh(_envelope(age_seconds=10**7)) is False

    @pytest.mark.parametrize("rule", ["motion=moving", "motion=", "time=soon", "tyme=1h"])
    def test_a_rule_nobody_knows_is_refused(self, rule):
        with pytest.raises(ValueError):
            RefreshPolicy(rule)


class TestEmptySpec:
    def test_never_self_refreshes(self):
        policy = RefreshPolicy("")
        assert policy.needs_refresh(_envelope(age_seconds=10**7)) is False

    def test_but_missing_is_still_due(self):
        assert RefreshPolicy("").needs_refresh(None) is True
