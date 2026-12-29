"""A source that fails is heard of (providers/failures.py), though the next one answers."""

import urllib.error
from unittest.mock import MagicMock

import pytest

from providers import failures
from providers.llm import OpenAIProvider
from providers.photo.base import PhotoProviderChain
from providers.photo.flickr import FlickrProvider
from providers.poi.configurable import ConfigurablePOIProvider
from providers.weather.base import WeatherProviderChain
from providers.weather.open_meteo import OpenMeteoProvider


@pytest.fixture(autouse=True)
def nothing_said(monkeypatch):
    monkeypatch.setattr(failures, "_said", {})


def _refuse(monkeypatch, code):
    def urlopen(request, timeout=None, context=None):
        raise urllib.error.HTTPError("https://service.example/?key=secret-key", code, "Refused", {}, None)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)


def test_the_same_failure_is_said_once_an_hour(monkeypatch, capsys):
    now = [1000.0]
    monkeypatch.setattr(failures.time, "monotonic", lambda: now[0])
    for wait in (0, 60, 3000):
        now[0] += wait
        failures.say("weather: example", TimeoutError("timed out"))
    assert capsys.readouterr().out == "[weather: example] TimeoutError: timed out; trying the next\n"
    failures.say("weather: example", ValueError("no JSON"))
    failures.say("weather: another", TimeoutError("timed out"))
    now[0] += 3600
    failures.say("weather: example", TimeoutError("timed out"))
    assert len(capsys.readouterr().out.splitlines()) == 3


def test_a_refusal_with_another_number_is_another_failure(monkeypatch, capsys):
    for code in (403, 403, 429):
        failures.say("photo: example", urllib.error.HTTPError("https://service.example", code, "Refused", {}, None))
    assert [line.split("Error ")[1][:3] for line in capsys.readouterr().out.splitlines()] == ["403", "429"]


@pytest.mark.parametrize("words", [
    "unknown url type: 'htps://service.example/?key=secret-key'",
    "Invalid header value b'secret-key\\n'",
])
def test_neither_an_address_nor_a_header_is_repeated(words, capsys):
    """A key can stand in either."""
    failures.say("photo: example", ValueError(words))
    said = capsys.readouterr().out
    assert "ValueError" in said and "secret-key" not in said


def test_a_source_that_keeps_its_own_failure_quiet_says_it_too(monkeypatch, capsys):
    _refuse(monkeypatch, 403)
    assert OpenMeteoProvider().get_all(10.5, -20.5) is None
    assert FlickrProvider("secret-key").search("A bridge", 10.5, -20.5) is None
    assert OpenAIProvider("secret-key").complete("Hello") is None
    said = capsys.readouterr().out
    assert all(source in said for source in ("open-meteo", "flickr", "openai"))
    assert said.count("403") == 3 and "secret-key" not in said


@pytest.mark.parametrize("chain, ask", [
    (PhotoProviderChain, lambda chain: chain.search("A bridge")),
    (WeatherProviderChain, lambda chain: chain.get_all(10.5, -20.5)),
])
def test_a_chain_says_which_source_it_goes_past(chain, ask, capsys):
    first, second = MagicMock(), MagicMock()
    first.name = "first"
    for question in ("search", "get_all"):
        getattr(first, question).side_effect = TypeError("a missing field")
        getattr(second, question).return_value = "https://pictures.example/1.jpg"
    asked = chain.__new__(chain)
    asked._providers, asked._provider_names = [first, second], ["first", "second"]
    assert ask(asked) == "https://pictures.example/1.jpg"
    assert "first] TypeError: a missing field; trying the next" in capsys.readouterr().out


def test_the_search_for_places_goes_on_and_says_which_source_it_went_past(capsys):
    broken, whole = MagicMock(), MagicMock()
    broken.name, whole.name = "broken", "whole"
    broken.search.side_effect = TypeError("a missing field")
    whole.search.return_value = [{"name": "Mill"}]
    asked = ConfigurablePOIProvider.__new__(ConfigurablePOIProvider)
    asked._discovery_providers = [broken, whole]
    assert asked._discover(10.5, -20.5, "museum", {}, 1000, 5) == [{"name": "Mill", "source": "whole"}]
    assert "[places: broken] TypeError: a missing field" in capsys.readouterr().out
