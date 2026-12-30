"""From a sentence to a saved screen, the feeds of a new one, or neither
(providers/asked_route.py). The dashboard is made up."""

import json

import pytest

from providers import asked_route as route
from providers.cards import Card

LAYOUT = {"states": {
    "kitchen": {"slots": [{"pane": "clock"}], "dwellSeconds": 60},
    "garden": {"slots": [{"pane": "beds"}, {"group": ["clock", "pump"]}], "dwellSeconds": 60},
    "storm": {"when": {"feed": "sky", "path": "storm", "equals": True}, "slots": []},
    "pictures": {"display": 2, "slots": [{"rotation": {"members": ["beds"]}}]},
}}
KITCHEN = {"ask": "What is cooking.", "called": ["the oven", "the kitchen"], "set": {"columns": [{"frames": [
    {"title": "Oven", "widgets": [{"widget": "dial", "data": {"value": {"feed": "oven.temperature"}}}]},
    {"title": "{oven.dish}", "widgets": [{"widget": "x", "data": {"reads": "pantry", "text": "{oven.left} min"}}]}]}]}}
FEEDS = {"oven", "pantry", "sky", "plants"}


def card(feed, **more):
    return Card({"feed": feed, "title": feed.title(), "about": f"About the {feed}.", "old_after_minutes": 5,
                 "fields": {"a": "A field"}, **more})


CARDS = {"oven": card("oven", called=["the roast"]), "plants": card("plants")}


@pytest.fixture
def screens(tmp_path):
    (tmp_path / "sample.1.json").write_text(json.dumps(KITCHEN))
    return route.saved_screens([LAYOUT, None], str(tmp_path), "sample", FEEDS,
                               [{"name": "beds", "feeds": ["plants", "nothing"]}])


def test_the_saved_screens(screens):
    assert screens == [
        {"name": "kitchen", "display": 1, "for": "What is cooking.", "frames": ["Oven"],
         "reads": ["oven", "pantry"], "called": ["the oven", "the kitchen"]},
        # With no description of its own: its panes, and the feeds they need
        {"name": "garden", "display": 1, "for": "", "frames": ["beds", "clock", "pump"], "reads": ["plants"], "called": []},
        {"name": "pictures", "display": 2, "for": "", "frames": ["beds"], "reads": ["plants"], "called": []}]


def test_a_description_that_cannot_be_read_is_none(tmp_path):
    (tmp_path / "sample.1.json").write_text("{")
    assert route.saved_screens([LAYOUT], str(tmp_path), "sample", FEEDS)[0]["frames"] == ["clock"]


@pytest.mark.parametrize("sentence, screen", [
    ("Show me the oven", "kitchen"), ("show us the oven, please.", "kitchen"), ("Please open the garden screen", "garden"),
    ("Can we see the kitchen?", "kitchen"), ("garden", "garden"),
    ("clock", "garden"),            # the title of a frame of one screen only
    ("beds", None),                 # and of two
    ("Show me the oven tomorrow", None), ("How hot is the oven?", None), ("the storm", None), ("please", None),
])
def test_a_sentence_that_is_a_screens_name_needs_no_model(screens, sentence, screen):
    def ask(*asked):
        raise AssertionError("no model is to be asked")
    if screen:
        assert route.decide(sentence, screens, CARDS, ask) == {
            "kind": "show", "value": screen, "minutes": None, "by": "rule"}
    else:
        assert route.by_name(sentence, screens) is None


class Model:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def __call__(self, system, user, turns, schema):
        self.asked.append((system, user, turns, schema))
        return self.answers.pop(0)


def test_the_question_has_the_screens_and_the_cards_and_no_data(screens):
    model = Model('{"compose": ["oven"]}')
    assert route.decide("What can we eat?", screens, CARDS, model, "Monday, 5:00 PM") == {
        "kind": "compose", "value": ["oven"], "minutes": None, "by": "model"}
    (_, user, turns, schema), = model.asked
    assert '- "kitchen" (display 1): What is cooking. People call it: the oven; the kitchen. Frames: Oven. Reads: oven, pantry.' in user
    assert "- oven: Oven. About the oven. People say: the roast." in user
    assert 'The person says: "What can we eat?"' in user and "Monday, 5:00 PM" in user and "storm" not in user
    assert turns == []
    assert [next(iter(one["properties"])) for one in schema["anyOf"]] == ["show", "compose", "cannot"]


@pytest.mark.parametrize("answer, got", [
    ('```json\n{"show": "garden", "minutes": 20}\n```', ("show", "garden", 20)),
    ('Here: {"compose": ["oven", "plants", "oven"]}', ("compose", ["oven", "plants"], None)),
    ('{"cannot": "Nothing here\\n knows"}', ("cannot", "Nothing here knows", None)),
    ('{"show": "garden", "minutes": 100000}', ("show", "garden", 720)),
    ('{"show": "garden", "minutes": "soon"}', ("show", "garden", None)),
])
def test_answers_that_can_be_used(screens, answer, got):
    said = route.decide("Something else", screens, CARDS, Model(answer))
    assert (said["kind"], said["value"], said["minutes"]) == got


@pytest.mark.parametrize("wrong, why", [
    ('{"show": "storm"}', "no saved screen"), ('{"compose": ["pantry"]}', "no feed pantry"),
    ('{"compose": "oven"}', "a list"), ("I would show the garden", "no JSON object"), ('{"compose": []}', "just one of"),
    ('{"show": "garden", "cannot": "x"}', "just one of"), ('{"show": ["garden"]}', "no saved screen"),
])
def test_a_wrong_answer_goes_back_once(screens, wrong, why):
    model = Model(wrong, '{"show": "garden"}')
    assert route.decide("Something else", screens, CARDS, model)["value"] == "garden"
    turns = model.asked[1][2]
    assert turns[0] == {"role": "assistant", "content": wrong} and why in turns[1]["content"]
    with pytest.raises(ValueError, match="cannot be used"):
        route.decide("Something else", screens, CARDS, Model(wrong, wrong))


def test_no_answer(screens):
    with pytest.raises(ValueError, match="did not answer"):
        route.decide("Something else", screens, CARDS, Model(None))


def test_five_feeds_are_too_many():
    cards = {name: card(name) for name in "abcde"}
    with pytest.raises(ValueError, match="too many"):
        route.checked({"compose": list("abcde")}, [], list(cards))
