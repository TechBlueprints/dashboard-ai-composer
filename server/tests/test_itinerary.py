"""Trip itinerary file: today's view, tonight's hotel, and who uses them."""

import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from providers.itinerary import Itinerary
from providers.registry import instantiate_provider
from spool.feeds import _make_itinerary_fetch, _make_nearby_place_fetch

# The plainest file there is, without any of the optional keys
PLAIN = {
    "trip_name": "Spring trip",
    "flights": {
        "arrival": {"airport": "MCO", "date": "2030-06-01", "time": "12:00",
                    "airline": "Example Air", "flight": "EX1"},
        "departure": {"airport": "MCO", "date": "2030-06-03", "time": "13:00",
                      "airline": "Example Air", "flight": "EX2"},
    },
    "hotels": [
        {"name": "First Hotel", "check_in": "2030-06-01", "check_out": "2030-06-02",
         "lat": 28.50, "lon": -81.30},
        {"name": "Second Hotel", "check_in": "2030-06-02", "check_out": "2030-06-03",
         "lat": 28.55, "lon": -81.35},
    ],
    "days": [
        {"date": "2030-06-01", "label": "Day 1", "park": "Magic Kingdom",
         "park_hours": "9 AM - 9 PM", "park_reservation": True,
         "items": [{"time": "21:00", "name": "Fireworks", "type": "show"}]},
        {"date": "2030-06-03", "label": "Day 2", "park": "EPCOT", "items": []},
    ],
}


@pytest.fixture
def make(tmp_path):
    def _make(data):
        path = tmp_path / "itinerary.json"
        path.write_text(data if isinstance(data, str) else json.dumps(data))
        return Itinerary(str(path))
    return _make


def _day(make, **day):
    return make({"days": [{"date": "2030-06-02", **day}]}).view("2030-06-02")["day"]


class TestView:
    def test_the_plainest_file_works(self, make):
        view = make(PLAIN).view("2030-06-01")
        assert view["on_trip"] and view["total_days"] == 2
        assert view["as_of"] is None and view["status"] is None
        assert view["day"]["parks"] == ["Magic Kingdom"]
        assert view["day"]["number"] == 1
        assert [i["name"] for i in view["day"]["items"]] == ["EX1 arrives at MCO", "Fireworks"]

    def test_a_missing_day_is_not_replaced_by_another(self, make):
        view = make(PLAIN).view("2030-06-02")
        assert view["on_trip"] is True and view["day"] is None

    @pytest.mark.parametrize("date", ["2030-05-31", "2030-06-04"])
    def test_outside_the_trip(self, make, date):
        view = make(PLAIN).view(date)
        assert view["on_trip"] is False and view["day"] is None

    def test_items_without_a_time_come_last(self, make):
        items = [{"name": "Any time"}, {"name": "Dinner", "time": "18:30"},
                 {"name": "Odd", "time": "flexible"}, {"name": "Early", "time": "9:05"}]
        day = _day(make, items=items)
        assert [(i["name"], i["time"]) for i in day["items"]] == [
            ("Early", "09:05"), ("Dinner", "18:30"), ("Any time", None), ("Odd", None)]

    def test_parks_list_wins_over_park(self, make):
        assert _day(make, park="EPCOT", parks=["Hollywood Studios", "EPCOT"])["parks"] == \
            ["Hollywood Studios", "EPCOT"]
        assert _day(make, park="EPCOT", parks=[])["parks"] == []
        assert _day(make)["parks"] == []

    def test_reservation_is_unknown_unless_the_file_says(self, make):
        assert _day(make, park="EPCOT")["park_reservation"] is None
        assert _day(make, park="EPCOT", park_reservation=False)["park_reservation"] is False

    def test_optional_item_keys_pass_and_private_ones_do_not(self, make):
        item = {"name": "Ride", "time": "14:00", "end": "15:00", "type": "lightning_lane",
                "pass": "single", "party": 4, "source": "my-plans",
                "confirmation": "123456", "guests": ["Someone"]}
        shown = _day(make, items=[item])["items"][0]
        assert shown["end"] == "15:00" and shown["pass"] == "single" and shown["party"] == 4
        assert "confirmation" not in shown and "guests" not in shown

    def test_malformed_parts_are_left_out(self, make):
        view = make({"days": ["x", {"label": "no date"},
                              {"date": "2030-06-02", "items": [None, {"time": "10:00"}]}],
                     "hotels": "none", "flights": [], "status": "odd"}).view("2030-06-02")
        assert view["day"]["items"] == [] and view["status"] is None

    def test_no_file(self, tmp_path):
        view = Itinerary(str(tmp_path / "none.json")).view("2030-06-02")
        assert view["on_trip"] is False and view["day"] is None

    def test_a_change_is_picked_up_and_a_broken_file_keeps_the_last_good(self, make):
        itinerary = make(PLAIN)
        assert itinerary.view("2030-06-01")["trip_name"] == "Spring trip"
        make({**PLAIN, "trip_name": "Changed trip"})
        assert itinerary.view("2030-06-01")["trip_name"] == "Changed trip"
        make("{ broken")
        assert itinerary.view("2030-06-01")["trip_name"] == "Changed trip"
        assert itinerary.error


    def test_a_second_thread_waits_for_the_first_load(self, make, monkeypatch):
        """At startup the location thread and the feed read the file together."""
        itinerary, load, loading = make(PLAIN), json.load, threading.Event()

        def slow(f):
            loading.set()
            time.sleep(0.2)
            return load(f)
        monkeypatch.setattr("providers.itinerary.json.load", slow)
        first = threading.Thread(target=itinerary.data)
        first.start()
        assert loading.wait(5)
        assert itinerary.view("2030-06-01")["day"] is not None
        first.join()


class TestHotel:
    @pytest.mark.parametrize("date,name", [
        ("2030-05-31", None), ("2030-06-01", "First Hotel"),
        ("2030-06-02", "Second Hotel"),   # moving day: where we sleep tonight
        ("2030-06-03", "Second Hotel"),   # check-out day: still there
        ("2030-06-04", None),
    ])
    def test_by_date(self, make, date, name):
        assert (make(PLAIN).hotel(date) or {}).get("name") == name

    def test_location_source(self, make):
        path = make({"hotels": [{"name": "Here", "check_in": "2000-01-01",
                                 "check_out": "2999-01-01", "lat": 28.5, "lon": -81.3}]}).path
        config = {"itinerary.file": path}
        location = instantiate_provider("location", "itinerary", {}, config).get_location()
        assert (location["lat"], location["lon"], location["accuracy"]) == (28.5, -81.3, 0)

    def test_location_source_is_silent_after_the_trip(self, make):
        config = {"itinerary.file": make(
            {"hotels": [{"check_in": "2000-01-01", "check_out": "2000-01-05",
                         "lat": 28.5, "lon": -81.3}]}).path}
        assert instantiate_provider("location", "itinerary", {}, config).get_location() is None

    def test_no_file_configured(self):
        assert instantiate_provider("location", "itinerary", {}, {}).get_location() is None


class TestUsers:
    def _ctx(self, path, source):
        return SimpleNamespace(
            config={"itinerary.file": path}, log=MagicMock(),
            anchor_latlon=lambda: (28.5, -81.3), get_gps=lambda: {"source": source},
            llm_ready=lambda: False,
            providers=SimpleNamespace(geocoding=lambda: SimpleNamespace(
                reverse_geocode=lambda lat, lon: "Example City, Florida")))

    @pytest.mark.parametrize("source,name", [
        ("itinerary", "Here"), ("ip-geolocation", "Example City, Florida")])
    def test_nearby_place_is_the_hotel_while_the_itinerary_places_us(self, make, source, name):
        path = make({"hotels": [{"name": "Here", "check_in": "2000-01-01",
                                 "check_out": "2999-01-01", "lat": 28.5, "lon": -81.3}]}).path
        data, _ = _make_nearby_place_fetch(self._ctx(path, source))()
        assert data["place"]["name"] == name

    def test_feed_flags_a_broken_file_and_logs_it_once(self, make):
        itinerary = make("{ broken")
        ctx = self._ctx(itinerary.path, "itinerary")
        fetch = _make_itinerary_fetch(ctx, itinerary)
        assert fetch()["unreadable"] and fetch()["unreadable"]
        assert ctx.log.call_count == 1

    @pytest.mark.parametrize("source,starts_at", [
        ("itinerary", (28.55, -81.3)), ("ip-geolocation", (27.9, -82.5))])
    def test_server_starts_from_tonights_hotel(self, monkeypatch, source, starts_at):
        """state.json can hold the last stop of an earlier run. Waiting for the
        usual three polls let the first search run for that old place."""
        import dashboard_server as ds
        from providers.motion import MotionManager
        motion = MotionManager(log_func=lambda m: None, location_provider=SimpleNamespace(
            get_location=lambda: {"lat": 28.55, "lon": -81.3, "accuracy": 0, "source": source}))
        motion.set_anchor(27.9, -82.5)
        monkeypatch.setattr(ds, "motion_manager", motion)
        monkeypatch.setattr(ds, "config", {"itinerary.file": "/etc/dashboard/itinerary.json"})
        assert ds.start_at_itinerary_hotel() is (source == "itinerary")
        anchor = motion.get_anchor_dict()
        assert (anchor["latitude"], anchor["longitude"]) == starts_at
        assert motion.get_gps_dict()["source"] == source

    def test_no_itinerary_leaves_the_location_alone_at_start(self, monkeypatch):
        import dashboard_server as ds
        motion = MagicMock()
        monkeypatch.setattr(ds, "motion_manager", motion)
        monkeypatch.setattr(ds, "config", {})
        assert ds.start_at_itinerary_hotel() is False
        motion.poll_location.assert_not_called()

    def test_anchor_is_released_when_the_itinerary_stops(self, monkeypatch):
        import dashboard_server as ds
        motion = MagicMock()
        monkeypatch.setattr(ds, "motion_manager", motion)
        assert ds.follow_location_source(None, "itinerary") == "itinerary"
        assert ds.follow_location_source("itinerary", "itinerary") == "itinerary"
        motion.clear_anchor.assert_not_called()
        assert ds.follow_location_source("itinerary", "ip-geolocation") == "ip-geolocation"
        motion.clear_anchor.assert_called_once()
