"""What a deployment may write in its two files, read as a stranger would write it:
a percent sign, a list of sources with brackets, a cache around a provider, and
providers of its own."""

import pytest

from providers import registry as registry_mod
from providers.config import ConfFileConfigProvider
from providers.registry import ProviderRegistry, instantiate_provider, split_sources
from providers.secrets import ConfFileSecretsProvider
from providers.weather.base import WeatherProviderChain


@pytest.fixture
def write(tmp_path):
    def _write(text, name="dashboard.conf"):
        path = tmp_path / name
        path.write_text(text)
        return str(path)
    return _write


@pytest.mark.parametrize("written", ["pa%ss", "%", "100%", "%(home)s", "a%%b"])
def test_a_percent_sign_is_a_percent_sign(write, written):
    """One in a password ended the server at its start, with the password in the message."""
    want = written.replace("%%", "%")
    path = write(f"[secrets]\nrouter.password = {written}\n[dashboard]\nname = {written}\n")
    assert ConfFileSecretsProvider(path).get("router.password") == want
    assert ConfFileConfigProvider(path).get("dashboard.name") == want
    registry = ProviderRegistry()
    registry.load_from_file(path)


def test_a_long_key_may_go_on_in_the_next_line(write):
    """With a line break in it no request could be sent, and the refusal quotes the key."""
    secrets = ConfFileSecretsProvider(write(
        "[secrets]\nphotos.token = first-half-\n    second-half\nphotos.tokens = one,\n    two\n"))
    assert secrets.get("photos.token") == "first-half-second-half"
    assert secrets.get_provider_secrets("photos")["tokens"].split(",") == ["one", "two"]


@pytest.mark.parametrize("sources,entries", [
    ("tempest, open-meteo", ["tempest", "open-meteo"]),
    ('tempest, static({"temp": 70, "sky": "clear"}), x', ["tempest", 'static({"temp": 70, "sky": "clear"})', "x"]),
    ("diskCache(osm, time=24h), google(a(b, c), d)", ["diskCache(osm, time=24h)", "google(a(b, c), d)"]),
    (" a ,, b, ", ["a", "b"]), ("a), b", ["a)", "b"]), ("", []), (None, [])])
def test_a_list_of_sources_is_split_between_its_entries_only(sources, entries):
    assert split_sources(sources) == entries


def test_a_fixed_weather_with_two_values_can_stand_in_a_list(write):
    """Split at every comma it was two halves, and the chain had no source at all."""
    config = ConfFileConfigProvider(write(
        '[weather]\nsources = static({"temperature": 70, "conditions": "Clear"})\n'))
    now = WeatherProviderChain(config, None).get_current(10.5, -20.5)
    assert (now["temperature"], now["conditions"]) == (70, "Clear")


def test_drive_times_may_have_a_cache_around_them(write, tmp_path):
    """As the guides show it for every provider; the places then had no drive times at all."""
    config = ConfFileConfigProvider(write(
        "[poi]\nprovider = configurable\nsources = osm\n[geocoding]\nprovider = geocoding-chain\n"
        f"[routing]\nprovider = memoryCache(routing-chain, time=24h)\n[paths]\ncache_dir = {tmp_path}\n"))
    places = instantiate_provider("poi", "configurable", None, config)
    assert places._routing is not None and "routing-chain" not in str(places._routing.name)
    assert callable(places._routing.get_drive_times_batch)


def test_a_provider_that_the_deployment_brings_is_found(write, monkeypatch):
    """docs/REGISTRY_AND_EXTENSIONS.md: [registry.weather] in the dashboard's own file."""
    monkeypatch.setattr(registry_mod, "_registry", None)
    path = write("[registry.weather]\nmine = providers.weather.open_meteo.OpenMeteoProvider\n")
    assert registry_mod.init_registry([path]).get_class("weather", "mine").__name__ == "OpenMeteoProvider"
