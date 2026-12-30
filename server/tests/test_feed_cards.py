"""Every feed has a card, and the card names every field the feed has
(docs/FEED_CARDS.md).

The feeds are made here by their own code, out of made-up answers that have
every field a source can send. A field the card does not name fails, and so does
one it names that no answer brings. conftest.py holds every other test's feeds
to their cards as well.
"""

import ast
import inspect
import json
import re
import subprocess
import sys
import textwrap
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from providers.asked_screen import FEED as ASKED_SCREEN, AskedScreens
from providers.cards import STEPS, Card, Cards, level, load_lines
from providers.education import CanvasProvider, SchoolCalendarProvider
from providers.hardware import PeplinkProvider, VictronProvider
from providers.hardware.cast import CastMirror
from providers.hardware.cec import TvInput
from providers.itinerary import Itinerary
from providers.screen_message import FEED as MESSAGE, MessageBoard
from providers.weather import OpenMeteoProvider, TempestProvider
from spool import area_photos, feeds, worked_out
from spool.alerts import evaluate_alerts
from spool.policy import RefreshPolicy
from spool.scheduler import SpoolScheduler
from spool.store import SpoolStore

HERE = (10.0, 20.0)
SERVER = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def cards():
    said = []
    made = Cards(log=said.append)
    assert said == [], "a card was left out"
    return made


def _ctx(store=None, **more):
    return SimpleNamespace(
        store=store, log=lambda text: None, anchor_latlon=lambda: HERE, moving_too_fast=lambda: False,
        llm_ready=lambda *a, **k: True, manual_location_name="", manual_location_sub="",
        reverse_geocode=lambda lat, lon: "Sample Town", get_gps=lambda: GPS, get_motion=lambda: MOTION,
        config=SimpleNamespace(get=lambda key, default=None: default,
                               get_bool=lambda key, default=False: default,
                               get_int=lambda key, default=0: default,
                               get_float=lambda key, default=0.0: default), **more)


GPS = {"latitude": 10.0, "longitude": 20.0, "speed": 1.0, "speed_mph": 2.2, "source": "manual",
       "updated": "2030-06-01T10:00:00", "altitude": 5}
MOTION = {"is_moving": False, "speed_mph": 0, "last_stopped": "2030-06-01T09:00:00",
          "last_started_moving": "2030-06-01T08:00:00", "updated": "2030-06-01T10:00:00"}


# ------------------------------------------------ each feed, by its own code

def _gps(answers, tmp_path):
    return feeds._make_gps_fetch(_ctx())()[0]


def _motion(answers, tmp_path):
    return feeds._make_motion_fetch(_ctx())()[0]


def _victron(answers, tmp_path):
    """Every code the provider reads, from one of each device."""
    source = inspect.getsource(VictronProvider)
    codes = set(re.findall(r'"([A-Za-z0-9]+)_\{', source)) | set(re.findall(r'"([A-Za-z0-9]+)_0"', source))
    assert len(codes) > 40
    now = datetime.now().timestamp()
    records = [{"code": code, "instance": device, "rawValue": 40 + device, "formattedValue": f"Sample {code}",
                "timestamp": now} for code in codes for device in (0, 1, 2)]
    answers.append(lambda url: {"success": True, "records": records})
    ctx = _ctx(providers=SimpleNamespace(hardware=lambda name: VictronProvider(token="t", installation_id="1")))
    return feeds._make_victron_fetch(ctx)()[0]


def _peplink(answers, tmp_path):
    line = {"name": "Cellular", "enable": True, "type": "cellular", "statusLed": "green", "message": "Connected",
            "ip": "192.0.2.7", "uptime": 5}
    wan = {"1": {**line, "cellular": {"signalLevel": 4, "carrier": {"name": "Sample"}}},
           "2": {**line, "wifi": {"ssid": "Sample", "signal": {"level": 3, "strength": -60}}}, "order": [1, 2]}
    provider = PeplinkProvider(host="192.0.2.1", username="admin", password="p")
    provider._cookies = "bauth=1"
    answers.append(lambda url: {"stat": "ok", "response": (
        wan if "wan" in url else {"profile": {"4": {"name": "Home", "status": "CONNECTED"}}} if "pepvpn" in url
        else {"list": [{}, {}]})})
    return feeds._make_peplink_fetch(lambda: provider)()[0]


def _open_meteo(answers, tmp_path):
    midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)

    def answer(url):
        """What was asked for, by name, as the service answers."""
        asked = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        out = {"utc_offset_seconds": 0}
        if "current" in asked:
            out["current"] = {name: 3 for name in asked["current"].split(",")}
        for part, n, step, form in (("daily", 4, timedelta(days=1), "%Y-%m-%d"),
                                    ("hourly", 96, timedelta(hours=1), "%Y-%m-%dT%H:%M")):
            if part in asked:
                out[part] = {name: ["2030-06-01T06:00"] * n if name in ("sunrise", "sunset") else [-3] * n
                             for name in asked[part].split(",")}
                out[part]["time"] = [(midnight + step * i).strftime(form) for i in range(n)]
        return out
    answers.append(answer)
    return _weather(OpenMeteoProvider())


#: The station's answer, by the field names its service documents
TEMPEST = {
    "current_conditions": """air_density air_temperature brightness conditions delta_t dew_point feels_like icon
        is_precip_local_day_rain_check is_precip_local_yesterday_rain_check lightning_strike_count_last_1hr
        lightning_strike_count_last_3hr lightning_strike_last_distance lightning_strike_last_distance_msg
        lightning_strike_last_epoch precip_accum_local_day precip_accum_local_yesterday precip_minutes_local_day
        precip_minutes_local_yesterday precip_probability pressure_trend relative_humidity sea_level_pressure
        solar_radiation station_pressure time uv wet_bulb_globe_temperature wet_bulb_temperature wind_avg
        wind_direction wind_direction_cardinal wind_gust""",
    "daily": """air_temp_high air_temp_low conditions day_num day_start_local icon month_num precip_icon
        precip_probability precip_type sunrise sunset""",
    "hourly": """air_temperature conditions feels_like icon local_day local_hour precip precip_icon
        precip_probability precip_type relative_humidity sea_level_pressure station_pressure time uv wind_avg
        wind_direction wind_direction_cardinal wind_gust""",
}


def _tempest(answers, tmp_path):
    part = {name: {field: -2 for field in fields.split()} for name, fields in TEMPEST.items()}
    answers.append(lambda url: {
        "current_conditions": part["current_conditions"],
        "forecast": {"daily": [part["daily"]], "hourly": [part["hourly"]] * 30},
        "latitude": 10.0, "longitude": 20.0, "location_name": "Sample", "source_id_conditions": 5,
        "station": {"elevation": 10}, "status": {"status_code": 0}, "timezone": "Etc/GMT",
        "timezone_offset_minutes": 0, "units": {"units_temp": "c", "units_wind": "mps"}})
    return _weather(TempestProvider(station_id="1", token="t"))


def _weather(provider):
    chain = SimpleNamespace(get_all=provider.get_all, name=provider.name)
    return feeds._make_weather_fetch(_ctx(providers=SimpleNamespace(weather=lambda *a: chain)))()[0]


def _itinerary(answers, tmp_path):
    path, today = tmp_path / "itinerary.json", datetime.now().strftime("%Y-%m-%d")
    path.write_text(json.dumps({"trip_name": "Sample trip", "as_of": "2030-06-01", "status": "read", "days": [
        {"date": today, "label": "One", "parks": ["Sample Park"], "park_hours": "9 AM - 9 PM", "park_reservation": True,
         "items": [{"name": "Ride", "time": "23:59", "end": "23:59", "type": "ride", "category": "c", "description": "d",
                    "confirmed": True, "warning": "w", "source": "s", "park": "p", "place": "q", "pass": "single",
                    "party": 4}]}]}))
    return feeds._make_itinerary_fetch(_ctx(), Itinerary(str(path)))()


def _message(answers, tmp_path):
    """One shown whole, and one written word by word: the fields of both."""
    written = []
    board = MessageBoard(written.append)
    board.show("Dinner", sender="Sample")
    one = board.start()
    board.more(one, "Dinner is ready ")
    board.end(one)
    board.clear()
    return {key: value for message in written if message for key, value in message.items()}


def _canvas(answers, tmp_path):
    soon = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    work = {"id": 7, "name": "Essay", "title": "Essay", "due_at": soon, "course_id": 1, "points_possible": 10,
            "html_url": "https://school.example.com/7"}
    parts = {
        "users/self": {"id": 5, "name": "Robin Example", "short_name": "Robin"},
        "courses": [{"id": 1, "name": "Biology"}],
        "users/self/missing_submissions": [work],
        "planner/items": [{"plannable_type": "assignment", "plannable": work, "course_id": 1, "html_url": "x",
                           "submissions": {"submitted": True, "graded": False}}],
        "conversations": [{"id": 1, "subject": "Sample", "last_message": "Words", "last_message_at": soon,
                           "message_count": 2, "participants": [{"id": 1, "name": "A Teacher"}],
                           "workflow_state": "unread"}],
        "users/self/activity_stream": [{"type": "Submission", "id": 9, "score": 4, "grade": "4", "graded_at": soon,
                                        "course_id": 1, "assignment": work, "html_url": "x", "updated_at": soon,
                                        "workflow_state": "graded", "title": "Essay"}],
        "users/self/enrollments": [{"course_id": 1, "grades": {"current_score": 91.5, "current_grade": "A-"}}],
    }
    answers.append(lambda url: parts[urllib.parse.urlsplit(url).path.removeprefix("/api/v1/")])
    provider = CanvasProvider("school.example.com", "t", ["Homeroom"], overdue_days_max=14)
    return feeds._make_canvas_fetch(_ctx(providers=SimpleNamespace(education=lambda name: provider)))()


def _calendar(answers, tmp_path):
    def on(days, title):
        day = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")
        return {"id": title, "title": title, "start_date": day, "end_date": day, "all_day": True}
    answers.append(lambda url: {"data": {"events": [
        on(-30, "First Day of School"), on(-10, "End of Term 1"), on(3, "Fall Break"), on(9, "End of Term 2"),
        on(90, "Last Day of School")]}})
    provider = SchoolCalendarProvider(calendar_url="https://school.example.com/calendar")
    return feeds._make_school_calendar_fetch(_ctx(providers=SimpleNamespace(education=lambda name: provider)))()


def _tv_cast(answers, tmp_path):
    mirror = CastMirror.__new__(CastMirror)
    return _snapshot(mirror, _lock=_Open(), _tvs={"1": {"id": "1", "name": "Sample TV"}}, _sessions={},
                     _picture=SimpleNamespace(missing=False))


def _tv_input(answers, tmp_path):
    television = TvInput.__new__(TvInput)
    return _snapshot(television, _heard=_Open(), _own="1.0.0.0", _active="2.0.0.0", _confirmed=True,
                     _configured_previous="2.0.0.0", _remembered=None, _previous_name="Sample")


class _Open:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _snapshot(thing, **state):
    for name, value in state.items():
        setattr(thing, name, value)
    return thing.snapshot()


def _alerts(answers, tmp_path):
    store = SpoolStore(str(tmp_path))
    store.write("victron", {"batteries": [{"name": "House", "soc": 5}]})
    return {"panes": evaluate_alerts(store)}


def _asked_screen(answers, tmp_path):
    """One composed, one that could not be made: the fields of both."""
    written = []
    store = SimpleNamespace(write=lambda feed, data, **how: written.append(data), read=lambda feed: None,
                            data=lambda feed: None, feeds=lambda: ["alerts"], cards=Cards())
    store.data = lambda feed: {"panes": {"weather": [{"message": "Gusts", "severity": "info"}]}}
    model = SimpleNamespace(has_model=True, is_available=lambda: True, complete=lambda *a, **k: '{"compose": ["alerts"]}')
    board = AskedScreens(store, model, lambda: [], limits={"failed": 0.01})
    for make in (lambda job: board.drawn(job, "page", {"frames": [{}]}, {}), lambda job: board.failed(job, "page", "why")):
        job = board.ask("Is anything the matter?", by="Sample")["id"]
        while written[-1]["step"] == "route":
            time.sleep(0.01)
        board.claim(job, "page")
        make(job)
    board.end()
    return {key: value for data in written if data for key, value in data.items()}


FEEDS = {"gps": _gps, "motion": _motion, "victron": _victron, "peplink": _peplink, "weather, a service": _open_meteo,
         "weather, a station": _tempest, "itinerary": _itinerary, "message": _message, "canvas": _canvas,
         "school-calendar": _calendar, "tv-cast": _tv_cast, "tv-input": _tv_input, "alerts": _alerts,
         "asked-screen": _asked_screen}

#: What a card names that the answers above do not bring, and why
NOT_HERE = {
    "victron": {"source", "updated"},                     # of a stand-in from the configuration
}


@pytest.fixture
def made(monkeypatch, tmp_path):
    def _made(feed):
        answers = []

        def urlopen(request, timeout=None, context=None):
            body = json.dumps(answers[-1](getattr(request, "full_url", request))).encode()
            return _Answer(body)
        monkeypatch.setattr("urllib.request.urlopen", urlopen)
        data = FEEDS[feed](answers, tmp_path)
        assert data, "nothing came of the made-up answer"
        return data
    return _made


class _Answer(_Open):
    headers = {}

    def __init__(self, body):
        self.read = lambda: body


@pytest.mark.parametrize("feed", FEEDS)
def test_the_card_names_every_field_of_the_feed(cards, made, feed):
    data = made(feed)
    assert cards.of(feed.split(",")[0]).unnamed(data) == []


def test_the_card_names_no_field_that_no_answer_brings(cards, made):
    """A name written wrong would say nothing of the field that is there."""
    seen = {}
    for feed in FEEDS:
        name = feed.split(",")[0]
        card = cards.of(name)
        seen.setdefault(name, set()).update(_named(card, made(feed)))
    for name, paths in seen.items():
        missing = {path for path in cards.of(name).fields if "**" not in path} - paths - NOT_HERE.get(name, set())
        assert missing == set(), name


def _named(card, data):
    """The fields of the card that the data has."""
    found = set()

    def walk(value, node, path):
        if "/" in node:
            found.add(path)
        if isinstance(value, dict):
            for key, item in value.items():
                token = key if key in node else "*" if "*" in node else None
                if token:
                    walk(item, node[token], f"{path}.{token}".lstrip("."))
        elif isinstance(value, list) and "[]" in node:
            for item in value:
                walk(item, node["[]"], f"{path}[]")
    walk(data, card._tree, "")
    return found


def test_a_field_nobody_named_is_found(cards):
    battery = {"batteries": [{"soc": 5, "mood": "low"}], "weather": 1}
    assert cards.of("victron").unnamed(battery) == ["batteries[].mood", "weather"]
    # A router's answer is handed on as it came: what else it has is named as that
    assert cards.of("peplink").unnamed({"wan": {"1": {"name": "x", "new": {"a": 1}}}, "new": 1}) == ["new"]


def _keys_written(part):
    """The keys the code gives a dictionary: in one it writes out, one it sets,
    or a list of names it copies."""
    keys = set()
    for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(part)))):
        named = []
        if isinstance(node, ast.Dict):
            named = node.keys
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            named = [node.slice]
        elif isinstance(node, ast.For) and isinstance(node.iter, ast.Tuple):
            named = node.iter.elts
        keys |= {key.value for key in named if isinstance(key, ast.Constant) and isinstance(key.value, str)}
    return keys


@pytest.mark.parametrize("feed, code, not_in_it", [
    ("activities", (feeds._make_activities_fetch, feeds._fetch_activities_data, feeds._memory_activity,
                    feeds._attach_memory_photos, feeds._prefer_family_photos, feeds.fetch_photos_for_activities),
     {"provider", "partial", "degraded",                   # of the envelope's source
      "kids", "museum", "outdoor", "restaurant", "unique"}),  # kinds of place, not fields
    ("area-photos", (area_photos.AreaPhotos._data, area_photos.entry), set())])
def test_the_feeds_of_the_places_and_the_photos(cards, feed, code, not_in_it):
    """Their searches are too long to run here: read in the code that writes a place or a photo."""
    written = set().union(*map(_keys_written, code)) - not_in_it
    named = {part for path in cards.of(feed).fields for part in path.replace("[]", "").split(".")}
    assert len(written) > 10
    assert written - named == set()


# ------------------------------------------------------- every feed has one

def test_every_feed_of_this_tree_has_a_card(cards):
    known = set(feeds.FEED_INFERENCE) | {MESSAGE, ASKED_SCREEN, "scheduler"}
    without = {name for name in known if cards.of(name) is None}
    assert without == set()


def test_what_a_server_writes_by_itself_at_its_start_is_on_the_cards(tmp_path):
    """The feeds that have no reading to wait for: config and the scheduler's sign of life."""
    log = []
    store = SpoolStore(str(tmp_path), log_func=log.append, cards=Cards())
    ctx = _ctx(store, secrets=SimpleNamespace(get=lambda key, default=None: default),
               policy=lambda name, default: RefreshPolicy(default), get_anchor=lambda: {},
               providers=MagicMock())
    SpoolScheduler(store, feeds.build_feeds(ctx), ctx)._heartbeat()
    assert store.data("config") and store.data("scheduler")
    assert [line for line in log if "[cards]" in line] == []


def test_a_card_is_of_a_feed_there_is(cards):
    known = {name.split(".")[0] for name in feeds.FEED_INFERENCE} | {
        MESSAGE, ASKED_SCREEN, "scheduler", "config", "layout"}
    assert set(cards.names()) - known == set()


# --------------------------------------------------------------- the table

def test_the_steps_of_every_line(cards):
    """The table the screens and the alerts go by."""
    def at(name, *values):
        return [level(cards.lines[name], value) for value in values]
    every = ["normal", *STEPS]
    assert at("battery", 50, 49, 29, 19, 9) == every
    assert at("fresh_water", 50, 49, 34, 24, 14) == every
    assert at("propane", 40, 39, 29, 19, 9) == every
    assert at("waste", 50, 51, 71, 80, 90) == every
    assert at("load", 50, 51, 66, 76, 91) == every
    assert at("gusts", 19.4, 19.5, 25, 35, 45) == every
    assert at("rain", 49, 50, 80, 100) == ["normal", "concern", "warning", "warning"]
    assert at("low_temp", 41, 40, 36, 32, 28) == every
    assert at("uv", 2, 3, 6, 8, 11) == every
    assert at("grade", 70, 69, 59) == ["normal", "serious", "crisis"]
    assert at("overdue", 0, 1, 3) == ["normal", "serious", "crisis"]


def test_a_reading_is_changed_to_the_unit_of_its_line(cards):
    gust = lambda value, source: cards.level("weather", "current_conditions.wind_gust", value, data={"source": source})
    assert gust(16, "open-meteo") == "normal"          # km/h: 10 mph
    assert gust(16, "tempest-station") == "serious"    # m/s: 36 mph
    assert gust(16, "somewhere else") is None          # no unit, no level
    room = lambda name, value: cards.level("victron", "temperatures[].temperature", value, {"name": name})
    assert room("Bedroom", 0) == "crisis" and room("Bedroom", 1) == "normal"
    assert room("Freezer", -5) == "serious" and room("Outside", -5) is None


@pytest.mark.parametrize("own, steps, said", [
    ("concern < 80, warning < 70, serious < 60", {"concern": ["<", 80], "warning": ["<", 70], "serious": ["<", 60]}, 0),
    ("crisis < 50", {"crisis": ["<", 50]}, 0),
    ("warning < 60, serious < 70", None, 1), ("warning about 60", None, 1), ("warning < 60, serious > 70", None, 1)])
def test_a_deployment_has_its_own_line_or_the_tables(own, steps, said):
    log, usual = [], load_lines()["grade"]
    config = SimpleNamespace(get_section=lambda name: {"grade": own} if name == "lines" else {})
    line = load_lines(config, log.append)["grade"]
    assert line["steps"] == (steps or usual["steps"]) and len(log) == said


# ------------------------------------------------------ what a model is given

PRIVATE = {"canvas": ["user.name", "messages[].last_message", "messages[].participants"],
           "itinerary": ["day.items[].party"], "config": ["family_name"]}


def test_a_model_is_given_nothing_private(cards, made):
    for feed, paths in PRIVATE.items():
        for path in paths:
            assert cards.of(feed).fields[path].get("private") is True, f"{feed}: {path}"
    given = cards.of("canvas").for_model(made("canvas"))
    assert set(given) == {"overdue", "upcoming", "graded", "grades"}
    assert "Robin" not in json.dumps(given) and "Teacher" not in json.dumps(given)
    assert given["overdue"][0]["name"] == "Essay"
    assert "party" not in cards.of("itinerary").for_model(made("itinerary"))["day"]["items"][0]


def test_a_model_is_given_no_field_the_card_does_not_name(cards):
    assert cards.of("victron").for_model({"batteries": [{"soc": 5, "mood": "low"}], "new": 1}) == {"batteries": [{"soc": 5}]}


@pytest.mark.parametrize("card, why", [
    ({"feed": "x", "title": "X"}, "no about"),
    ({"feed": "x", "title": "X", "about": "It.", "fields": {"a": "A"}}, "old_after_minutes"),
    ({"feed": "x", "title": "X", "about": "It.", "old_after_minutes": 5}, "no fields"),
    ({"feed": "x", "title": "X", "about": "It.", "old_after_minutes": 5, "fields": {"a": {"unit": "V"}}}, "does not say")])
def test_a_card_that_does_not_hold_together_is_refused(card, why):
    with pytest.raises(ValueError, match=why):
        Card(card)


# --------------------------------------------------------- with the feed

class TestSent:
    def test_a_reading_goes_out_with_its_age_unit_and_line(self, tmp_path):
        store = SpoolStore(str(tmp_path), cards=Cards())
        store.write("victron", {"batteries": [{"soc": 5}]})
        card = store.read("victron")["card"]
        assert card["title"] == "Power" and card["old_after_minutes"] == 30
        assert card["fields"]["batteries[].soc"] == {"unit": "%", "line": "battery"}
        assert card["lines"]["battery"]["steps"]["crisis"] == ["<", 10]
        assert "Its charge" not in json.dumps(card)   # the words are for the server's use

    def test_a_line_that_was_moved_is_a_new_version_also_after_a_restart(self, tmp_path):
        SpoolStore(str(tmp_path), cards=Cards()).write("victron", {"batteries": [{"soc": 5}]})
        first = SpoolStore(str(tmp_path), cards=Cards()).read("victron")
        config = SimpleNamespace(get_section=lambda name: {"battery": "crisis < 4"})
        moved = SpoolStore(str(tmp_path), cards=Cards(config)).read("victron")
        assert moved["data"] == first["data"] and moved["updated"] == first["updated"]
        assert moved["version"] != first["version"]
        assert moved["card"]["lines"]["battery"]["steps"] == {"crisis": ["<", 4]}

    def test_a_feed_that_has_nothing_to_say_goes_out_as_before(self, tmp_path):
        bare, with_cards = SpoolStore(str(tmp_path / "a")), SpoolStore(str(tmp_path / "b"), cards=Cards())
        for store in (bare, with_cards):
            store.write("layout.landscape", {"schema": "layout/v2"})
        assert "card" not in with_cards.read("layout.landscape")
        assert bare.read("layout.landscape")["version"] == with_cards.read("layout.landscape")["version"]

    def test_a_field_no_card_names_is_said_once(self, tmp_path):
        log = []
        store = SpoolStore(str(tmp_path), log_func=log.append, cards=Cards())
        for charge in (5, 6):
            store.write("victron", {"batteries": [{"soc": charge, "mood": "low"}]})
        assert [line for line in log if "[cards]" in line] == ["[cards] victron: its card does not name batteries[].mood"]


# --------------------------------------------------------- worked-out figures

NOW = datetime(2030, 6, 1, 13, 40, 50)


def _plan(*items, day=True, on_trip=True):
    return {"total_days": 5, "on_trip": on_trip, "day": {"number": 2, "items": list(items)} if day else None}


def test_minutes_until_the_next_thing_and_days_left():
    made = worked_out.plan(_plan({"name": "Boat", "time": "09:00"}, {"name": "Lunch", "time": "13:40"},
                                 {"name": "Dinner", "time": "17:05"}, {"name": "Any time", "time": None}), NOW)
    assert [item["minutes_until"] for item in made["day"]["items"]] == [-280, 0, 205, None]
    assert made["worked_out"] == {"next": {"name": "Dinner", "time": "17:05", "minutes_until": 205}, "days_left": 3}


def test_a_plan_without_a_day_or_after_its_last_thing():
    assert worked_out.plan(_plan(day=False), NOW)["worked_out"] == {"next": None, "days_left": None}
    assert worked_out.plan(_plan({"name": "Boat", "time": "09:00"}), NOW)["worked_out"]["next"] is None


def test_all_solar_chargers_together_or_none():
    assert worked_out.power({"solar": [{"power": 120.4}, {"power": 30}, {"power": None}]})["worked_out"] == {"solar_watts": 150.4}
    assert "worked_out" not in worked_out.power({"solar": [{"power": None}]})
    assert "worked_out" not in worked_out.power({})


def test_the_coldest_of_the_next_day_and_when_it_freezes():
    hours = [{"air_temperature": t, "local_day": 1, "local_hour": h, "icon": "x"} for h, t in enumerate([4, 1, 0, -2, 3])]
    late = [{"air_temperature": 5, "local_day": 2, "local_hour": 0}] * 19 + [{"air_temperature": -30, "local_day": 2, "local_hour": 1}]
    made = worked_out.weather({"forecast": {"hourly": hours + late}})["worked_out"]
    assert made == {"coldest_24h": {"air_temperature": -2, "local_day": 1, "local_hour": 3},
                    "freezes_at": {"air_temperature": 0, "local_day": 1, "local_hour": 2}}
    assert worked_out.weather({"forecast": {"hourly": hours[:2]}})["worked_out"]["freezes_at"] is None
    assert "worked_out" not in worked_out.weather({"forecast": {}})


# ----------------------------------------------------------------- the page

def test_the_pages_sample_cards_are_the_servers():
    """frontend/src/lcars/sample-cards.json; server/scripts/sample_cards.py writes it."""
    done = subprocess.run([sys.executable, "-c", "from scripts import sample_cards as s; print(s.render(), end='')"],
                          cwd=SERVER, capture_output=True, text=True, check=True)
    assert (SERVER.parent / "frontend/src/lcars/sample-cards.json").read_text(encoding="utf-8") == done.stdout
