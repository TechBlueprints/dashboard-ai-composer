"""Every provider says whether it needs a model (providers/inference.py), and
the one table of all the labels (docs/inference.json) is up to date."""

import importlib
import json
import os

import pytest

from providers import inference
from providers.registry import ProviderRegistry

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

#: Provider classes that are not loaded by name from the registry
OUTSIDE_THE_REGISTRY = [
    "providers.layout.llm.LLMLayoutProvider",
    "providers.hardware.cast.CastMirror",
    "providers.hardware.cec.TvInput",
    "providers.motion.motion_manager.MotionManager",
    "providers.screen_message.MessageBoard",
    "providers.message_writer.MessageWriter",
    "providers.asked_screen.AskedScreens",
    "providers.layout.custom.CustomLayoutStore",
    # modules whose work is a model's, with no class of their own
    "providers.geocoding.lodging",
    "providers.poi.photo_caption",
]


def _registered():
    registry = ProviderRegistry()
    registry.load_defaults()
    return sorted((kind, name, path)
                  for kind, names in registry._classes.items()
                  for name, path in names.items())


def test_the_levels_are_the_three():
    assert list(inference.LEVELS) == ["procedural", "recommended", "required"]


@pytest.mark.parametrize("level,why,ok", [
    ("procedural", "A reading passed on as it is.", True),
    ("sometimes", "A reading passed on as it is.", False),
    ("required", "", False),
    ("required", None, False),
    (None, "A reading passed on as it is.", False),
])
def test_a_label_needs_one_of_the_levels_and_a_reason(level, why, ok):
    assert (inference.fault(level, why) is None) is ok
    if not ok:
        with pytest.raises(ValueError):
            inference.label(level, why)


def test_every_registered_provider_is_labelled():
    assert len(_registered()) > 40
    for kind, name, path in _registered():
        module_path, class_name = path.rsplit(".", 1)
        try:
            provider_class = getattr(importlib.import_module(module_path), class_name)
        except ImportError:
            continue    # an optional package is not installed here
        assert inference.of(provider_class), f"{kind}/{name} ({path}) has no INFERENCE label"


@pytest.mark.parametrize("path", OUTSIDE_THE_REGISTRY)
def test_providers_outside_the_registry_are_labelled(path):
    try:
        part = importlib.import_module(path)
    except ImportError:
        module_path, class_name = path.rsplit(".", 1)
        part = getattr(importlib.import_module(module_path), class_name)
    assert inference.of(part), f"{path} has no INFERENCE label"


def test_the_registry_refuses_a_class_with_no_label(capsys):
    registry = ProviderRegistry()
    registry._classes["weather"] = {
        "unlabelled": "tests.test_inference_labels.Unlabelled",
        "labelled": "tests.test_inference_labels.Labelled",
    }
    assert registry.get_class("weather", "unlabelled") is None
    assert "no INFERENCE label" in capsys.readouterr().out
    assert registry.get_class("weather", "labelled") is Labelled


class Unlabelled:
    pass


class Labelled:
    INFERENCE = inference.label("procedural", "A reading passed on as it is.")


def test_the_table_of_labels_is_up_to_date():
    """docs/inference.json is written by server/scripts/inference_table.py."""
    from scripts import inference_table

    with open(os.path.join(REPO, "docs", "inference.json")) as f:
        assert f.read() == inference_table.render(), (
            "docs/inference.json is stale: run server/scripts/inference_table.py")
