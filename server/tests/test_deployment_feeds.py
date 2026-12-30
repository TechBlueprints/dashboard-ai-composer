"""Feeds a deployment brings ([feeds] modules), and the model label every
feed carries (providers/inference.py)."""

import sys
import types
from unittest.mock import MagicMock

import pytest

from providers import inference
from spool import feeds as feeds_mod


def _ctx(settings=None, log=None):
    settings = settings or {}
    config = MagicMock()
    config.get.side_effect = lambda k, d=None: settings.get(k, d)
    config.get_bool.side_effect = lambda k, d=False: settings.get(k, d)
    config.get_int.side_effect = lambda k, d=0: settings.get(k, d)
    ctx = MagicMock()
    ctx.config = config
    ctx.policy.side_effect = lambda name, default: MagicMock(name=f"policy:{name}")
    ctx.secrets.get.side_effect = lambda k, d=None: d
    if log is not None:
        ctx.log = log.append
    return ctx


def _module(name, register):
    module = types.ModuleType(name)
    module.register_feeds = register
    sys.modules[name] = module
    return module


@pytest.fixture
def cleanup():
    before = set(sys.modules)
    yield
    for name in set(sys.modules) - before:
        if name.startswith("deployment_test_"):
            del sys.modules[name]


LABEL = inference.label("procedural", "A reading passed on as it is.")


def test_a_deployment_module_adds_its_feed(cleanup):
    def register(ctx, add):
        add("pool-temperature", lambda: {"f": 81}, "time=5m", inference=LABEL)

    _module("deployment_test_pool", register)
    log = []
    specs = {f.name: f for f in feeds_mod.build_feeds(
        _ctx({"feeds.modules": "deployment_test_pool"}, log))}
    assert specs["pool-temperature"].inference == LABEL
    assert specs["pool-temperature"].fetch() == {"f": 81}
    assert not [line for line in log if "left out" in line]


@pytest.mark.parametrize("settings, built", [
    ({}, set()),
    ({"education.provider": "canvas"}, {"education(canvas)", "education(school-calendar)"}),
    ({"hardware.victron_provider": "victron"}, {"hardware(victron)"}),
    ({"photo.airstream_sources": "immich"}, {"photo()"}),
    ({"location.provider": "manual"}, {"location()", "weather()", "poi()", "photo()", "geocoding()"}),
])
def test_only_what_a_feed_here_uses_is_built_at_the_start(settings, built):
    """The factory would build a default chain for anything, and say in the log what that lacks."""
    ctx, asked = _ctx(settings), set()
    for kind in ("location", "weather", "poi", "photo", "geocoding", "layout", "llm", "hardware", "education"):
        getattr(ctx.providers, kind).side_effect = (
            lambda *a, kind=kind: asked.add(f"{kind}({', '.join(a)})") or MagicMock())
    feeds_mod.build_feeds(ctx)
    assert asked == built | {"layout()", "llm()"}


def test_a_feed_with_no_label_is_refused_and_the_rest_stand(cleanup):
    def register(ctx, add):
        add("unlabelled", lambda: 1, "time=5m")

    _module("deployment_test_unlabelled", register)
    log = []
    names = [f.name for f in feeds_mod.build_feeds(
        _ctx({"feeds.modules": "deployment_test_unlabelled"}, log))]
    assert "unlabelled" not in names
    assert "alerts" in names
    assert any("deployment_test_unlabelled left out" in line for line in log)


@pytest.mark.parametrize("label", [
    {"level": "sometimes", "why": "A level that is not one of the three."},
    {"level": "required", "why": ""},
    "required",
])
def test_a_faulty_label_is_refused(cleanup, label):
    def register(ctx, add):
        add("faulty", lambda: 1, "time=5m", inference=label)

    _module("deployment_test_faulty", register)
    log = []
    names = [f.name for f in feeds_mod.build_feeds(
        _ctx({"feeds.modules": "deployment_test_faulty"}, log))]
    assert "faulty" not in names
    assert any("left out" in line for line in log)


def test_a_name_already_taken_is_refused(cleanup):
    def register(ctx, add):
        add("canvas", lambda: 1, "time=5m", inference=LABEL)

    _module("deployment_test_taken", register)
    log = []
    specs = [f for f in feeds_mod.build_feeds(_ctx({
        "feeds.modules": "deployment_test_taken",
        "education.provider": "canvas",
    }, log)) if f.name == "canvas"]
    assert len(specs) == 1
    assert any("already registered" in line for line in log)


def test_a_module_that_is_not_there_is_left_out(cleanup):
    log = []
    names = [f.name for f in feeds_mod.build_feeds(
        _ctx({"feeds.modules": "deployment_test_missing, "}, log))]
    assert "alerts" in names
    assert any("deployment_test_missing left out" in line for line in log)


def test_every_built_in_feed_says_whether_it_needs_a_model():
    """Each configuration switch on, so every built-in feed is registered."""
    settings = {
        "location.provider": "location-chain",
        "geocoding.provider": "geocoding-chain",
        "poi.provider": "poi-chain",
        "photo.provider": "photo-chain",
        "photo.airstream_sources": "immich",
        "hardware.victron_provider": "victron",
        "education.provider": "canvas",
        "layout.form_factors": "landscape, portrait",
    }
    ctx = _ctx(settings)
    ctx.secrets.get.side_effect = lambda k, d=None: (
        "http://llm" if k == "openwebui.endpoint" else d)
    specs = feeds_mod.build_feeds(ctx, get_peplink_provider=lambda: object(),
                                  tv_input=MagicMock(), cast_mirror=MagicMock())
    names = {f.name for f in specs}
    assert {"gps", "motion", "peplink", "tv-input", "tv-cast", "victron",
            "weather", "nearby-place", "activities", "photos",
            "airstream-photos", "canvas", "school-calendar",
            "llm-status", "alerts", "layout.landscape",
            "layout.portrait"} <= names
    for spec in specs:
        assert spec.inference, f"{spec.name}: no inference label"
        assert not inference.fault(spec.inference["level"], spec.inference["why"]), spec.name


def _config_feed(settings):
    ctx = _ctx(settings)
    feeds_mod.build_feeds(ctx)
    return next(call.args[1] for call in ctx.store.write.call_args_list if call.args[0] == "config")


def test_the_page_is_told_whether_there_is_ever_a_trip_plan(tmp_path):
    assert _config_feed({})["trip_plan"] is False
    # Set, and not there yet: the plan's frame says so itself
    assert _config_feed({"itinerary.file": str(tmp_path / "plan.json")})["trip_plan"] is True


def test_the_camera_wall_has_no_cameras_of_its_own():
    assert _config_feed({})["camera_wall_default"] == []


def test_the_camera_wall_shows_the_cameras_a_deployment_names():
    named = _config_feed({"camera-wall.default_cameras": " front_door, back_door ,"})
    assert named["camera_wall_default"] == ["front_door", "back_door"]
