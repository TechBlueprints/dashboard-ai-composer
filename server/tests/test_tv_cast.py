"""The mirror on Cast TVs (providers/hardware/cast), against a stand-in TV
(fake_cast_tv) that loses packets, disappears, or is given something else to
show. No Cast device, ffmpeg or avahi is used."""

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import MagicMock

import pytest

from providers.config import ConfFileConfigProvider
from providers.hardware import cast
from providers.hardware.cast import (
    CastMirror, cast_mirror_from_config, decode_message, encode_message,
    is_key_frame, parse_browse, parse_feedback, split_frames)
from tests.fake_cast_tv import FakeTv, certificate

SIZE = (1920, 1080, 30, 8.0)


@pytest.fixture(scope="session")
def tls(tmp_path_factory):
    return certificate(tmp_path_factory.mktemp("tv"))


class FakePicture:
    """Frames of several packets, every tenth a key frame."""

    missing = False

    def __init__(self, command, log, on_frame, changed):
        self.on_frame, self.wanted, self.sent = on_frame, False, []

    def want(self, wanted):
        self.wanted, before = wanted, self.wanted
        if wanted and not before:
            threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        number = 0
        while self.wanted:
            data = b"%06d" % number * (4000 if number % 10 == 0 else 700)
            self.sent.append(data)
            self.on_frame(time.monotonic(), number % 10 == 0, data)
            number += 1
            time.sleep(0.01)


def until(condition, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def room(tls, monkeypatch, tmp_path):
    """room(n, **tv) -> (mirror, [tv...])"""
    monkeypatch.setattr(cast, "Picture", FakePicture)
    monkeypatch.setattr(cast, "RETRY_SECONDS", (0.1,))
    made = []

    def make(count=1, **options):
        tvs = [FakeTv(*tls, seed=n, **options) for n in range(count)]
        fixed = [{"id": f"tv{n}", "name": f"TV {n}", "address": "127.0.0.1", "port": tv.port}
                 for n, tv in enumerate(tvs)]
        mirror = CastMirror([], SIZE, fixed=fixed, state_file=str(tmp_path / "cast.json"))
        mirror.look()
        made.append((mirror, tvs))
        return mirror, tvs
    yield make
    for mirror, tvs in made:
        mirror.set("all", False)
        for tv in tvs:
            tv.close()


def status(mirror, n=0):
    return mirror.snapshot()["tvs"][n]["status"]


class TestMirror:
    @pytest.mark.parametrize("loss", [0.0, 0.1])
    def test_every_frame_arrives_whole_and_in_order(self, room, loss):
        mirror, (tv,) = room(loss=loss)
        assert mirror.set("tv0", True)["ok"]
        assert until(lambda: len(tv.frames) > 300)  # past the 8 bits of a frame's number
        got = [data for _, data in tv.frames[:300]]
        first = mirror._picture.sent.index(got[0])
        assert got == mirror._picture.sent[first:first + 300]
        assert tv.frames[0][0]  # starts on a key frame
        assert tv.timestamps == sorted(set(tv.timestamps))
        assert tv.reports > 1
        if loss:
            assert tv.nacks
        assert tv.offers[0]["castMode"] == "mirroring"

    def test_four_at_once_and_not_a_fifth(self, room):
        mirror, tvs = room(5)
        for n in range(4):
            assert mirror.set(f"tv{n}", True)["ok"]
        assert until(lambda: all(len(tv.frames) > 60 for tv in tvs[:4]))
        assert mirror.set("tv4", True)["error"] == "no more than 4"
        assert len({tv.offers[0]["supportedStreams"][0]["aesKey"] for tv in tvs[:4]}) == 4
        # One goes, the others stay
        mirror.set("tv1", False)
        assert until(lambda: tvs[1].stops == 1)
        assert [status(mirror, n) for n in range(4)] == ["on", "off", "on", "on"]
        assert mirror.set("tv4", True)["ok"]

    def test_the_picture_is_made_only_while_somebody_watches(self, room):
        mirror, (tv,) = room()
        assert not mirror._picture.wanted
        mirror.set("tv0", True)
        assert mirror._picture.wanted
        mirror.set("tv0", False)
        assert not mirror._picture.wanted

    def test_comes_back_after_the_tv_was_off(self, room):
        mirror, (tv,) = room()
        mirror.set("tv0", True)
        assert until(lambda: len(tv.frames) > 5)
        tv.drop()
        count = len(tv.frames)
        assert until(lambda: tv.launches == 2 and len(tv.frames) > count + 5)
        assert status(mirror) == "on"

    @pytest.mark.parametrize("while_away", [False, True])
    def test_a_tv_showing_something_else_is_left_alone(self, room, while_away):
        mirror, (tv,) = room()
        mirror.set("tv0", True)
        assert until(lambda: len(tv.frames) > 5)
        if while_away:
            tv.drop()
        tv.show("DISNEY")
        assert until(lambda: status(mirror) == "ended")
        assert mirror.snapshot()["tvs"][0]["error"] == "Showing something else"
        time.sleep(0.3)
        assert (tv.launches, tv.stops, tv.app) == (1, 0, "DISNEY")
        assert not mirror._picture.wanted
        # Until it is asked for again
        assert mirror.set("tv0", True)["ok"]
        assert until(lambda: status(mirror) == "on")

    def test_a_silent_tv_is_noticed(self, room, monkeypatch):
        monkeypatch.setattr(cast, "SILENT_SECONDS", 1)
        mirror, (tv,) = room()
        tv.mute = True
        mirror.set("tv0", True)
        assert until(lambda: tv.launches > 1)

    @pytest.mark.parametrize("refuse,said", [
        ("launch", "Mirroring refused"), ("offer", "Picture turned down")])
    def test_a_refusal_is_told(self, room, refuse, said):
        mirror, _ = room(refuse=refuse)
        mirror.set("tv0", True)
        assert until(lambda: mirror.snapshot()["tvs"][0]["error"] == said)

    def test_what_was_on_is_on_after_a_restart(self, room, tmp_path):
        mirror, (tv,) = room()
        mirror.set("tv0", True)
        assert until(lambda: status(mirror) == "on")
        saved = (tmp_path / "cast.json").read_text()
        mirror.set("tv0", False)
        assert until(lambda: tv.stops == 1)
        assert json.loads((tmp_path / "cast.json").read_text()) == {"on": []}
        # In a file of its own: the first mirror is not gone, as after a restart, and still writes to its
        (tmp_path / "kept.json").write_text(saved)
        again = CastMirror([], SIZE, state_file=str(tmp_path / "kept.json"))
        try:
            assert until(lambda: status(again) == "on")
        finally:
            again.set("all", False)

    def test_a_press_does_not_wait_for_a_look(self, room, monkeypatch):
        mirror, _ = room()
        looking = threading.Event()
        monkeypatch.setattr(mirror, "_find", lambda: (looking.set(), time.sleep(1), [])[2])
        thread = threading.Thread(target=mirror.look)
        thread.start()
        assert looking.wait(2)
        began = time.monotonic()
        assert mirror.set("tv0", True)["ok"]
        assert time.monotonic() - began < 0.5
        thread.join()

    def test_a_tv_with_a_new_address_is_found_again(self, room, tls):
        mirror, (tv,) = room()
        mirror.set("tv0", True)
        assert until(lambda: status(mirror) == "on")
        tv.close()
        moved = FakeTv(*tls)
        try:
            mirror._fixed = [{**mirror._fixed[0], "port": moved.port}]
            mirror.look()
            assert until(lambda: len(moved.frames) > 5)
        finally:
            moved.close()

    def test_no_picture_is_made_for_a_tv_that_does_not_answer(self, room, monkeypatch):
        mirror, (tv,) = room()
        tv.close()
        mirror.set("tv0", True)
        assert until(lambda: status(mirror) == "waiting")
        assert until(lambda: not mirror._picture.wanted)
        assert mirror.snapshot()["tvs"][0]["error"] == "No answer"
        monkeypatch.setattr(cast, "GIVE_UP_SECONDS", 0)
        assert until(lambda: status(mirror) == "ended")

    def test_unknown_tv(self, room):
        mirror, _ = room()
        assert mirror.set("other", True)["error"] == "unknown TV"
        assert mirror.set("all", True)["error"] == "unknown TV"


class TestPicture:
    KEY = b"\\0\\0\\0\\1\\011\\020\\0\\0\\1\\145x"

    def test_says_when_there_is_none_to_take(self, monkeypatch):
        """As ffmpeg does with no display connected, and then with one."""
        monkeypatch.setattr(cast, "NO_PICTURE_REST", 0.05)
        frames, told = [], []
        picture = cast.Picture(["sh", "-c", "echo No usable planes >&2; exit 1"], print,
                               lambda *frame: frames.append(frame), lambda: told.append(1))
        picture.want(True)
        assert until(lambda: picture.missing)
        picture._command = ["sh", "-c", f"while printf '{self.KEY.decode()}'; do sleep 0.01; done"]
        assert until(lambda: len(frames) > 3 and not picture.missing)
        assert frames[0][1]
        picture.want(False)
        assert until(lambda: picture._process is None)
        assert not picture.missing and len(told) == 2


class TestTheTestSender:
    """scripts/cast_test.py reads what macOS's dns-sd prints (taken from a run)."""

    @pytest.fixture
    def script(self):
        import importlib.util
        import os
        path = os.path.join(os.path.dirname(cast.__file__), "..", "..", "scripts", "cast_test.py")
        spec = importlib.util.spec_from_file_location("cast_test", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_browse(self, script):
        assert script.parse_dns_sd_browse(
            "Browsing for _googlecast._tcp.local.\nDATE: ---Thu 2 Jan 2031---\n"
            "22:41:21.889  ...STARTING...\n"
            "Timestamp     A/R    Flags  if Domain               Service Type         Instance Name\n"
            "22:41:21.896  Add        3   1 local.               _googlecast._tcp.    Cast test parse\n"
            "22:41:21.896  Add        2  14 local.               _googlecast._tcp.    Cast test parse\n"
            "22:41:22.100  Rmv        0  14 local.               _googlecast._tcp.    Gone\n"
            "22:41:22.300  Add        2  14 local.               _googlecast._tcp.    LG-1f\n"
        ) == ["Cast test parse", "LG-1f"]

    def test_lookup_and_address(self, script):
        assert script.parse_dns_sd_lookup(
            "Lookup Cast test parse._googlecast._tcp.local.\n22:41:23.896  ...STARTING...\n"
            "22:41:23.897  Cast\\032test\\032parse._googlecast._tcp.local. can be reached at "
            "Some-Mac.local.:8009 (interface 14) Flags: 1\n"
            " fn=Living\\ Room\\ é ca=4101 id=x1 md=LG\\ TV\n"
        ) == {"host": "Some-Mac.local.", "port": 8009,
              "said": {"fn": "Living Room é", "ca": "4101", "id": "x1", "md": "LG TV"}}
        assert script.parse_dns_sd_lookup("22:41:23.896  ...STARTING...\n") is None
        assert script.parse_dns_sd_address(
            "Timestamp     A/R  Flags         IF  Hostname          Address      TTL\n"
            "22:42:07.312  Add  40000002      14  Some-Mac.local.   198.51.100.104   4500\n"
        ) == "198.51.100.104"
        assert script.parse_dns_sd_address("22:42:07.312  ...STARTING...\n") == ""

    def test_what_a_tv_says_of_itself(self, script):
        assert script.parse_own_name(json.dumps({
            "name": "Room 1234 Living", "ssid": "Guest", "public_key": "x" * 300,
            "net": {"ip_address": "192.0.2.3", "mac_address": "AA:BB"},
            "device_info": {"model_name": "LG TV"},
        })) == {"name": "Room 1234 Living", "model": "LG TV", "address": "192.0.2.3",
                "hardware address": "AA:BB", "network": "Guest"}
        assert script.parse_own_name("<html>not found</html>") == {}
        assert script.parse_own_name("[1]") == {}

    def test_the_line_for_the_config(self, script):
        assert script.tvs_line([
            {"id": "192.0.2.3", "name": "Living, Room=1", "address": "192.0.2.3", "port": 8009},
            {"id": "192.0.2.4:9000", "name": "192.0.2.4:9000", "address": "192.0.2.4", "port": 9000},
        ]) == "tvs = Living  Room 1=192.0.2.3, TV 2=192.0.2.4:9000"

    def test_the_picture_keys_are_not_printed(self, script):
        said = script.short({"offer": {"supportedStreams": [{"aesKey": "ab", "aesIvMask": "cd", "ssrc": 5}]}})
        assert "ab" not in said and "cd" not in said and '"ssrc":5' in said


class TestParts:
    def test_message_there_and_back(self):
        text = json.dumps({"type": "X", "pad": "é" * 300})
        assert decode_message(encode_message("a", "b", "c", text)) == {
            "source": "a", "destination": "b", "namespace": "c", "payload": text}

    def test_feedback_widens_frame_numbers(self):
        body = (b"\0\0\0\2\0\0\0\1CAST" + bytes([0xFE, 2, 1, 0x90])
                + bytes([0xFF, 0, 5, 0b101]) + bytes([1, 0xFF, 0xFF, 0]))
        packet = bytes([0x8F, 206, 0, len(body) // 4]) + body
        assert parse_feedback(packet, 1, 2, newest=515) == {
            "acked": 510, "missing": [(511, 5), (511, 6), (511, 8), (513, 0xFFFF)]}
        assert parse_feedback(packet, 1, 3, newest=515) is None
        assert parse_feedback(packet[:-3], 1, 2, newest=515) is None

    def test_nothing_acknowledged_yet(self):
        body = b"\0\0\0\2\0\0\0\1CAST" + bytes([0xFF, 0, 1, 0x90])
        assert parse_feedback(bytes([0x8F, 206, 0, 4]) + body, 1, 2, newest=3)["acked"] == -1

    def test_split_frames(self):
        key = b"\0\0\0\1\x09\x10\0\0\0\1\x67aa\0\0\1\x65xx"
        other = b"\0\0\0\1\x09\x30\0\0\0\1\x41yy"
        frames, left = split_frames(b"junk" + key + other + other)
        assert frames == [key, other] and left == other
        assert [is_key_frame(f) for f in frames] == [True, False]

    def test_browse(self):
        line = ('=;wlp3s0;IPv4;LG-1;_googlecast._tcp;local;x.local;198.51.100.9;8009;'
                '"ca=4101" "fn=Living\\032Room" "id=abc" "md=LG TV"')
        speaker = line.replace("ca=4101", "ca=4100").replace("id=abc", "id=def")
        out = "\n".join(["+;wlp3s0;IPv4;LG-1", line, line.replace("wlp3s0", "enp2s0"), speaker,
                         line.replace("IPv4", "IPv6"), "=;broken"])
        assert parse_browse(out) == [
            {"id": "abc", "address": "198.51.100.9", "port": 8009, "name": "Living Room"}]
        assert parse_browse(out, "eth9") == []


class TestConfig:
    def _config(self, tmp_path, text):
        path = tmp_path / "dashboard.conf"
        path.write_text(text)
        return ConfFileConfigProvider(str(path))

    @pytest.mark.parametrize("text", ["[dashboard]\nname = x\n", "[tv-cast]\nenabled = false\n"])
    def test_off(self, tmp_path, text):
        assert cast_mirror_from_config(self._config(tmp_path, text), print) is None

    def test_on(self, tmp_path):
        mirror = cast_mirror_from_config(self._config(
            tmp_path, f"[paths]\ncache_dir = {tmp_path}\n[tv-cast]\nenabled = true\n"
                      "tvs = Bedroom=203.0.113.1, Den=203.0.113.2:8010\n"), print)
        assert [t["name"] for t in mirror.look()["tvs"]] == ["Bedroom", "Den"]
        assert [(t["address"], t["port"]) for t in mirror._fixed] == [
            ("203.0.113.1", 8009), ("203.0.113.2", 8010)]


class TestEndpoint:
    @pytest.fixture
    def post(self, monkeypatch):
        import dashboard_server as ds
        self.mirror, self.store = MagicMock(), MagicMock()
        self.mirror.set.return_value = {"ok": True, "state": {"tvs": []}}
        monkeypatch.setattr(ds, "cast_mirror", self.mirror)
        monkeypatch.setattr(ds, "store", self.store)
        self.ds, self.monkeypatch = ds, monkeypatch
        server = ThreadingHTTPServer(("127.0.0.1", 0), ds.DashboardHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def _post(query="tv=a&on=1", method="POST", action="tv-cast"):
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}/api/tv-cast?{query}",
                method=method, headers={"X-Dashboard-Action": action})
            try:
                with urllib.request.urlopen(request, timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
        yield _post
        server.shutdown()
        server.server_close()

    def test_sets_and_spools(self, post):
        assert post() == 200 and post("tv=all&on=0") == 200
        assert [c.args for c in self.mirror.set.call_args_list] == [("a", True), ("all", False)]
        self.store.write.assert_called_with("tv-cast", {"tvs": []}, persist=False)

    @pytest.mark.parametrize("asked,code", [
        ({"action": "tv-input"}, 403), ({"method": "GET"}, 404), ({"query": "tv=a"}, 400)])
    def test_turned_away(self, post, asked, code):
        assert post(**asked) == code
        self.mirror.set.assert_not_called()

    def test_failures(self, post):
        self.mirror.set.return_value = {"ok": False, "error": "unknown TV", "state": {}}
        assert post() == 404
        self.mirror.set.return_value["error"] = "no more than 4"
        assert post() == 409
        self.monkeypatch.setattr(self.ds, "cast_mirror", None)
        assert post() == 404
