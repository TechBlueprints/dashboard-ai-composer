"""Tests for the alert evaluators (spool/alerts.py)."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from providers.cards import Cards
from spool.alerts import evaluate_alerts, say_old_settings
from spool.store import SpoolStore


@pytest.fixture
def store(tmp_path):
    return SpoolStore(str(tmp_path))


def _messages(alerts, pane):
    return [a["message"] for a in alerts.get(pane, [])]


def _severities(alerts, pane):
    return [a["severity"] for a in alerts.get(pane, [])]


class TestVictronAlerts:
    def test_low_battery_warning_and_critical(self, store):
        store.write("victron", {"batteries": [
            {"name": "Curb Side", "soc": 15},
            {"name": "Road Side", "soc": 7},
            {"name": "Healthy", "soc": 90},
        ]})
        alerts = evaluate_alerts(store)
        messages = _messages(alerts, "victron-battery")
        assert any("Curb Side" in m and "15%" in m for m in messages)
        assert any("Road Side" in m for m in messages)
        assert "critical" in _severities(alerts, "victron-battery")
        assert not any("Healthy" in m for m in messages)

    def test_zero_soc_is_sensor_fault_info(self, store):
        store.write("victron", {"batteries": [{"name": "SeeLevel", "soc": 0}]})
        alerts = evaluate_alerts(store)
        assert any("sensor fault" in m for m in _messages(alerts, "victron-battery"))
        assert _severities(alerts, "victron-battery") == ["info"]

    def test_toilet_tank_nearly_full(self, store):
        store.write("victron", {"tanks": [
            {"name": "Toilet Water", "type": "Black water (sewage)", "level": 85},
        ]})
        alerts = evaluate_alerts(store)
        messages = _messages(alerts, "victron-water")
        assert any("85%" in m and "dumping" in m for m in messages)

    def test_toilet_tank_critical_at_90(self, store):
        store.write("victron", {"tanks": [
            {"name": "Toilet Water", "type": "Black water (sewage)", "level": 92},
        ]})
        alerts = evaluate_alerts(store)
        assert "critical" in _severities(alerts, "victron-water")

    def test_fresh_water_low(self, store):
        store.write("victron", {"tanks": [
            {"name": "Fresh Water", "type": "Fresh water", "level": 8},
        ]})
        alerts = evaluate_alerts(store)
        assert any("Fresh water" in m for m in _messages(alerts, "victron-water"))

    def test_all_propane_low(self, store):
        store.write("victron", {"tanks": [
            {"name": "Propane CS", "type": "Fuel", "level": 5},
            {"name": "Propane RS", "type": "Fuel", "level": 8},
        ]})
        alerts = evaluate_alerts(store)
        assert _messages(alerts, "victron-propane")

    def test_one_full_propane_means_no_alert(self, store):
        store.write("victron", {"tanks": [
            {"name": "Propane CS", "type": "Fuel", "level": 5},
            {"name": "Propane RS", "type": "Fuel", "level": 90},
        ]})
        alerts = evaluate_alerts(store)
        assert "victron-propane" not in alerts

    def test_freezer_warm(self, store):
        store.write("victron", {"temperatures": [
            {"name": "Freezer", "temperature": 0},  # 0C = 32F > 20F
        ]})
        alerts = evaluate_alerts(store)
        assert any("Freezer" in m for m in _messages(alerts, "victron-temps"))

    def test_freezer_cold_is_quiet(self, store):
        store.write("victron", {"temperatures": [
            {"name": "Freezer", "temperature": -18},  # ~0F
        ]})
        alerts = evaluate_alerts(store)
        assert "victron-temps" not in alerts

    def test_off_shore_power_info(self, store):
        store.write("victron", {"multiplus": {"on_shore": False}})
        alerts = evaluate_alerts(store)
        assert _severities(alerts, "victron-ac") == ["info"]


class TestNetworkAlerts:
    def test_vpn_down(self, store):
        store.write("peplink", {"speedfusion": {"status": "DISCONNECTED"}})
        alerts = evaluate_alerts(store)
        assert any("SpeedFusion" in m for m in _messages(alerts, "network-status"))

    @pytest.mark.parametrize("status", ["CONNECTED", "UNKNOWN"])   # UNKNOWN: no such link set up
    def test_vpn_connected_is_quiet(self, store, status):
        store.write("peplink", {"speedfusion": {"status": status}})
        alerts = evaluate_alerts(store)
        assert "network-status" not in alerts


class TestOddReadings:
    def test_an_odd_figure_does_not_hide_the_warnings_after_it(self, store):
        """One sensor that said "--" took every other warning with it."""
        store.write("victron", {
            "batteries": [{"name": "Odd", "soc": "--"}, None, {"name": "Low", "soc": 7}],
            "tanks": [{"name": "Odd", "type": "Black water", "level": []}, {"name": "Toilet Water", "type": "Black water", "level": 92}],
            "temperatures": [{"name": "Freezer", "temperature": "n/a"}, {"name": None, "temperature": 5}, {"name": "Freezer", "temperature": 5}]})
        store.write("canvas", {"grades": [{"course_name": "Art", "current_score": "A"},
                                          {"course_name": "Math", "current_score": 55}]})
        alerts = evaluate_alerts(store)
        assert _severities(alerts, "victron-battery") == ["critical"]
        assert _severities(alerts, "victron-water") == ["critical"]
        assert _messages(alerts, "victron-temps") == ["Freezer at 41°F"]
        assert any("Math" in m for m in _messages(alerts, "canvas-grades"))

    @pytest.mark.parametrize("hours,warns", [(1, True), (23, True), (25, False), (24 * 300, False)])
    def test_a_reading_of_days_ago_warns_of_nothing(self, store, hours, warns):
        """A system switched off for the winter was "critically low" all winter."""
        read = (datetime.now() - timedelta(hours=hours)).astimezone().isoformat()
        store.write("victron", {"batteries": [{"name": "Left", "soc": 7}]}, source={"read": read})
        assert bool(evaluate_alerts(store)) is warns


class TestSchoolAlerts:
    @pytest.mark.parametrize("hours,warns", [(1, True), (23, True), (25, False), (24 * 40, False)])
    def test_a_reading_of_days_ago_warns_of_nothing(self, store, hours, warns):
        """The school's server signs the dashboard out, and what was overdue then stays for weeks."""
        read = (datetime.now() - timedelta(hours=hours)).astimezone().isoformat()
        store.write("canvas", {"overdue": [{"name": "Essay"}] * 3}, source={"read": read})
        assert bool(evaluate_alerts(store)) is warns

    @pytest.mark.parametrize("silent,warned", [
        ("messages", {"assignments", "canvas-grades"}), ("overdue", {"canvas-grades"}), ("grades", {"assignments"})])
    def test_a_silent_part_takes_no_warning_but_its_own(self, store, silent, warned):
        """With the messages silent for a day, work overdue just now warned of nothing."""
        read = (datetime.now() - timedelta(hours=30)).astimezone().isoformat()
        store.write("canvas", {"overdue": [{"name": "Essay"}], "messages": [],
                               "grades": [{"course_name": "Math", "current_score": 55}]},
                    source={"read": read, "partial": True, "parts": {silent: read}})
        assert set(evaluate_alerts(store)) == warned

    def test_overdue_assignments(self, store):
        store.write("canvas", {"overdue": [{"name": "Essay"}]})
        alerts = evaluate_alerts(store)
        assert any("1 assignment overdue" in m for m in _messages(alerts, "assignments"))

    def test_many_overdue_is_critical(self, store):
        store.write("canvas", {"overdue": [{"name": f"HW{i}"} for i in range(4)]})
        alerts = evaluate_alerts(store)
        assert "critical" in _severities(alerts, "assignments")

    def test_failing_grade(self, store):
        store.write("canvas", {"grades": [
            {"course_name": "Math", "current_score": 55},
            {"course_name": "Science", "current_score": 95},
        ]})
        alerts = evaluate_alerts(store)
        messages = _messages(alerts, "canvas-grades")
        assert any("Math" in m for m in messages)
        assert not any("Science" in m for m in messages)
        assert "critical" in _severities(alerts, "canvas-grades")


class TestQuietWhenHealthy:
    def test_healthy_data_produces_no_alerts(self, store):
        store.write("victron", {
            "batteries": [{"name": "Bank", "soc": 95}],
            "tanks": [
                {"name": "Fresh Water", "type": "Fresh water", "level": 90},
                {"name": "Toilet Water", "type": "Black water (sewage)", "level": 30},
                {"name": "Propane CS", "type": "Fuel", "level": 80},
            ],
            "temperatures": [{"name": "Freezer", "temperature": -18}],
            "multiplus": {"on_shore": True},
        })
        store.write("peplink", {"speedfusion": {"status": "CONNECTED"}})
        store.write("canvas", {"overdue": [], "grades": [
            {"course_name": "Math", "current_score": 92}]})
        assert evaluate_alerts(store) == {}

    def test_empty_store_produces_no_alerts(self, store):
        assert evaluate_alerts(store) == {}

    def test_a_deployments_own_line_counts(self, store):
        config = SimpleNamespace(get_section=lambda name: {"waste": "serious >= 40"} if name == "lines" else {})
        store.write("victron", {"tanks": [
            {"name": "Toilet Water", "type": "Black water (sewage)", "level": 45},
        ]})
        assert evaluate_alerts(store) == {}
        assert _severities(evaluate_alerts(store, Cards(config)), "victron-water") == ["warning"]

    def test_the_old_settings_are_said_not_passed_over(self):
        log = []
        say_old_settings(SimpleNamespace(get=lambda key, default=None: {"alerts.waste_warning_level": "40"}.get(key, default)), log.append)
        assert len(log) == 1 and "waste_warning_level" in log[0] and "[lines]" in log[0]


class TestTheSameLinesAsTheScreens:
    """An alert is a reading the screens draw as serious or a crisis."""

    def _of(self, store, **data):
        store.write("victron", data)
        return {pane: [(a["message"], a["severity"]) for a in alerts] for pane, alerts in evaluate_alerts(store).items()}

    def test_fresh_water(self, store):
        tank = lambda level: [{"name": "Main", "type": "Fresh water", "level": level}]
        assert self._of(store, tanks=tank(25)) == {}
        assert self._of(store, tanks=tank(24)) == {"victron-water": [("Fresh water down to 24%", "warning")]}
        assert self._of(store, tanks=tank(14)) == {"victron-water": [("Fresh water down to 14%", "critical")]}

    def test_propane_is_as_low_as_its_fullest_tank(self, store):
        tanks = lambda *levels: [{"name": "P", "type": "LPG", "level": level} for level in levels]
        assert self._of(store, tanks=tanks(9, 18)) == {
            "victron-propane": [("All propane tanks are low, the fullest at 18%", "warning")]}
        assert self._of(store, tanks=tanks(9, 8))["victron-propane"][0][1] == "critical"

    def test_a_room_at_freezing(self, store):
        room = lambda celsius: [{"name": "Bedroom", "temperature": celsius}]
        assert self._of(store, temperatures=room(1)) == {}
        assert self._of(store, temperatures=room(0)) == {
            "victron-temps": [("Bedroom at 32°F — water freezes there", "critical")]}
