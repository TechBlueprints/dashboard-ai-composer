"""Tests for the dashboard's MCP server and the custom layouts behind it."""

import copy
import http.client
import json
import os
import threading

import pytest

import dashboard_mcp as mcp
from providers.config import DefaultsConfigProvider
from providers.layout.custom import KEEP_ENTRIES, CustomLayoutStore
from providers.layout.static import StaticLayoutProvider

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CATALOG = os.path.join(REPO, "frontend", "src", "panes", "catalog.json")
KEY = "k" * 40
FEEDS = ["weather", "nearby-place", "activities", "airstream-photos", "config", "gps",
         "photos", "itinerary", "llm-status", "layout.landscape"]


def hand_written():
    return {
        "schema": "layout/v2", "dashboard": "travel", "formFactor": "landscape",
        "theme": {"nightMode": "auto"},
        "states": {
            "overview": {"screen": "lcars", "dwellSeconds": 120, "slots": [
                {"group": [{"pane": "welcome", "weight": 5.5}, {"pane": "agenda", "weight": 6.5}],
                 "direction": "column"},
                {"pane": "poi-spotlight"}]},
            "explore": {"display": 2, "screen": "lcars", "dwellSeconds": 60,
                        "slots": [{"pane": "activities-grid"}]},
        },
    }


class FakeDashboard(mcp.Dashboard):
    """The MCP side as it is; in place of the dashboard server, the real
    layout provider it would ask."""

    def __init__(self, config):
        super().__init__(config)
        self.calls = []
        self.deaf = False  # a server that does not know the custom directory
        self._server = StaticLayoutProvider(config, log_func=lambda m: None)
        self._now = self._serve()

    def _serve(self):
        doc = self._server.get_layout("travel", "landscape", {"pane_catalog": self._catalog()})
        doc.pop("_meta", None)
        return doc

    def _call(self, path, method="GET", headers=None, body=None):
        self.calls.append((method, path, headers))
        if path == "/api/message":
            self.sent = body
            return 200, {"ok": True, "message": body if "text" in body else None}
        if path == "/api/manifest":
            return 200, {"server_start": "x", "feeds": {f: {"updated": "now"} for f in FEEDS}}
        if path == "/api/feed/layout.landscape":
            return 200, {"data": copy.deepcopy(self._now)}
        if path.startswith("/api/refresh?feed=layout.landscape&source=static"):
            if not self.deaf:
                self._now = self._serve()
            return 200, {"status": "layout respool triggered"}
        if path == "/api/refresh?feed=weather":
            return 200, {"status": "refresh triggered", "feed": "weather"}
        return 404, {"error": "Not found"}


@pytest.fixture
def dash(tmp_path, monkeypatch):
    layouts = tmp_path / "layouts"
    layouts.mkdir()
    (layouts / "travel.landscape.json").write_text(json.dumps(hand_written()))
    monkeypatch.setattr(mcp, "APPLY_TIMEOUT_SECONDS", 0.3)
    return FakeDashboard(DefaultsConfigProvider({
        "dashboard.name": "travel",
        "layout.form_factors": "landscape",
        "layout.layouts_dir": str(layouts),
        "layout.custom_dir": str(tmp_path / "custom"),
        "layout.pane_catalog": CATALOG,
    }))


def packed():
    layout = hand_written()
    del layout["states"]["overview"]["screen"]
    layout["states"]["overview"]["slots"] = [{"pane": "welcome"}, {"pane": "photo-carousel"}]
    return layout


class TestCustomStore:
    def test_push_pop_and_hand_written(self, tmp_path):
        store = CustomLayoutStore(str(tmp_path))
        assert store.current("travel", "landscape") is None
        store.push("travel", "landscape", {"a": 1}, by="assistant", note="one")
        store.push("travel", "landscape", None, by="assistant", note="back")
        assert store.current("travel", "landscape") is None
        assert store.pop("travel", "landscape")["note"] == "back"
        assert store.current("travel", "landscape")["layout"] == {"a": 1}

    def test_keeps_a_limited_history(self, tmp_path):
        store = CustomLayoutStore(str(tmp_path))
        for n in range(KEEP_ENTRIES + 5):
            store.push("travel", "landscape", {"n": n})
        entries = store.entries("travel", "landscape")
        assert len(entries) == KEEP_ENTRIES
        assert entries[-1]["layout"] == {"n": KEEP_ENTRIES + 4}

    def test_names_cannot_leave_the_directory(self, tmp_path):
        with pytest.raises(ValueError):
            CustomLayoutStore(str(tmp_path)).push("../travel", "landscape", {})

    def test_a_broken_file_is_not_written_over(self, tmp_path):
        path = tmp_path / "travel.landscape.json"
        path.write_text("{")
        with pytest.raises(ValueError):
            CustomLayoutStore(str(tmp_path)).push("travel", "landscape", {})
        assert path.read_text() == "{"


class TestStatus:
    def test_says_when_the_readings_are_from(self, dash, monkeypatch):
        # Fetched just now, from a service that was last sent anything in February
        monkeypatch.setattr(dash, "_call", lambda path: (200, {"server_start": "x", "feeds": {
            "victron": {"updated": "2026-12-28T21:50:51", "read": "2026-02-10T21:30:00"},
            "weather": {"updated": "2026-12-28T21:50:52"}}}))
        assert dash.get_status("assistant")["feeds"] == {
            "victron": "2026-02-10T21:30:00", "weather": "2026-12-28T21:50:52"}


class TestProviderFallsBack:
    def test_a_custom_layout_that_no_longer_holds(self, dash, tmp_path):
        broken = packed()
        broken["states"]["overview"]["slots"] = [{"pane": "gone"}]
        CustomLayoutStore(str(tmp_path / "custom")).push("travel", "landscape", broken)
        assert dash._serve() == hand_written()

    def test_an_unreadable_custom_file(self, dash, tmp_path):
        (tmp_path / "custom").mkdir()
        (tmp_path / "custom" / "travel.landscape.json").write_text("not json")
        assert dash._serve() == hand_written()


class TestLayoutTools:
    def test_set_shows_it_and_leaves_the_hand_written_file(self, dash, tmp_path):
        result = dash.set_layout("assistant", packed(), "photos on the right")
        assert result["changed"] and dash._now == packed()
        assert json.loads((tmp_path / "layouts" / "travel.landscape.json").read_text()) == hand_written()
        got = dash.get_layout("assistant")
        assert got["set_by"]["by"] == "assistant" and got["set_by"]["note"] == "photos on the right"

    def test_a_faulty_layout_changes_nothing(self, dash):
        layout = packed()
        layout["states"]["overview"]["slots"] = [{"pane": "welcome"}, {"pane": "clock"}]
        with pytest.raises(mcp.ToolError, match="conflict"):
            dash.set_layout("assistant", layout, "x")
        assert dash._now == hand_written() and dash._history("landscape") == []

    @pytest.mark.parametrize("damage", [
        {"states": {"a": {"screen": ["lcars"], "slots": [{"pane": "welcome"}]}}},
        {"states": {"a": {"slots": [{"pane": ["welcome"]}]}}},
        {"states": []}, {"theme": {"nightMode": "dim"}}, {"theme": {"lcars": {}}},
        {"dashboard": "airstream"}, {"formFactor": "portrait"},
    ])
    def test_malformed_documents_are_faults_not_crashes(self, dash, damage):
        result = dash.check_layout("assistant", {**packed(), **damage})
        assert not result["valid"] and result["errors"]

    def test_undo_and_reset(self, dash):
        dash.set_layout("assistant", packed(), "one")
        assert dash.reset_layout("assistant", "back")["changed"]
        assert dash._now == hand_written()
        assert dash.reset_layout("assistant", "again")["changed"] is False
        assert dash.undo_layout("assistant")["showing"] == packed()
        assert dash.undo_layout("assistant")["showing"] == hand_written()
        with pytest.raises(mcp.ToolError, match="no change"):
            dash.undo_layout("assistant")

    def test_put_back_when_the_dashboard_does_not_take_it(self, dash):
        dash.set_layout("assistant", packed(), "one")
        dash.deaf = True
        with pytest.raises(mcp.ToolError, match="Not changed"):
            dash.set_layout("assistant", hand_written(), "two")
        assert [e["note"] for e in dash._history("landscape")] == ["one"]

    def test_theme_changes_only_the_colours(self, dash):
        dash.set_theme("assistant", "amber", lcars="amber", lcars_until="2031-03-14")
        assert dash._now["theme"] == {"nightMode": "auto", "lcars": "amber",
                                      "lcarsUntil": "2031-03-14"}
        assert dash._now["states"] == hand_written()["states"]
        dash.set_theme("assistant", "ice", lcars="ice")
        assert "lcarsUntil" not in dash._now["theme"]

    def test_notes_say_what_would_not_show(self, dash):
        layout = packed()
        layout["states"]["overview"]["slots"] = [{"rotation": {"dwellSeconds": 30, "members": [
            {"pane": "welcome"}, {"group": ["victron-battery", "victron-water"]}]}}]
        del layout["states"]["explore"]
        notes = " | ".join(dash.check_layout("assistant", layout)["notes"])
        assert "victron-battery has no data" in notes and "display 2" in notes
        assert "LCARS" in " ".join(dash.get_layout("assistant")["notes"])

    def test_off_without_a_custom_directory(self, dash):
        dash._custom = None
        with pytest.raises(mcp.ToolError, match="off here"):
            dash.set_layout("assistant", packed(), "x")


class TestOtherTools:
    def test_refresh(self, dash):
        assert dash.refresh_feed("assistant", "weather")["feed"] == "weather"
        for feed in ("nope", "layout.landscape", "config"):
            with pytest.raises(mcp.ToolError):
                dash.refresh_feed("assistant", feed)

    def test_panes_say_what_has_no_data(self, dash):
        panes = {p["name"]: p for p in dash.list_panes("assistant")["panes"]}
        assert panes["victron-battery"]["feeds_missing_on_this_dashboard"] == ["victron"]
        assert panes["welcome"]["feeds_missing_on_this_dashboard"] == []

    def test_tv_input_sends_the_pages_header(self, dash):
        with pytest.raises(mcp.ToolError, match="no TV input control"):
            dash.switch_tv_input("assistant", "previous")
        assert dash.calls[-1] == ("POST", "/api/tv-input?to=previous",
                                  {"X-Dashboard-Action": "tv-input"})

    def test_messages(self, dash):
        assert dash.show_message("assistant", "Dinner", 30)["showing"] == "Dinner"
        assert dash.sent == {"text": "Dinner", "seconds": 30, "sender": "Assistant", "person": False}
        assert dash.calls[-1][2]["X-Dashboard-Action"] == "message"
        dash.show_message("assistant", "Dinner", sender="Alex")
        assert dash.sent["sender"] == "Alex" and dash.sent["person"] is True
        dash.show_message("assistant", "Dinner", sender="assistant")
        assert dash.sent["sender"] == "Assistant" and dash.sent["person"] is False
        assert dash.clear_message("assistant") == {"cleared": True} and dash.sent == {}
        tool = next(t for t in mcp.TOOLS if t["name"] == "show_message")
        assert mcp.check_arguments(tool, {"text": "a", "seconds": True})
        assert not mcp.check_arguments(tool, {"text": "a", "seconds": 30})

    def test_every_tool_has_a_method_and_reads_are_named_as_reads(self, dash):
        for tool in mcp.TOOLS:
            assert callable(getattr(dash, tool["name"]))
            reads = tool["name"].startswith(("get_", "list_", "check_"))
            assert tool["annotations"]["readOnlyHint"] is reads


class TestHttp:
    @pytest.fixture
    def ask(self, dash):
        server = mcp.McpServer(("127.0.0.1", 0), dash, mcp.parse_keys(f"assistant:{KEY}"))
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def ask(body, method="POST", path="/mcp", **headers):
            headers = {"Authorization": f"Bearer {KEY}", **headers}
            connection = http.client.HTTPConnection(*server.server_address, timeout=5)
            data = body if isinstance(body, (str, type(None))) else json.dumps(body)
            connection.request(method, path, data, headers)
            response = connection.getresponse()
            text = response.read()
            connection.close()
            return response.status, json.loads(text) if text else None

        yield ask
        server.shutdown()
        server.server_close()

    def rpc(self, method, **params):
        return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}

    def test_only_with_a_key_and_not_from_a_web_page(self, ask):
        ping = self.rpc("ping")
        assert ask(ping)[0] == 200
        assert ask(ping, Authorization="")[0] == 401
        assert ask(ping, Authorization="Bearer wrong")[0] == 401
        assert ask(ping, Authorization="Bearer \xe9")[0] == 401
        assert ask(ping, Origin="http://evil.example")[0] == 403
        assert ask(None, "GET", "/health", Authorization="") == (200, {"status": "ok"})

    def test_handshake(self, ask):
        _, reply = ask(self.rpc("initialize", protocolVersion="2025-06-18"))
        assert reply["result"]["protocolVersion"] == "2025-06-18"
        _, reply = ask(self.rpc("initialize", protocolVersion="2099-01-01"))
        assert reply["result"]["protocolVersion"] == mcp.PROTOCOL_VERSIONS[-1]
        assert ask({"jsonrpc": "2.0", "method": "notifications/initialized"}) == (202, None)

    def test_calls(self, ask, dash):
        _, reply = ask(self.rpc("tools/call", name="set_theme",
                                arguments={"note": "x", "lcars": "violet"}))
        assert reply["result"]["isError"] is False and dash._now["theme"]["lcars"] == "violet"
        for arguments in ({"lcars": "pink", "note": "x"}, {"lcars": "ice"},
                          {"note": 5, "lcars": "ice"}, {"note": "x", "colour": "ice"}):
            _, reply = ask(self.rpc("tools/call", name="set_theme", arguments=arguments))
            assert reply["result"]["isError"] is True
        assert ask(self.rpc("tools/call", name="_change"))[1]["error"]["code"] == -32602
        assert ask(self.rpc("server/discover"))[1]["error"]["code"] == -32601

    def test_bad_requests(self, ask):
        assert ask("{")[0] == 400
        assert ask('{"jsonrpc":"2.0","id":1,"method":"ping","params":{"a":NaN}}')[0] == 400
        assert ask([self.rpc("ping")])[1]["error"]["code"] == -32600
        assert ask("x" * (mcp.MAX_BODY_BYTES + 1))[0] == 413
        assert ask(None, "GET")[0] == 405

    def test_a_refused_caller_hears_why_though_it_is_still_sending(self, ask):
        body = "x" * (8 * mcp.MAX_BODY_BYTES)    # more than the sockets hold between them
        for status, headers in ((413, {}), (401, {"Authorization": ""}), (403, {"Origin": "http://evil.example"})):
            assert [ask(body, **headers)[0] for _ in range(5)] == [status] * 5
        assert ask(body, path="/elsewhere")[0] == 404


def test_keys():
    assert mcp.parse_keys(f"assistant:{KEY}, x:{'y' * 32}") == {KEY: "assistant", "y" * 32: "x"}
    assert mcp.parse_keys("") == {} and mcp.parse_keys("no-id") == {}
    with pytest.raises(ValueError):
        mcp.parse_keys("assistant:short")
