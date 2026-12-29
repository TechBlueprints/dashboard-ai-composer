"""Looks: whole-screen designs a layout state can ask for by name. LCARS is
this tree's own; these tests add a made-up second one the way a deployment
would, from a folder outside the tree."""

import copy
import json
import os
import re
import subprocess
import sys

import pytest

import dashboard_mcp as mcp
from providers.config import DefaultsConfigProvider
from providers.layout import catalog as catalog_mod
from providers.layout.schema import validate_layout
from providers.layout.static import StaticLayoutProvider

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC = os.path.join(REPO, "frontend", "src")
CATALOG = os.path.join(SRC, "panes", "catalog.json")
LABEL = {"level": "procedural", "why": "It draws what it is given."}
PLAIN = {"name": "plain", "title": "Plain", "description": "A clock and the place.",
         "themes": ["paper", "ink"], "settings": {"Size": ["roomy", "dense"]}, "inference": LABEL}


def _own_looks():
    with open(CATALOG) as f:
        return json.load(f)["looks"]


def _layout(screen=None, theme=None):
    state = {"slots": [{"pane": "welcome"}]}
    if screen is not None:
        state["screen"] = screen
    return {"schema": "layout/v2", "dashboard": "travel", "formFactor": "landscape",
            "theme": theme or {}, "states": {"overview": state}}


# ---------------------------------------------------------------- catalogue

def test_this_trees_look_is_lcars_and_its_entry_is_sound():
    looks, refusals = catalog_mod.load_repo_looks()
    assert refusals == []
    assert [look["name"] for look in looks] == ["lcars"]
    assert looks == _own_looks()


def test_the_catalogues_themes_are_the_ones_the_page_draws():
    """catalog.json is what the server checks a layout against; themes.ts is
    what the LCARS screen can draw."""
    with open(os.path.join(SRC, "lcars", "themes.ts")) as f:
        drawn = re.search(r"LCARS_THEMES = \[([^\]]*)\]", f.read()).group(1)
    lcars = next(look for look in _own_looks() if look["name"] == "lcars")
    assert lcars["themes"] == re.findall(r'"([a-z]+)"', drawn)


def test_every_look_of_the_catalogue_is_entered_in_the_page():
    """A look named <name> is entered by src/<name>/look.tsx."""
    for look in _own_looks():
        with open(os.path.join(SRC, look["name"], "look.tsx")) as f:
            assert re.search(rf"\b{look['name']}: {{", f.read()), look["name"]


def test_nothing_outside_its_folder_imports_lcars():
    """The page reaches LCARS through the table of looks only."""
    reaching = []
    for folder, _, files in os.walk(SRC):
        if os.path.join(SRC, "lcars") in folder:
            continue
        for name in files:
            if name.endswith((".ts", ".tsx")):
                with open(os.path.join(folder, name)) as f:
                    if re.search(r"""(from|import)\s*\(?\s*["'][./]*/lcars/""", f.read()):
                        reaching.append(os.path.relpath(os.path.join(folder, name), SRC))
    assert reaching == []


def test_a_deployments_look_is_added_after_this_trees():
    looks, refusals = catalog_mod.merge_looks(_own_looks(), [("plain.catalog.json", [PLAIN])])
    assert [look["name"] for look in looks] == ["lcars", "plain"] and refusals == []


@pytest.mark.parametrize("change, said", [
    ({"name": "lcars"}, "already in the catalogue"),
    ({"name": "Plain"}, "lower-case"),
    ({"name": "look"}, "lower-case"),
    ({"name": "plain-2"}, "lower-case"),
    ({"themes": []}, "themes"),
    ({"themes": "paper"}, "themes"),
    ({"settings": {"size": ["roomy"]}}, "settings"),
    ({"settings": {"Until": ["roomy"]}}, "settings"),
    ({"settings": {"Size": []}}, "settings"),
    ({"inference": None}, "inference"),
    ({"inference": {"level": "maybe", "why": "Not one of the three levels."}}, "inference"),
])
def test_a_faulty_look_is_refused(change, said):
    looks, refusals = catalog_mod.merge_looks(_own_looks(), [("x.catalog.json", [dict(PLAIN, **change)])])
    assert [look["name"] for look in looks] == ["lcars"]
    assert len(refusals) == 1 and said in refusals[0]


def test_the_file_a_box_reads_carries_the_looks(tmp_path):
    """catalog.py prints what deploy.sh writes to /etc/dashboard/panes.json."""
    folder = tmp_path / "deployment"
    folder.mkdir()
    (folder / "plain.catalog.json").write_text(json.dumps({"looks": [PLAIN]}))
    script = os.path.join(REPO, "server", "providers", "layout", "catalog.py")
    alone = subprocess.run([sys.executable, script], capture_output=True, text=True, check=True)
    with open(CATALOG) as f:
        assert alone.stdout == f.read()  # nothing brought: this tree's file, byte for byte
    merged = subprocess.run([sys.executable, script, str(folder)], capture_output=True, text=True, check=True)
    written = tmp_path / "panes.json"
    written.write_text(merged.stdout)
    assert [look["name"] for look in catalog_mod.load_looks(str(written))] == ["lcars", "plain"]
    assert len(catalog_mod.load(str(written))) == len(json.loads(alone.stdout)["panes"])


def test_a_file_from_before_there_were_looks_says_nothing_of_them(tmp_path):
    old = tmp_path / "panes.json"
    old.write_text(json.dumps({"panes": []}))
    assert catalog_mod.load_looks(str(old)) is None
    assert catalog_mod.load_looks(str(tmp_path / "missing.json")) is None


# ------------------------------------------------------------- layout check

def test_a_layout_may_ask_for_any_look_of_the_catalogue():
    looks = _own_looks() + [PLAIN]
    for doc in (_layout("plain", {"plain": "ink", "plainSize": "dense", "plainUntil": "2031-03-14"}),
                _layout("lcars", {"lcars": "amber", "lcarsMap": "openfreemap", "look": "plain"}),
                _layout(None, {"look": "plain", "plain": "paper"})):
        assert validate_layout(doc, looks=looks) == (True, []), doc


@pytest.mark.parametrize("screen, theme, said", [
    ("nosuch", {}, "states.overview.screen"),
    ("", {}, "states.overview.screen"),
    (["plain"], {}, "states.overview.screen"),
    ("plain", {"plain": "neon"}, "theme.plain:"),
    ("plain", {"plainSize": "huge"}, "theme.plainSize"),
    ("plain", {"plainUntil": "soon"}, "theme.plainUntil"),
    ("plain", {"look": "nosuch"}, "theme.look"),
    ("lcars", {"lcars": "paper"}, "theme.lcars:"),
    ("lcars", {"lcarsMap": "dense"}, "theme.lcarsMap"),
    # A misspelt one was taken, and changed nothing
    ("lcars", {"nightmode": "off"}, "theme.nightmode: no such setting"),
    ("plain", {"plainsize": "dense"}, "theme.plainsize: no such setting"),
    ("plain", {"nightMode": "dim"}, "theme.nightMode must be one of"),
])
def test_a_layout_asking_for_what_no_look_has_is_refused(screen, theme, said):
    ok, errors = validate_layout(_layout(screen, theme), looks=_own_looks() + [PLAIN])
    assert not ok and len(errors) == 1 and said in errors[0], errors


def test_without_being_told_the_check_uses_the_catalogues_own_looks():
    assert validate_layout(_layout("lcars", {"lcars": "picard"}))[0]
    ok, errors = validate_layout(_layout("plain"))
    assert not ok and "must be one of ['lcars']" in errors[0]


def test_with_no_looks_known_a_layouts_look_is_not_checked():
    """A box whose catalogue file was written before there were looks."""
    assert validate_layout(_layout("plain", {"plain": "neon", "lcars": "pink"}), looks=None)[0]
    assert not validate_layout(_layout(["plain"]), looks=None)[0]  # a name it must still be


def test_the_layout_provider_checks_against_the_looks_it_is_given(tmp_path):
    (tmp_path / "travel.landscape.json").write_text(json.dumps(_layout("plain", {"plain": "ink"})))
    provider = StaticLayoutProvider(DefaultsConfigProvider({"layout.layouts_dir": str(tmp_path)}),
                                    log_func=lambda m: None)
    assert provider.get_layout("travel", "landscape", {"looks": _own_looks()}) is None
    served = provider.get_layout("travel", "landscape", {"looks": _own_looks() + [PLAIN]})
    assert served["states"]["overview"]["screen"] == "plain"


# ---------------------------------------------------------------------- MCP

def test_with_lcars_alone_the_colours_tool_is_what_it_was():
    tool = next(t for t in mcp.tools_for(_own_looks()) if t["name"] == "set_theme")
    assert list(tool["inputSchema"]["properties"]) == ["night_mode", "lcars", "lcars_until", "note", "form_factor"]
    assert tool["inputSchema"]["properties"]["lcars"]["enum"] == ["amber", "ice", "picard", "violet", "ziggy"]
    assert tool["inputSchema"]["required"] == ["note"]
    assert '"screen": "lcars"' in mcp.instructions_for(_own_looks())
    assert "LCARS" in mcp.instructions_for(_own_looks())


def test_the_colours_tool_offers_every_look():
    tool = next(t for t in mcp.tools_for(_own_looks() + [PLAIN]) if t["name"] == "set_theme")
    properties = tool["inputSchema"]["properties"]
    assert list(properties) == ["night_mode", "lcars", "lcars_until", "plain", "plain_until", "note", "form_factor"]
    assert properties["plain"]["enum"] == ["ink", "paper"] and "Plain" in properties["plain"]["description"]
    assert "paper" in properties["plain_until"]["description"]
    assert '"lcars" or "plain"' in mcp.instructions_for(_own_looks() + [PLAIN])
    assert "screen" not in mcp.instructions_for([])
    # the fixed tools are not changed by asking
    assert "plain" not in json.dumps(mcp.tools_for(_own_looks()))


class _Dashboard(mcp.Dashboard):
    """The MCP side as it is, over a layout provider in place of the server."""

    def __init__(self, config, looks):
        super().__init__(config)
        self._given = looks
        self._server = StaticLayoutProvider(config, log_func=lambda m: None)
        self._now = self._serve()

    def _serve(self):
        doc = self._server.get_layout("travel", "landscape",
                                      {"pane_catalog": self._catalog(), "looks": self._given})
        doc.pop("_meta", None)
        return doc

    def _call(self, path, method="GET", headers=None, body=None):
        if path == "/api/manifest":
            return 200, {"server_start": "x", "feeds": {"config": {"updated": "now"}, "layout.landscape": {"updated": "now"}}}
        if path == "/api/feed/layout.landscape":
            return 200, {"data": copy.deepcopy(self._now)}
        if path.startswith("/api/refresh?feed=layout.landscape"):
            self._now = self._serve()
            return 200, {"status": "layout respool triggered"}
        return 404, {"error": "Not found"}


@pytest.fixture
def plain_dash(tmp_path, monkeypatch):
    """A dashboard whose catalogue file carries a second look."""
    layouts = tmp_path / "layouts"
    layouts.mkdir()
    (layouts / "travel.landscape.json").write_text(json.dumps(_layout("plain", {"nightMode": "auto"})))
    with open(CATALOG) as f:
        own = json.load(f)
    merged = tmp_path / "panes.json"
    merged.write_text(json.dumps({"panes": own["panes"], "looks": own["looks"] + [PLAIN]}))
    monkeypatch.setattr(mcp, "APPLY_TIMEOUT_SECONDS", 0.3)
    return _Dashboard(DefaultsConfigProvider({
        "dashboard.name": "travel", "layout.form_factors": "landscape",
        "layout.layouts_dir": str(layouts), "layout.custom_dir": str(tmp_path / "custom"),
        "layout.pane_catalog": str(merged)}), own["looks"] + [PLAIN])


def _ask(dash, name, **arguments):
    reply = mcp.answer(dash, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": name, "arguments": arguments}}, "tester")
    return reply["result"]["isError"], reply["result"]["content"][0]["text"]


def test_a_second_looks_colours_are_set_through_the_mcp_server(plain_dash):
    listed = mcp.answer(plain_dash, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, "tester")
    tool = next(t for t in listed["result"]["tools"] if t["name"] == "set_theme")
    assert "plain" in tool["inputSchema"]["properties"]
    hello = mcp.answer(plain_dash, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, "tester")
    assert '"lcars" or "plain"' in hello["result"]["instructions"]

    assert "drawn by the Plain design" in json.loads(_ask(plain_dash, "get_layout")[1])["notes"][0]
    failed, _ = _ask(plain_dash, "set_theme", note="ink", plain="ink", plain_until="2031-03-14")
    assert not failed
    assert plain_dash._now["theme"] == {"nightMode": "auto", "plain": "ink", "plainUntil": "2031-03-14"}
    failed, _ = _ask(plain_dash, "set_theme", note="paper", plain="paper")
    assert not failed and plain_dash._now["theme"] == {"nightMode": "auto", "plain": "paper"}
    failed, _ = _ask(plain_dash, "set_theme", note="amber too", lcars="amber")
    assert not failed and plain_dash._now["theme"]["lcars"] == "amber"

    for arguments in ({"note": "x", "plain": "neon"}, {"note": "x", "nosuch": "ink"},
                      {"note": "x", "plain_until": "soon"}, {"note": "x"}):
        failed, said = _ask(plain_dash, "set_theme", **arguments)
        assert failed, arguments
    assert "night_mode, lcars, lcars_until, plain and plain_until" in said
    assert plain_dash._now["theme"]["plain"] == "paper"
