"""Tests for the layout provider system (schema v2, static, LLM, chain)."""

import json
import os

import pytest

from providers.layout import static as static_layouts
from providers.layout.schema import validate_layout
from providers.layout.static import StaticLayoutProvider
from providers.layout.llm import LLMLayoutProvider
from providers.layout.chain import LayoutProviderChain


REPO_CATALOG = os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "..", "frontend", "src", "panes", "catalog.json"))


def _catalog():
    """A small test catalog exercising sizes and conflicts."""
    return [
        {"name": "welcome", "topic": "home", "size": {"min": 0.25, "max": 0.6},
         "aspect": "landscape", "conflictsWith": ["clock", "weather-current"]},
        {"name": "clock", "topic": "time", "size": {"min": 0.05, "max": 0.2},
         "aspect": "any"},
        {"name": "weather-current", "topic": "weather",
         "size": {"min": 0.06, "max": 0.25}, "aspect": "any"},
        {"name": "map", "topic": "travel", "size": {"min": 0.1, "max": 1.0},
         "aspect": "any"},
        {"name": "motion-speed", "topic": "travel",
         "size": {"min": 0.3, "max": 0.7}, "aspect": "landscape"},
        {"name": "victron-battery", "topic": "power",
         "size": {"min": 0.06, "max": 0.25}, "aspect": "any",
         "conflictsWith": ["victron-power"]},
        {"name": "victron-water", "topic": "water",
         "size": {"min": 0.05, "max": 0.2}, "aspect": "any",
         "conflictsWith": ["victron-power"]},
        {"name": "victron-power", "topic": "power",
         "size": {"min": 0.25, "max": 0.6}, "aspect": "landscape"},
        {"name": "photo-carousel", "topic": "ambiance",
         "size": {"min": 0.15, "max": 1.0}, "aspect": "any"},
        {"name": "activities-grid", "topic": "travel",
         "size": {"min": 0.4, "max": 1.0}, "aspect": "prefer-landscape"},
    ]


def _valid_doc():
    return {
        "schema": "layout/v2",
        "dashboard": "test",
        "formFactor": "landscape",
        "states": {
            "driving": {
                "when": {"feed": "motion", "path": "is_moving", "equals": True},
                "slots": [
                    {"pane": "motion-speed", "weight": 2},
                    {"pane": "map", "weight": 1},
                ],
            },
            "overview": {
                "dwellSeconds": 45,
                "slots": [
                    {"pane": "welcome", "weight": 2},
                    {"pane": "map", "weight": 1},
                    {"rotation": {"dwellSeconds": 30, "members": [
                        {"group": ["victron-battery", "victron-water"]},
                        {"pane": "photo-carousel"},
                    ]}},
                ],
            },
            "explore": {
                "dwellSeconds": 45,
                "slots": [{"pane": "activities-grid"}],
            },
        },
    }


class TestSchemaV2:
    def test_valid_document(self):
        ok, errors = validate_layout(_valid_doc(), catalog=_catalog())
        assert ok, errors

    def test_valid_without_catalog(self):
        # Structure-only validation when no catalog is supplied
        ok, errors = validate_layout(_valid_doc())
        assert ok, errors

    def test_state_for_a_second_display(self):
        doc = _valid_doc()
        doc["states"]["explore"]["display"] = 2
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert ok, errors
        doc["states"]["overview"]["display"] = 2
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok and any("fallback" in e for e in errors)

    def test_bad_display_rejected(self):
        for bad in (0, "2", True):
            doc = _valid_doc()
            doc["states"]["explore"]["display"] = bad
            ok, errors = validate_layout(doc, catalog=_catalog())
            assert not ok and any("display" in e for e in errors)

    def test_state_drawn_by_a_whole_screen(self):
        doc = _valid_doc()
        doc["states"]["overview"]["screen"] = "lcars"
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert ok, errors
        doc["states"]["overview"]["screen"] = "okudagram"
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok and any("screen" in e for e in errors)

    def test_lcars_colours(self):
        doc = _valid_doc()
        for name in ("ziggy", "picard", "amber", "ice", "violet"):
            doc["theme"] = {"nightMode": "auto", "lcars": name}
            ok, errors = validate_layout(doc, catalog=_catalog())
            assert ok, errors
        for gone in ("tinsel", "christmas"):
            doc["theme"]["lcars"] = gone
            ok, errors = validate_layout(doc, catalog=_catalog())
            assert not ok and any("theme.lcars" in e for e in errors)

    def test_lcars_colours_last_day(self):
        doc = _valid_doc()
        doc["theme"] = {"lcars": "amber", "lcarsUntil": "2026-12-25"}
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert ok, errors
        for bad in ("2026-12-32", "25 Dec 2026", "20261225", 20261225):
            doc["theme"]["lcarsUntil"] = bad
            ok, errors = validate_layout(doc, catalog=_catalog())
            assert not ok and any("theme.lcarsUntil" in e for e in errors)

    def test_lcars_map(self):
        doc = _valid_doc()
        for good in ("esri", "openfreemap"):
            doc["theme"] = {"lcarsMap": good}
            ok, errors = validate_layout(doc, catalog=_catalog())
            assert ok, errors
        doc["theme"] = {"lcarsMap": "open"}
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok and any("theme.lcarsMap" in e for e in errors)

    def test_wrong_schema_tag(self):
        doc = _valid_doc()
        doc["schema"] = "layout/v1"
        ok, errors = validate_layout(doc)
        assert not ok
        assert any("layout/v2" in e for e in errors)

    def test_unknown_pane_rejected(self):
        doc = _valid_doc()
        doc["states"]["overview"]["slots"][0] = {"pane": "flux-capacitor"}
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok
        assert any("unknown pane" in e for e in errors)

    def test_conflicting_panes_in_different_slots_rejected(self):
        doc = _valid_doc()
        doc["states"]["overview"]["slots"].append({"pane": "clock"})
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok
        assert any("conflict" in e for e in errors)

    def test_conflicting_panes_within_group_rejected(self):
        doc = _valid_doc()
        doc["states"]["overview"]["slots"] = [
            {"group": ["welcome", "weather-current"]},
        ]
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok
        assert any("conflict" in e for e in errors)

    def test_weighted_group_members_accepted(self):
        doc = _valid_doc()
        doc["states"]["overview"]["slots"] = [
            {"group": [
                {"pane": "welcome", "weight": 3},
                {"pane": "map", "weight": 1},
            ]},
        ]
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert ok, errors

    def test_weighted_group_member_bad_weight_rejected(self):
        doc = _valid_doc()
        doc["states"]["overview"]["slots"] = [
            {"group": [
                {"pane": "welcome", "weight": 99},
                {"pane": "map"},
            ]},
        ]
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok

    def test_weighted_group_member_conflict_still_caught(self):
        doc = _valid_doc()
        doc["states"]["overview"]["slots"] = [
            {"group": [
                {"pane": "welcome", "weight": 2},
                {"pane": "clock", "weight": 1},
            ]},
        ]
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok
        assert any("conflict" in e for e in errors)

    def test_conflicting_panes_in_same_rotation_allowed(self):
        doc = _valid_doc()
        doc["states"]["overview"]["slots"] = [
            {"pane": "map"},
            {"rotation": {"dwellSeconds": 30, "members": [
                {"pane": "welcome"},
                {"pane": "clock"},  # conflicts with welcome, but they alternate
            ]}},
        ]
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert ok, errors

    def test_conflict_symmetric_even_if_declared_one_sided(self):
        # welcome declares clock, clock does NOT declare welcome
        doc = _valid_doc()
        doc["states"]["overview"]["slots"] = [
            {"pane": "clock"},
            {"pane": "welcome"},
        ]
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok

    def test_over_budget_rejected(self):
        doc = _valid_doc()
        # welcome .25 + victron-power .25 + motion-speed .3 + activities .4 = 1.2
        doc["states"]["overview"]["slots"] = [
            {"pane": "welcome"},
            {"pane": "victron-power"},
            {"pane": "motion-speed"},
            {"pane": "activities-grid"},
        ]
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok
        assert any("over budget" in e for e in errors)

    def test_group_cost_is_sum_rotation_cost_is_max(self):
        doc = _valid_doc()
        # group(.06+.05)=.11 + rotation max(.25, .15)=.25 + welcome .25 = .61 OK
        doc["states"]["overview"]["slots"] = [
            {"pane": "welcome"},
            {"group": ["victron-battery", "victron-water"]},
            {"rotation": {"dwellSeconds": 30, "members": [
                {"pane": "victron-power"},
                {"pane": "photo-carousel"},
            ]}},
        ]
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok  # victron-power conflicts with the group members!
        # Remove the conflict: rotate photo-carousel with map instead
        doc["states"]["overview"]["slots"][2] = {
            "rotation": {"dwellSeconds": 30, "members": [
                {"pane": "map"},
                {"pane": "photo-carousel"},
            ]}}
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert ok, errors

    def test_slot_with_multiple_kinds_rejected(self):
        doc = _valid_doc()
        doc["states"]["explore"]["slots"][0] = {
            "pane": "map", "group": ["clock", "weather-current"]}
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok

    def test_group_needs_two_members(self):
        doc = _valid_doc()
        doc["states"]["explore"]["slots"][0] = {"group": ["map"]}
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok

    def test_rotation_members_can_be_groups(self):
        doc = _valid_doc()
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert ok, errors  # _valid_doc already rotates a group

    def test_weight_bounds(self):
        doc = _valid_doc()
        doc["states"]["explore"]["slots"][0]["weight"] = 50
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok

    def test_dwell_bounds(self):
        doc = _valid_doc()
        doc["states"]["overview"]["slots"][2]["rotation"]["dwellSeconds"] = 5
        ok, errors = validate_layout(doc, catalog=_catalog())
        assert not ok

    def test_no_unconditional_state_rejected(self):
        doc = _valid_doc()
        del doc["states"]["overview"]
        del doc["states"]["explore"]
        ok, errors = validate_layout(doc)
        assert not ok
        assert any("without 'when'" in e for e in errors)

    def test_ring_requires_dwell(self):
        doc = _valid_doc()
        del doc["states"]["overview"]["dwellSeconds"]
        ok, errors = validate_layout(doc)
        assert not ok


class TestStaticProvider:
    def test_loads_a_layout_file(self, tmp_path):
        (tmp_path / "test.landscape.json").write_text(json.dumps(_valid_doc()))
        provider = StaticLayoutProvider(layouts_dir=str(tmp_path))
        doc = provider.get_layout("test", "landscape")
        assert doc is not None
        assert doc["schema"] == "layout/v2"

    def test_missing_layout_returns_none(self, tmp_path):
        provider = StaticLayoutProvider(layouts_dir=str(tmp_path))
        assert provider.get_layout("spaceship", "landscape") is None

    def test_invalid_layout_returns_none(self, tmp_path):
        (tmp_path / "bad.landscape.json").write_text('{"schema": "nope"}')
        provider = StaticLayoutProvider(layouts_dir=str(tmp_path))
        assert provider.get_layout("bad", "landscape") is None


    def test_a_server_in_a_checkout_finds_the_layouts(self, tmp_path, monkeypatch):
        """No box, no setting: the deployment's own, the folder named, or the example's."""
        monkeypatch.delenv("DASHBOARD_DEPLOYMENT", raising=False)
        for form_factor in ("landscape", "portrait"):
            example = StaticLayoutProvider(layouts_dir=os.path.join(
                static_layouts._CHECKOUT, "examples", "deployment", "layouts"))
            assert example.get_layout("example", form_factor), form_factor
        assert static_layouts.checkout_layouts_dir(str(tmp_path)) == str(
            tmp_path / "examples" / "deployment" / "layouts")
        (tmp_path / "deployment").mkdir()
        assert static_layouts.checkout_layouts_dir(str(tmp_path)) == str(
            tmp_path / "deployment" / "layouts")
        (tmp_path / "mine").mkdir()
        monkeypatch.setenv("DASHBOARD_DEPLOYMENT", str(tmp_path / "mine"))
        monkeypatch.setattr(static_layouts, "DEFAULT_LAYOUTS_DIR", str(tmp_path / "no-box"))
        (tmp_path / "mine" / "layouts").mkdir()
        (tmp_path / "mine" / "layouts" / "test.landscape.json").write_text(json.dumps(_valid_doc()))
        assert StaticLayoutProvider().get_layout("test", "landscape")["schema"] == "layout/v2"


class _FakeLLM:
    def __init__(self, responses):
        self._responses = list(responses)
        self.prompts = []
        self.systems = []

    def complete_json(self, prompt, system=None, **kwargs):
        self.prompts.append(prompt)
        self.systems.append(system)
        if self._responses:
            return self._responses.pop(0)
        return None


class TestLLMProvider:
    def _context(self):
        return {"pane_catalog": _catalog(), "available_feeds":
                ["motion", "gps", "victron", "weather", "photos", "activities"],
                "alerts": {}}

    def test_valid_response_accepted(self):
        provider = LLMLayoutProvider(llm=_FakeLLM([_valid_doc()]))
        doc = provider.get_layout("test", "landscape", context=self._context())
        assert doc is not None

    def test_garbage_then_repair(self):
        provider = LLMLayoutProvider(
            llm=_FakeLLM([{"schema": "nope"}, _valid_doc()]))
        doc = provider.get_layout("test", "landscape", context=self._context())
        assert doc is not None
        assert "failed validation" in provider._llm.prompts[1]

    def test_garbage_twice_returns_none(self):
        provider = LLMLayoutProvider(
            llm=_FakeLLM([{"schema": "nope"}, {"also": "bad"}]))
        assert provider.get_layout("test", "landscape",
                                   context=self._context()) is None

    def test_prompt_includes_alert_text(self):
        fake = _FakeLLM([_valid_doc()])
        provider = LLMLayoutProvider(llm=fake)
        context = self._context()
        context["alerts"] = {"victron-water": [
            {"message": "Toilet tank 88% — needs dumping soon",
             "severity": "warning"}]}
        provider.get_layout("test", "landscape", context=context)
        prompt = fake.prompts[0]
        assert "Toilet tank 88%" in prompt
        assert "WARNING" in prompt

    def test_prompt_includes_costs_and_conflicts(self):
        fake = _FakeLLM([_valid_doc()])
        provider = LLMLayoutProvider(llm=fake)
        provider.get_layout("test", "landscape", context=self._context())
        prompt = fake.prompts[0]
        assert "cost: 0.25-0.6" in prompt
        assert "conflictsWith: clock, weather-current" in prompt

    def test_conflicting_llm_output_gets_repair_round(self):
        bad = _valid_doc()
        bad["states"]["overview"]["slots"].append({"pane": "clock"})
        fake = _FakeLLM([bad, _valid_doc()])
        provider = LLMLayoutProvider(llm=fake)
        doc = provider.get_layout("test", "landscape", context=self._context())
        assert doc is not None
        assert "conflict" in fake.prompts[1]


class _AlwaysFails:
    name = "always-fails"
    def get_layout(self, *a, **k):
        raise RuntimeError("boom")


class _Static:
    name = "static-layout"
    def get_layout(self, *a, **k):
        return _valid_doc()


class TestChain:
    def test_falls_through_to_static(self):
        chain = LayoutProviderChain(providers=[_AlwaysFails(), _Static()])
        doc = chain.get_layout("test", "landscape")
        assert doc is not None
        assert doc["_meta"]["provider"] == "static-layout"

    def test_all_fail_returns_none(self):
        chain = LayoutProviderChain(providers=[_AlwaysFails()])
        assert chain.get_layout("test", "landscape") is None

    def test_static_only_kill_switch(self):
        class FakeConfig:
            def get(self, key, default=None):
                return {"layout.sources": "static"}.get(key, default)
        chain = LayoutProviderChain(config=FakeConfig())
        assert [p.name for p in chain.providers] == ["static-layout"]
