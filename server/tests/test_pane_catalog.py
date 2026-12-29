"""The pane catalog (layout LLM's vocabulary) must match the React registry,
and each must be well formed."""

import json
import os
import re

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CATALOG = os.path.join(REPO, "frontend", "src", "panes", "catalog.json")
REGISTRY = os.path.join(REPO, "frontend", "src", "panes", "registry.tsx")

VALID_ASPECTS = {"landscape", "portrait", "prefer-landscape",
                 "prefer-portrait", "any"}


def _catalog_panes():
    with open(CATALOG) as f:
        return json.load(f)["panes"]


def _catalog_names():
    return {p["name"] for p in _catalog_panes()}


def _registry_names():
    with open(REGISTRY) as f:
        source = f.read()
    match = re.search(r"PANE_REGISTRY[^=]*=\s*\{(.*?)\n\};", source, re.DOTALL)
    assert match, "PANE_REGISTRY literal not found in registry.tsx"
    return set(re.findall(r'^\s*"?([\w-]+)"?:\s*\w+,', match.group(1), re.MULTILINE))


def _member_name(member):
    """A group member is a bare pane name or {"pane": name, "weight": n}."""
    return member["pane"] if isinstance(member, dict) else member


def test_registry_implements_every_catalog_pane():
    missing = _catalog_names() - _registry_names()
    assert not missing, f"catalog panes missing from registry.tsx: {missing}"


def test_registry_has_no_unknown_panes():
    extra = _registry_names() - _catalog_names()
    assert not extra, f"registry.tsx panes not in catalog.json: {extra}"


def test_catalog_entries_are_well_formed():
    for pane in _catalog_panes():
        name = pane.get("name")
        assert name, "catalog entry missing name"
        assert pane.get("topic"), f"{name}: missing topic"
        assert pane.get("description"), f"{name}: missing description"
        assert isinstance(pane.get("feeds"), list), f"{name}: missing feeds"

        size = pane.get("size")
        assert isinstance(size, dict), f"{name}: missing size"
        minimum, maximum = size.get("min"), size.get("max")
        assert isinstance(minimum, (int, float)), f"{name}: size.min missing"
        assert isinstance(maximum, (int, float)), f"{name}: size.max missing"
        assert 0 < minimum <= maximum <= 1.0, \
            f"{name}: invalid size range {minimum}-{maximum}"

        assert pane.get("aspect") in VALID_ASPECTS, \
            f"{name}: invalid aspect {pane.get('aspect')!r}"


def test_conflicts_reference_real_panes():
    names = _catalog_names()
    for pane in _catalog_panes():
        for other in pane.get("conflictsWith", []):
            assert other in names, \
                f"{pane['name']}: conflictsWith unknown pane {other!r}"


# --- whether a pane needs a model, and the panes a deployment brings ---------

from providers import inference
from providers.layout import catalog as catalog_mod
from spool.feeds import FEED_INFERENCE


def test_every_pane_says_whether_it_needs_a_model():
    for pane in _catalog_panes():
        label = pane.get("inference")
        assert isinstance(label, dict), f"{pane['name']}: no inference label"
        problem = inference.fault(label.get("level"), label.get("why"))
        assert not problem, f"{pane['name']}: {problem}"


def test_no_pane_called_procedural_reads_a_feed_that_requires_a_model():
    for pane in _catalog_panes():
        if pane["inference"]["level"] != inference.PROCEDURAL:
            continue
        needy = [f for f in pane.get("feeds", [])
                 if FEED_INFERENCE.get(f, {}).get("level") == inference.REQUIRED]
        assert not needy, f"{pane['name']} is procedural but reads {needy}"


def test_every_feed_a_pane_reads_is_labelled():
    """"config" is written once at start and is no scheduled feed."""
    for pane in _catalog_panes():
        for feed in pane.get("feeds", []):
            assert feed == "config" or feed in FEED_INFERENCE, (
                f"{pane['name']} reads {feed}, which has no inference label")


LABEL = {"level": "procedural", "why": "One reading, shown as it is."}


def _entry(name, **more):
    return dict({"name": name, "topic": "home", "feeds": [], "inference": LABEL}, **more)


def test_a_deployments_pane_is_added_after_this_trees():
    panes, refusals = catalog_mod.merge([_entry("clock")], [("pool.catalog.json", [_entry("pool")])])
    assert [p["name"] for p in panes] == ["clock", "pool"]
    assert refusals == []


def test_a_deployments_pane_with_a_taken_name_is_refused():
    panes, refusals = catalog_mod.merge(
        [_entry("clock")],
        [("a.catalog.json", [_entry("clock"), _entry("pool")]),
         ("b.catalog.json", [_entry("pool")])])
    assert [p["name"] for p in panes] == ["clock", "pool"]
    assert len(refusals) == 2 and all("already in the catalogue" in r for r in refusals)


def test_a_deployments_pane_without_a_label_is_refused():
    unlabelled = _entry("pool"); del unlabelled["inference"]
    wrong = _entry("spa", inference={"level": "maybe", "why": "Not one of the three levels."})
    panes, refusals = catalog_mod.merge([_entry("clock")], [("a.catalog.json", [unlabelled, wrong, {}])])
    assert [p["name"] for p in panes] == ["clock"]
    assert len(refusals) == 3


def test_the_repository_brings_nothing_of_its_own():
    """The composer's deployment folder is empty, so its merged catalogue is
    catalog.json itself."""
    panes, refusals = catalog_mod.load_repo()
    assert refusals == []
    assert panes == _catalog_panes()


def test_the_layout_hash_does_not_move_with_the_label():
    from spool.feeds import _catalog_hash
    with_labels = _catalog_panes()
    without = [{k: v for k, v in p.items() if k != "inference"} for p in with_labels]
    assert _catalog_hash(with_labels) == _catalog_hash(without)
