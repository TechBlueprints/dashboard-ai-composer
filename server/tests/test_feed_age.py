"""A feed says when its readings are from, and whether they are readings at all.

A source that stops answering leaves its last readings on the screen. These hold the
feeds to saying so: what the router, the positions and the power system last told us
keeps the time it was told, and the power system's fallback from the configuration is
marked, never shown in place of a real reading, and raises no alert.
"""

import json
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from providers.cache.static import StaticProxy
from providers.hardware import HardwareProviderChain, VictronProvider
from spool.alerts import evaluate_alerts
from spool.feeds import (_make_gps_fetch, _make_motion_fetch, _make_peplink_fetch,
                         _make_victron_fetch)
from spool.store import SpoolStore

READ = "2026-06-01T10:00:00"
REAL = {"batteries": [{"name": "Left", "soc": 80}], "_meta": {"read": READ}}
FALLBACK = {"batteries": [{"name": "Left", "soc": 5}], "updated": "2026-02-01T21:30:00"}


@pytest.fixture
def store(tmp_path):
    return SpoolStore(str(tmp_path))


def _ctx(store=None, gps=None, motion=None, victron=None):
    return SimpleNamespace(
        get_gps=lambda: gps, get_motion=lambda: motion, store=store, log=lambda msg: None,
        providers=SimpleNamespace(hardware=lambda name: victron))


class TestManifest:
    def test_says_when_the_readings_are_from(self, store):
        store.write("a", {"x": 1}, source={"provider": "p", "read": READ})
        assert store.manifest()["a"] == {
            "version": store.read("a")["version"], "updated": store.read("a")["updated"], "read": READ}

    def test_says_what_is_a_stand_in(self, store):
        store.write("a", {"x": 1}, source={"stand_in": True, "read": READ})
        assert store.manifest()["a"]["stand_in"] is True

    def test_nothing_more_for_a_feed_that_is_what_it_fetched(self, store):
        store.write("a", {"x": 1}, source={"provider": "p", "lat": 1.0, "stand_in": False})
        assert set(store.manifest()["a"]) == {"version", "updated"}

    def test_a_later_reading_of_the_same_figures_is_no_new_version(self, store):
        store.write("a", {"x": 1}, source={"read": READ})
        etag = store.manifest_etag()
        assert store.write("a", {"x": 1}, source={"read": "2026-06-01T10:15:00"}) is False
        assert store.manifest_etag() == etag
        assert store.manifest()["a"]["read"] == "2026-06-01T10:15:00"


class TestPosition:
    GPS = {"latitude": 38.5, "longitude": -109.5, "speed": 27.0, "speed_mph": 60.4,
           "updated": f"{READ}.123456", "source": "peplink-gps"}

    def test_the_position_keeps_the_time_of_its_fix(self):
        data, source = _make_gps_fetch(_ctx(gps=self.GPS))()
        assert data["speed_mph"] == 60.4
        assert source["read"] == READ

    def test_moving_is_as_old_as_the_fix_it_follows_from(self):
        # The motion check runs on, on the speed of the last fix
        motion = {"is_moving": True, "speed_mph": 60.4, "updated": "2026-06-01T11:30:00"}
        data, source = _make_motion_fetch(_ctx(gps=self.GPS, motion=motion))()
        assert data["is_moving"] is True
        assert source["read"] == READ


class TestRouter:
    def test_a_status_kept_from_earlier_keeps_its_time(self):
        router = SimpleNamespace(get_status_dict=lambda: {"clients": 9, "updated": READ})
        data, source = _make_peplink_fetch(lambda: router)()
        assert data == {"clients": 9}
        assert source["read"] == READ

    def test_a_router_never_read_is_no_reading(self):
        # What the provider hands out before its first answer
        router = SimpleNamespace(get_status_dict=lambda: {
            "wan": {}, "speedfusion": {"status": "UNKNOWN"}, "clients": 0, "updated": None})
        assert _make_peplink_fetch(lambda: router)() is None


class TestPower:
    def _fetch(self, store, answer):
        chain = HardwareProviderChain([SimpleNamespace(name="victron", get_status=lambda: answer),
                                       StaticProxy(FALLBACK, name="static")])
        return _make_victron_fetch(_ctx(store=store, victron=chain))()

    def test_a_reading_carries_the_time_the_system_sent_it(self, store):
        data, source = self._fetch(store, REAL)
        assert data == {"batteries": [{"name": "Left", "soc": 80}]}
        assert source == {"provider": "victron", "read": READ}
        assert "_meta" in REAL  # the provider's own copy is left as it was

    def test_the_fallback_is_marked_and_has_its_own_date(self, store):
        data, source = self._fetch(store, None)
        assert data == FALLBACK
        assert source == {"provider": "victron", "stand_in": True, "read": "2026-02-01T21:30:00"}

    def test_the_fallback_never_takes_the_place_of_a_reading(self, store):
        store.write("victron", {"batteries": []}, source={"provider": "victron", "read": READ})
        assert self._fetch(store, None) is None  # the scheduler keeps the last good one

    def test_the_fallback_goes_on_until_there_is_a_reading(self, store):
        data, source = self._fetch(store, None)
        store.write("victron", data, source=source)
        assert self._fetch(store, None) == (data, source)
        assert self._fetch(store, REAL)[1] == {"provider": "victron", "read": READ}

    def test_a_fallback_spooled_without_the_mark_is_marked(self, store):
        # As a version before 2026-12-29 left it on the disk
        store.write("victron", json.loads(json.dumps(FALLBACK)))
        assert self._fetch(store, None)[1]["stand_in"] is True

    def test_nothing_at_all_is_no_reading(self, store):
        assert _make_victron_fetch(_ctx(store=store, victron=SimpleNamespace(get_status=lambda: None)))() is None

    def test_the_fallback_raises_no_alert(self, store):
        store.write("victron", FALLBACK, source={"stand_in": True})
        assert evaluate_alerts(store) == {}
        store.write("victron", FALLBACK, source={"read": datetime.now().isoformat()})
        assert evaluate_alerts(store)["victron-battery"][0]["severity"] == "critical"

    def test_a_reading_from_long_ago_raises_no_alert(self, store):
        store.write("victron", FALLBACK, source={"read": READ})
        assert evaluate_alerts(store) == {}


class TestPowerService:
    """The maker's service answers for a system that has been off for months."""

    @staticmethod
    def _status(records):
        answer = SimpleNamespace(read=lambda: json.dumps({"success": True, "records": records}).encode())
        with patch("urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value = answer
            return VictronProvider(token="t", installation_id="1").get_status()

    def test_the_newest_record_says_when_it_was_last_sent_anything(self):
        sent = time.time() - 90 * 24 * 3600
        status = self._status([
            {"code": "SOC", "instance": 1, "rawValue": 80, "timestamp": sent - 3600},
            {"code": "V", "instance": 1, "rawValue": 13.2, "timestamp": sent},
            {"code": "I", "instance": 1, "rawValue": 0}])
        assert status["batteries"][0]["soc"] == 80
        assert status["_meta"]["read"] == datetime.fromtimestamp(sent).isoformat(timespec="seconds")

    def test_records_without_a_time_say_nothing_of_it(self):
        assert "_meta" not in self._status([{"code": "SOC", "instance": 1, "rawValue": 80}])
