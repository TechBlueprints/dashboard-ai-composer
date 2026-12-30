"""What a model is given for a screen that was asked for, and what that screen
points at (providers/asked_view.py). The feeds are made up."""

import json
from datetime import datetime, timedelta

import pytest

from providers.asked_view import health, notes, offered, view
from providers.cards import Card, Cards
from spool.store import SpoolStore

POOL = {
    "feed": "pool", "title": "Pool", "about": "The pool's water and its pump.", "called": ["the pool"],
    "old_after_minutes": 15,
    "fields": {
        "water": {"is": "The water's temperature", "unit": "°C", "shown": "°F"},
        "rain": {"is": "Rain today", "unit": "mm", "shown": "in"},
        "far": {"is": "How far it is", "unit": "km", "shown": "mi"},
        "depth": {"is": "How deep it is", "unit": "m", "shown": "fathoms"},
        "wind": {"is": "The wind", "unit": {"a": "km/h", "b": "m/s"}, "shown": "mph"},
        "source": "Who measured it",
        "tanks[].kind": "What it holds",
        "tanks[].level": {"is": "How full it is", "unit": "%",
                          "line": {"by": "kind", "pick": [["waste", "waste"], ["", "fresh_water"]]}},
        "tanks[].serial": {"is": "The maker's number", "model": False},
        "keyholder": {"is": "Who has the key", "private": True},
        "pump": "Whether the pump runs",
    },
}
DATA = {"water": 25.0, "rain": 6.0, "far": 10, "depth": 2, "wind": 10, "source": "a",
        "tanks": [{"kind": "waste", "level": 34, "serial": "x1"}], "keyholder": "Somebody", "unheard_of": 1}


@pytest.fixture
def store(tmp_path):
    cards = Cards()
    cards.add(POOL)
    made = SpoolStore(str(tmp_path), cards=cards)
    made.write("pool", DATA)
    return made


def test_the_view_has_the_units_people_read_and_nothing_private(store):
    pool = view(store, ["pool"])["pool"]
    assert pool == {"water": 77.0, "rain": 0.24, "far": 6.2, "depth": 2, "wind": 6.2, "source": "a",
                    "tanks": [{"kind": "waste", "level": 34}]}
    store.write("pool", {**DATA, "source": "b"})
    assert view(store, ["pool"])["pool"]["wind"] == 22.4
    said = json.dumps(view(store, ["pool"])) + notes(store, ["pool"])
    assert not any(word in said for word in ("Somebody", "keyholder", "x1", "serial", "unheard_of"))


def test_a_feed_that_is_not_there_is_left_out(store):
    assert set(view(store, ["pool", "nothing"])) == {"pool", "feed_health", "now"}


def test_the_notes_say_what_is_in_the_view_with_its_unit_and_line(store):
    said = notes(store, ["pool"])
    assert "- water: The water's temperature (°F)" in said
    assert "- depth: How deep it is (m)" in said, "a unit that cannot be changed stays as it is"
    assert "waste: concern > 50" in said and "any other: concern < 50" in said
    assert "- pump" not in said, "it is not in the data"


@pytest.mark.parametrize("source, minutes, said", [
    ({}, 4, "read 4 minutes ago"), ({}, 0, "read just now"), ({}, 16, "STALE: last read 16 minutes ago"),
    ({}, 60, "STALE: last read 1 hour ago"), ({}, 3 * 1440 + 5, "STALE: last read 3 days ago"),
    ({"stand_in": True}, 0, "STALE: a stand-in from the settings, no reading"),
])
def test_how_old_a_feed_is(source, minutes, said):
    now = datetime.now().astimezone()
    updated = (now - timedelta(minutes=minutes)).isoformat()
    assert health(Card(POOL), {"source": source, "updated": updated}, now.timestamp()) == said


def test_what_the_readings_are_from_counts_and_not_when_they_were_fetched():
    now = datetime.now().astimezone()
    envelope = {"updated": now.isoformat(), "source": {"read": (now - timedelta(hours=2)).isoformat()}}
    assert health(Card(POOL), envelope, now.timestamp()) == "STALE: last read 2 hours ago"
    ageless = Card({**POOL, "old_after_minutes": None, "never_old_because": "It is a pool"})
    assert health(ageless, envelope, now.timestamp()) == "does not age"


def test_what_a_screen_can_be_composed_from(store):
    store.write("config", {"dashboard": "sample"})       # its card says: for no screen
    store.write("motion", {"last_stopped": "x"})         # nothing a model has a use for
    store.write("nobody", {"a": 1})                      # no card
    store.write("alerts", None)                          # nothing now
    assert offered(store) == ["pool"]


def test_the_view_never_has_more_than_the_card_gives(store):
    card = store.cards.of("pool")
    def paths(value, at=""):
        if isinstance(value, dict):
            return {p for key, item in value.items() for p in paths(item, f"{at}.{key}")}
        return {p for item in value for p in paths(item, f"{at}[]")} if isinstance(value, list) else {at}
    assert paths(view(store, ["pool"])["pool"]) == paths(card.for_model(DATA))
