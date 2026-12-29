"""The TV's input over HDMI-CEC (providers/hardware/cec). cec-ctl is faked
throughout: no test may send anything on a real bus."""

import json
import subprocess
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from providers.config import ConfFileConfigProvider
from providers.hardware import cec
from providers.hardware.cec import TvInput, connected_displays, tv_input_from_config

INFO = """Driver Info:
\tDriver Name                : amdgpu
\tAdapter Name               : DP-4
\tPhysical Address           : {address}
\tLogical Address Mask       : {mask}
"""
SENT = "\nTransmit from Playback Device 2 to TV (8 to 0):\nX\n\tSequence: 1 Tx Timestamp: 1.0s\n"
LOST = SENT + "\tTx, Not Acknowledged (1), Max Retries\n"
OURS, HOTEL = "2.0.0.0", "1.0.0.0"


def heard(message, address, by="Received from", which=""):
    """Lines as cec-ctl --monitor prints them."""
    return [f"{by} Playback Device 1 to all (4 to 15): {message} (0x82):\n",
            f"\t{which}phys-addr: {address}\n"]


class Bus:
    """Stands in for cec-ctl: records commands, answers from `replies`."""

    def __init__(self):
        self.address, self.mask = OURS, "0x0100"
        self.commands, self.replies, self.on_send = [], {}, {}

    def run(self, command, **kwargs):
        assert isinstance(command, list) and not kwargs.get("shell")
        assert kwargs["timeout"] <= 10
        assert command[:3] == ["cec-ctl", "-d", "/fake/cec0"]
        args = command[3:]
        if not args:
            return SimpleNamespace(returncode=0, stderr="",
                                   stdout=INFO.format(address=self.address, mask=self.mask))
        self.commands.append(" ".join(args))
        for word, act in self.on_send.items():
            if word in args:
                act()
        out = next((r for w, r in self.replies.items() if w in args), SENT)
        return SimpleNamespace(returncode=0, stdout=out, stderr="")


@pytest.fixture
def drm(tmp_path):
    def connect(*states):
        for i, state in enumerate(states):
            (tmp_path / "drm" / f"card{i}-DP-{i}").mkdir(parents=True, exist_ok=True)
            (tmp_path / "drm" / f"card{i}-DP-{i}" / "status").write_text(state + "\n")
        return str(tmp_path / "drm")
    connect("connected", "disconnected", "connected")
    return connect


@pytest.fixture
def bus(monkeypatch):
    fake = Bus()
    monkeypatch.setattr(cec.subprocess, "run", fake.run)
    monkeypatch.setattr(cec.subprocess, "Popen", MagicMock(
        side_effect=lambda *a, **k: MagicMock(stdout=[], poll=lambda: None)))
    monkeypatch.setattr(cec.os.path, "exists", lambda p: p == "/fake/cec0")
    monkeypatch.setattr(cec, "ANSWER_SECONDS", 0.02)
    return fake


@pytest.fixture
def make(drm, bus, tmp_path):
    def _make(**kwargs):
        kwargs.setdefault("log", lambda m: None)
        return TvInput(device="/fake/cec0", drm_dir=str(tmp_path / "drm"),
                       state_file=str(tmp_path / "tv-input.json"),
                       previous_name="Hotel", **kwargs)
    return _make


def say(tv, *lines):
    tv._listen(MagicMock(stdout=list(lines)))


class TestState:
    def test_second_display_with_cec(self, make):
        state = make().state()
        assert state["connected"] is True and state["address"] == OURS
        assert state["current"] is None and state["previous_name"] == "Hotel"

    def test_looking_sends_nothing_and_only_listens(self, make, bus):
        tv = make()
        tv.state()
        tv.state()
        assert bus.commands == []
        assert cec.subprocess.Popen.call_count == 1
        assert cec.subprocess.Popen.call_args.args[0] == [
            "cec-ctl", "-d", "/fake/cec0", "-s", "--monitor"]

    def test_one_display_only(self, make, drm):
        drm("connected", "disconnected", "disconnected")
        assert make().state() == {"connected": False}

    def test_nothing_plugged_into_the_adapter(self, make, bus):
        bus.address = "f.f.f.f"
        assert make().state() == {"connected": False}

    def test_no_adapter(self, make, monkeypatch):
        monkeypatch.setattr(cec.os.path, "exists", lambda p: False)
        assert make().state() == {"connected": False}

    @pytest.mark.parametrize("error", [
        FileNotFoundError("cec-ctl"), subprocess.TimeoutExpired("cec-ctl", 6)])
    def test_no_cec_ctl(self, make, monkeypatch, error):
        monkeypatch.setattr(cec.subprocess, "run", MagicMock(side_effect=error))
        assert make().state() == {"connected": False}

    def test_unplugging_forgets_the_input_but_not_the_way_back(self, make, drm):
        tv = make()
        tv.state()
        say(tv, *heard("ACTIVE_SOURCE", "3.0.0.0"))
        drm("connected", "disconnected", "disconnected")
        assert tv.state() == {"connected": False}
        drm("connected", "disconnected", "connected")
        state = tv.state()
        assert state["current"] is None and state["previous_address"] == "3.0.0.0"

    def test_counts_connected_connectors(self, drm):
        assert connected_displays(drm()) == 2
        assert connected_displays("/nowhere") == 0


class TestBus:
    @pytest.mark.parametrize("lines,current", [
        (heard("ACTIVE_SOURCE", HOTEL), "previous"),
        (heard("ACTIVE_SOURCE", OURS, by="Transmitted by"), "dashboard"),
        (heard("SET_STREAM_PATH", OURS), "dashboard"),
        (heard("ROUTING_CHANGE", OURS, which="orig-")
         + ["\tnew-phys-addr: 1.0.0.0\n"], "previous"),
        (heard("ACTIVE_SOURCE", "0.0.0.0"), "elsewhere"),
        # Only asked for by us, or not about the source
        (heard("ACTIVE_SOURCE", HOTEL, by="Transmitted by"), None),
        (heard("SET_STREAM_PATH", HOTEL, by="Transmitted by"), None),
        (heard("REPORT_PHYSICAL_ADDR", HOTEL), None),
        (heard("ACTIVE_SOURCE", HOTEL) + heard("INACTIVE_SOURCE", HOTEL), None),
    ])
    def test_what_is_said_sets_the_input(self, make, lines, current):
        tv = make()
        tv.state()
        say(tv, *lines)
        assert tv.snapshot()["current"] == current

    def test_a_change_is_passed_on(self, make):
        tv = make()
        tv.state()
        tv.on_change = MagicMock()
        say(tv, *heard("ACTIVE_SOURCE", HOTEL), *heard("ACTIVE_SOURCE", HOTEL))
        tv.on_change.assert_called_once()
        assert tv.on_change.call_args.args[0]["current"] == "previous"


class TestToDashboard:
    def test_commands(self, make, bus):
        tv = make()
        tv.state()
        say(tv, *heard("ACTIVE_SOURCE", HOTEL))
        result = tv.switch("dashboard")
        assert result["ok"] and result["state"]["current"] == "dashboard"
        assert bus.commands == ["-s --to 0 --image-view-on",
                                "-s --active-source phys-addr=2.0.0.0"]

    def test_uses_the_adapters_own_address(self, make, bus):
        bus.address = "3.1.0.0"
        make().switch("dashboard")
        assert bus.commands[-1] == "-s --active-source phys-addr=3.1.0.0"

    def test_registers_when_the_adapter_has_no_logical_address(self, make, bus):
        bus.mask = "0x0000"
        make().switch("dashboard")
        assert bus.commands[0] == "-s --playback -o Dashboard"

    def test_asks_for_and_keeps_the_way_back(self, make, bus):
        bus.replies["--request-active-source"] = SENT + "".join(heard("ACTIVE_SOURCE", "4.0.0.0"))
        make().switch("dashboard")
        assert bus.commands[0] == "-s --request-active-source"
        # A new process: the service was restarted
        assert make().state()["previous_address"] == "4.0.0.0"

    def test_lost_message_is_a_failure(self, make, bus):
        bus.replies["--active-source"] = LOST
        result = make().switch("dashboard")
        assert not result["ok"] and result["state"]["current"] is None


INACTIVE = "-s --to 0 --inactive-source phys-addr=2.0.0.0"


class TestToPrevious:
    def test_every_step_when_nobody_answers(self, make, bus):
        result = make().switch("previous")
        assert bus.commands == [INACTIVE,
                                "-s --set-stream-path phys-addr=1.0.0.0",
                                "-s --active-source phys-addr=1.0.0.0"]
        assert result["ok"] and result["state"]["current"] == "previous"
        assert result["state"]["confirmed"] is False

    def test_stops_once_the_other_input_is_announced(self, make, bus):
        tv = make()
        bus.on_send["--set-stream-path"] = lambda: say(tv, *heard("ACTIVE_SOURCE", HOTEL))
        result = tv.switch("previous")
        assert len(bus.commands) == 2
        assert result["state"]["confirmed"] is True

    def test_an_answer_from_elsewhere_does_not_stop_it(self, make, bus):
        tv = make()
        bus.on_send["--inactive-source"] = lambda: say(tv, *heard("ACTIVE_SOURCE", "0.0.0.0"))
        tv.switch("previous")
        assert len(bus.commands) == 3

    def test_configured_address_wins(self, make, bus):
        tv = make(previous="3.0.0.0")
        tv.state()
        say(tv, *heard("ACTIVE_SOURCE", "4.0.0.0"))
        tv.switch("previous")
        assert bus.commands[1] == "-s --set-stream-path phys-addr=3.0.0.0"

    def test_never_names_our_own_port(self, make, bus):
        bus.address = "1.0.0.0"
        make().switch("previous")
        assert bus.commands == ["-s --to 0 --inactive-source phys-addr=1.0.0.0"]

    def test_failure_when_no_message_gets_through(self, make, bus):
        for word in ("--inactive-source", "--set-stream-path", "--active-source"):
            bus.replies[word] = LOST
        assert make().switch("previous")["ok"] is False

    def test_each_step_and_its_output_is_logged(self, make):
        lines = []
        make(log=lines.append).switch("previous")
        for word in ("--inactive-source", "--set-stream-path", "--active-source"):
            assert any(f"{word} " in line and "exit 0" in line for line in lines)


class TestSwitch:
    def test_only_the_two_actions(self, make, bus):
        assert make().switch("--standby")["error"] == "unknown action"
        assert bus.commands == []

    def test_repeated_taps_do_not_stack(self, make, bus):
        tv = make()
        second = []
        bus.on_send["--image-view-on"] = lambda: second.append(tv.switch("dashboard"))
        assert tv.switch("dashboard")["ok"]
        assert second == [{"ok": False, "error": "busy"}]
        assert tv.switch("dashboard")["ok"]

    def test_nothing_is_sent_without_a_tv(self, make, bus, drm):
        drm("connected", "disconnected", "disconnected")
        assert make().switch("dashboard")["error"] == "no TV connected"
        assert bus.commands == []


class TestConfig:
    def _config(self, tmp_path, text):
        path = tmp_path / "dashboard.conf"
        path.write_text(text)
        return ConfFileConfigProvider(str(path))

    @pytest.mark.parametrize("text", ["[dashboard]\nname = x\n", "[tv-input]\nenabled = false\n"])
    def test_off_unless_turned_on(self, tmp_path, monkeypatch, text):
        run = MagicMock()
        monkeypatch.setattr(cec.subprocess, "run", run)
        monkeypatch.setattr(cec.subprocess, "Popen", run)
        assert tv_input_from_config(self._config(tmp_path, text), print) is None
        run.assert_not_called()

    def test_bad_address_is_ignored(self):
        assert TvInput(previous="HDMI 1")._target() == "1.0.0.0"


class TestEndpoint:
    @pytest.fixture
    def post(self, monkeypatch):
        import dashboard_server as ds
        self.tv = MagicMock()
        self.tv.switch.return_value = {"ok": True, "state": {"connected": True}}
        self.store = MagicMock()
        monkeypatch.setattr(ds, "tv_input", self.tv)
        monkeypatch.setattr(ds, "store", self.store)
        self.ds, self.monkeypatch = ds, monkeypatch
        server = ThreadingHTTPServer(("127.0.0.1", 0), ds.DashboardHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def _post(to="dashboard", method="POST", headers=None):
            headers = {"X-Dashboard-Action": "tv-input"} if headers is None else headers
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}/api/tv-input?to={to}",
                method=method, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=5) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, None
        yield _post
        server.shutdown()
        server.server_close()

    def test_switches_and_spools_the_new_state(self, post):
        assert post("previous")[0] == 200
        self.tv.switch.assert_called_once_with("previous")
        self.store.write.assert_called_once_with(
            "tv-input", {"connected": True}, persist=False)

    def test_not_without_the_pages_header(self, post):
        assert post(headers={})[0] == 403
        self.tv.switch.assert_not_called()

    @pytest.mark.parametrize("method", ["GET", "OPTIONS"])
    def test_only_post(self, post, method):
        assert post(method=method)[0] in (404, 501)
        self.tv.switch.assert_not_called()

    @pytest.mark.parametrize("error,status", [
        ("unknown action", 400), ("busy", 409), ("no TV connected", 409), (None, 502)])
    def test_failures(self, post, error, status):
        self.tv.switch.return_value = {"ok": False, **({"error": error} if error else {})}
        assert post()[0] == status

    def test_not_there_when_off(self, post):
        self.monkeypatch.setattr(self.ds, "tv_input", None)
        assert post()[0] == 404


class TestFeed:
    @pytest.mark.parametrize("on", [True, False])
    def test_registered_only_when_on(self, tmp_path, on):
        from spool.feeds import FeedContext, build_feeds
        from spool.store import SpoolStore
        path = tmp_path / "dashboard.conf"
        path.write_text("[dashboard]\nname = x\n")
        ctx = FeedContext(providers=MagicMock(), config=ConfFileConfigProvider(str(path)),
                          secrets=MagicMock(get=lambda *a: None),
                          store=SpoolStore(str(tmp_path / "spool")), log=lambda m: None,
                          get_gps=dict, get_motion=dict, get_anchor=dict)
        tv = MagicMock() if on else None
        assert ("tv-input" in [f.name for f in build_feeds(ctx, tv_input=tv)]) is on
