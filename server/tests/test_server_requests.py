"""What the server does with requests that arrive over the network, tried on a
real loopback port: forced refreshes, the Immich picture cache, addresses that
are not there; and the addresses the server itself may be led to open."""

import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

import dashboard_server as ds
from providers import public_web
from providers.llm import claude_cli, cursor_cli
from providers.poi.family_friendly import FamilyFriendlyPOIProvider
from providers.registry import ProviderRegistry
from spool import feeds as feeds_mod
from spool.store import SpoolStore


def _serve(handler, address="127.0.0.1"):
    server = ThreadingHTTPServer((address, 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def ask(monkeypatch, tmp_path):
    monkeypatch.setattr(ds, "SPOOL_DIR", str(tmp_path))
    monkeypatch.setattr(ds, "store", SimpleNamespace(read=lambda name: None, data=lambda name, default=None: default))
    server = _serve(ds.DashboardHandler)

    def request(path, method="GET", **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}", method=method,
                                     headers={k.replace("_", "-"): v for k, v in headers.items()})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers
    yield request
    server.shutdown()
    server.server_close()


def _until(condition, seconds=5):
    end = time.time() + seconds
    while not condition() and time.time() < end:
        time.sleep(0.01)
    return condition()


# ---------------------------------------------------------------- refreshes

@pytest.fixture
def respools(monkeypatch):
    """Stands in for making a layout: each run waits for `go`, one release each."""
    seen = SimpleNamespace(done=[], running=0, most=0, go=threading.Semaphore(0))

    def respool(ctx, form_factor=None, source=None):
        seen.running += 1
        seen.most = max(seen.most, seen.running)
        assert seen.go.acquire(timeout=5)
        seen.running -= 1
        seen.done.append((form_factor, source))
    monkeypatch.setattr(ds, "respool_layout", respool)
    monkeypatch.setattr(ds, "layout_respools", ds.LayoutRespools())
    return seen


@pytest.mark.parametrize("feed", ["layout.zz1", "layout.landscape/../../x", "layout."])
def test_a_layout_for_a_screen_nobody_has_is_refused(ask, respools, feed):
    assert ask(f"/api/refresh?feed={feed}&source=static")[0] == 404
    assert ask(f"/api/refresh?feed={feed}&source=llm", "POST")[0] == 404
    assert not respools.running and not respools.done


def test_forced_layouts_run_one_after_another_and_a_waiting_one_is_asked_for_once(ask, respools):
    assert ask("/api/refresh?feed=layout.landscape&source=llm")[0] == 200
    assert _until(lambda: respools.running == 1)
    for _ in range(20):
        assert ask("/api/refresh?feed=layout.landscape&source=llm")[0] == 200
    assert ask("/api/refresh?feed=layout&source=static")[0] == 200
    for _ in range(3):
        respools.go.release()
    assert _until(lambda: len(respools.done) == 3)
    # One was running, so the same one is made again after it: its file may be newer
    assert sorted(respools.done, key=str) == [("landscape", "llm"), ("landscape", "llm"), (None, "static")]
    assert respools.most == 1


def test_only_the_box_or_the_dashboards_own_page_makes_it_act(ask, monkeypatch):
    """Any page open in a browser at home could make it: a picture's address is enough for a GET,
    and a form for a POST. Neither can add the header without asking first, and nothing answers."""
    done = []
    monkeypatch.setattr(ds, "scheduler", SimpleNamespace(trigger=lambda feed, force=False: done.append(feed) or True,
                                                         feed_names=lambda: ["weather"]))
    monkeypatch.setattr(ds, "providers", SimpleNamespace(clear_cache=lambda name: done.append("cache") or {}))
    paths = ("/api/refresh?feed=weather", "/api/cache/clear", "/api/refresh-photos")
    elsewhere = {"X-Real-IP": "192.0.2.7"}   # as nginx on the box names the caller
    for path in paths:
        for method, headers in (("GET", {}), ("POST", {}), ("GET", {"X-Dashboard-Action": "refresh"})):
            assert ask(path, method, **elsewhere, **headers)[0] == 403, (method, path)
    assert done == []
    for path in paths:
        assert ask(path, "POST", **elsewhere, **{"X-Dashboard-Action": "refresh"})[0] == 200
        assert ask(path)[0] == 200                               # a script on the box itself
        assert ask(path, **{"X-Real-IP": "127.0.0.1"})[0] == 200   # and one that goes through nginx
    assert done == ["weather"] * 3 + ["cache"] * 3


def test_no_page_from_elsewhere_can_read_an_answer(ask):
    for path in ("/api/health", "/api/dashboard", "/api/feeds/weather"):
        assert "Access-Control-Allow-Origin" not in ask(path)[2]


def test_the_server_answers_on_its_own_box_only_unless_told(monkeypatch):
    """Whatever the network can reach goes through nginx, which says who asks."""
    monkeypatch.setattr(ds, "PORT", 0)
    for setting, address in (({}, "127.0.0.1"), ({"server.bind": "0.0.0.0"}, "0.0.0.0")):
        monkeypatch.setattr(ds, "config", setting)
        with ds.listen() as server:
            assert server.server_address[0] == address


def test_new_pictures_never_leave_a_place_without_one(ask, monkeypatch):
    """Offline it took every picture off the list, the family's own among them."""
    places = [{"name": "Mill", "photo_url": "https://old.example/mill.jpg", "photo_source": "flickr"},
              {"name": "Barn", "photo_url": "https://old.example/barn.jpg", "photo_source": "wikimedia"},
              {"name": "Us", "photo_url": "/api/immich-photo?id=1", "photo_source": "Robin"}]
    envelope = {"version": "1", "data": {"location_name": "Here", "activities": places}, "source": {"provider": "poi"}}
    written, looked_up = [], []

    def find(ctx, activities):
        for a in activities:
            if not a.get("photo_url"):
                looked_up.append(a["name"])
                if a["name"] == "Mill":
                    a.update(photo_url="https://new.example/mill.jpg", photo_source="osm")
    monkeypatch.setattr(ds, "store", SimpleNamespace(
        read=lambda name: envelope, write=lambda name, data, source=None: written.append((name, data, source))))
    monkeypatch.setattr(ds, "fetch_photos_for_activities", find)
    assert ask("/api/refresh-photos", "POST")[0] == 200
    assert _until(lambda: written)
    assert looked_up == ["Mill", "Barn"]
    name, data, source = written[0]
    assert (name, source, data["location_name"]) == ("activities", {"provider": "poi"}, "Here")
    assert [(a["photo_url"], a["photo_source"]) for a in data["activities"]] == [
        ("https://new.example/mill.jpg", "osm"), ("https://old.example/barn.jpg", "wikimedia"),
        ("/api/immich-photo?id=1", "Robin")]
    assert places[0]["photo_url"] == "https://old.example/mill.jpg"   # what is on the screen is not touched


def test_new_pictures_do_not_bring_the_last_town_back(ask, monkeypatch, tmp_path):
    """Looking for them takes minutes, and the list of the next town may come meanwhile."""
    store = SpoolStore(str(tmp_path))
    store.write("activities", {"location_name": "The last town", "activities": [{"name": "Mill"}]})
    done = threading.Event()

    def find(ctx, activities):
        activities[0]["photo_url"] = "https://new.example/mill.jpg"
        store.write("activities", {"location_name": "The next town", "activities": [{"name": "Pier"}]})
    monkeypatch.setattr(ds, "store", store)
    monkeypatch.setattr(ds, "fetch_photos_for_activities", find)
    monkeypatch.setattr(ds, "log", lambda said: done.set() if "stays as it is" in said else None)
    assert ask("/api/refresh-photos", "POST")[0] == 200
    assert done.wait(5) and store.data("activities")["location_name"] == "The next town"


def test_a_picture_somebody_wrote_on_the_map_is_looked_at_first(monkeypatch):
    """Anybody can put an address into a map entry, and the display's browser would open it."""
    seen = []
    monkeypatch.setattr(feeds_mod, "_validate_image_url", lambda url: seen.append(url) or url.endswith(".jpg"))
    nothing = SimpleNamespace(search_with_source=lambda *a, **k: None)
    ctx = SimpleNamespace(providers=SimpleNamespace(photo=lambda which: nothing))
    good, page = "https://pictures.example/a.jpg", "https://tracker.example/page"
    assert feeds_mod.fetch_photo_for_activity(ctx, {
        "name": "Mill", "reference_photo_url": good, "reference_photo_source": "osm"}) == (good, "osm")
    assert feeds_mod.fetch_photo_for_activity(ctx, {
        "name": "Mill", "reference_photo_url": page, "reference_photo_source": "osm"}) == (None, None)
    assert seen == [good, page]


def test_nobody_can_read_the_familys_internet_use_here(ask):
    for path in ("/api/circle/profiles", "/api/circle/usage-categories?pid=1"):
        assert ask(path)[0] == 404


# ---------------------------------------------------------- pictures on disk

@pytest.fixture
def immich(monkeypatch):
    """An Immich with one video. `held` says where each request in turn stops
    sending, and until when; one that waits for nothing breaks off there. The
    server reads a megabyte at a time."""
    video, asked, held = os.urandom(1_500_000), [], []

    class Immich(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", str(len(video)))
            self.end_headers()
            if not held:
                self.wfile.write(video)
                return
            at, until = held.pop(0)
            self.wfile.write(video[:at])
            if until:
                assert until.wait(10)
                self.wfile.write(video[at:])
    server = _serve(Immich)
    keys = {"immich.endpoint": f"http://127.0.0.1:{server.server_port}", "immich.token": "test"}
    monkeypatch.setattr(ds, "secrets", SimpleNamespace(get=lambda key, default=None: keys.get(key, default)))
    yield SimpleNamespace(video=video, asked=asked, held=held)
    server.shutdown()
    server.server_close()


def test_a_second_display_does_not_break_the_file_the_first_is_waiting_for(ask, immich, tmp_path):
    first_may_end, second_may_begin, answers = threading.Event(), threading.Event(), {}
    immich.held += [(1024 * 1024, first_may_end), (0, second_may_begin)]
    kept = tmp_path / "immich-cache"

    def display(name):
        thread = threading.Thread(target=lambda: answers.update({name: ask("/api/immich-video?id=abc")[1]}))
        thread.start()
        return thread

    def sizes():
        return [f.stat().st_size for f in kept.iterdir()] if kept.exists() else []
    kiosk = display("kiosk")
    assert _until(lambda: sizes() == [1024 * 1024])
    television = display("television")
    assert _until(lambda: 0 in sizes())     # it has begun its own file, with nothing in it yet
    first_may_end.set()
    kiosk.join(10)
    assert answers["kiosk"] == immich.video
    second_may_begin.set()
    television.join(10)
    assert answers["television"] == immich.video
    # One whole file stays, and the next display gets it from there
    assert [f.read_bytes() for f in kept.iterdir()] == [immich.video]
    assert ask("/api/immich-video?id=abc")[1] == immich.video and len(immich.asked) == 2


def test_a_video_that_breaks_off_is_not_kept(ask, immich, tmp_path):
    immich.held.append((1_200_000, None))
    assert ask("/api/immich-video?id=abc")[0] == 404
    assert list((tmp_path / "immich-cache").iterdir()) == []
    assert ask("/api/immich-video?id=abc")[1] == immich.video


def test_a_video_larger_than_the_whole_cache_is_shown_all_the_same(ask, immich, monkeypatch):
    monkeypatch.setattr(ds, "IMMICH_CACHE_MAX_BYTES", 1_000_000)
    assert ask("/api/immich-video?id=abc")[1] == immich.video


def test_a_photo_is_kept_and_not_asked_for_again(ask, immich, tmp_path):
    for _ in range(2):
        assert ask("/api/immich-photo?id=abc")[1] == immich.video
    assert len(immich.asked) == 1


@pytest.mark.parametrize("asked_for,first,last", [
    ("bytes=0-99", 0, 99), ("bytes=1499000-", 1_499_000, 1_499_999), ("bytes=-10", 1_499_990, 1_499_999)])
def test_a_part_of_a_video(ask, immich, asked_for, first, last):
    status, body, headers = ask("/api/immich-video?id=abc", Range=asked_for)
    assert status == 206 and body == immich.video[first:last + 1]
    assert headers["Content-Range"] == f"bytes {first}-{last}/1500000"
    assert ask("/api/immich-video?id=abc", Range="bytes=1500000-")[0] == 416


def test_over_its_limit_the_cache_loses_what_was_shown_longest_ago(tmp_path):
    for age, name in enumerate(["new", "shown today", "old", "oldest"]):
        (tmp_path / name).write_bytes(b"x" * 100)
        os.utime(tmp_path / name, (1000 - age, 1000 - age))
    ds.trim_cache(str(tmp_path), 400)
    assert len(list(tmp_path.iterdir())) == 4
    ds.open_cached(str(tmp_path / "oldest")).close()
    ds.trim_cache(str(tmp_path), 300)
    assert {f.name for f in tmp_path.iterdir()} == {"new", "oldest"}


def test_a_new_page_changes_the_version_the_screens_reload_on(monkeypatch, tmp_path):
    monkeypatch.setattr(ds, "FRONTEND_DIR", str(tmp_path / "app"))
    without = ds.compute_deploy_version()
    (tmp_path / "app" / "assets").mkdir(parents=True)
    (tmp_path / "app" / "assets" / "index.js").write_text("one")
    assert ds.compute_deploy_version() != without


# ------------------------------------- addresses that came from somebody else

@pytest.fixture
def router():
    """A machine on the home network, and what reached it."""
    reached = []

    class Router(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            reached.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", "0")
            self.end_headers()
        do_HEAD = do_GET
    server = _serve(Router)
    yield SimpleNamespace(url=f"http://localhost:{server.server_port}/reboot", reached=reached)
    server.shutdown()
    server.server_close()


def test_a_place_cannot_make_the_server_ask_a_machine_at_home(router):
    assert feeds_mod._validate_image_url(router.url) is False
    assert feeds_mod._fetch_og_image(router.url) is None
    assert router.reached == []


@pytest.mark.parametrize("to", ["the router", "ftp://192.0.2.1/x"])
def test_nor_through_a_redirect(router, monkeypatch, to):
    class Redirect(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", router.url if to == "the router" else to)
            self.send_header("Content-Length", "0")
            self.end_headers()
    outside = _serve(Redirect)
    # The first machine passes for one on the internet, the next one does not
    answers = iter([True, False])
    monkeypatch.setattr(public_web, "_is_public", lambda ip: next(answers))
    try:
        with pytest.raises((OSError, urllib.error.URLError)):
            public_web.open_public(f"http://localhost:{outside.server_port}/", timeout=5)
    finally:
        outside.shutdown()
        outside.server_close()
    assert router.reached == []


@pytest.mark.parametrize("ip,public", [
    ("127.0.0.1", False), ("10.1.2.3", False), ("192.168.1.1", False), ("172.16.0.1", False),
    ("169.254.1.1", False), ("100.64.0.1", False), ("0.0.0.0", False), ("224.0.0.1", False),
    ("::1", False), ("fe80::1%en0", False), ("fd00::1", False), ("::ffff:10.1.2.3", False),
    ("8.8.8.8", True), ("2606:4700::1111", True)])
def test_what_counts_as_public(ip, public):
    assert public_web._is_public(ip) is public


@pytest.mark.parametrize("provider,own", [
    (claude_cli.ClaudeCliProvider(oauth_token="mine"), {"CLAUDE_CODE_OAUTH_TOKEN": "mine"}),
    (cursor_cli.CursorCliProvider(api_key="mine"), {"CURSOR_API_KEY": "mine"})])
def test_a_models_command_line_is_not_told_the_servers_secrets(monkeypatch, provider, own):
    monkeypatch.setenv("DASHBOARD_CANVAS_TOKEN", "a secret of the server's")
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setattr(provider, "binary", "/bin/echo")
    ran = {}
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kwargs: ran.update(kwargs)
                        or SimpleNamespace(returncode=0, stdout="fine", stderr=""))
    assert provider.complete("a question") == "fine"
    env = ran["env"]
    assert not [name for name in env if name.startswith("DASHBOARD_")]
    assert {**env, **own} == env and env["PATH"] == os.environ["PATH"] and env["LC_ALL"] == "C"
    assert env["HOME"] == ran["cwd"]


# ------------------------------------------------------------------ settings

def test_the_flickr_radii_reach_the_provider():
    settings = {"flickr.radius_tight": "2.0", "flickr.radius_wide": "6.0"}
    flickr = ProviderRegistry()
    flickr.load_defaults()
    built = flickr.instantiate("photo", "flickr", SimpleNamespace(get=lambda key, default=None: "a key"),
                               SimpleNamespace(get=lambda key, default=None: settings.get(key, default)))
    asked = []
    built._fetch_json = lambda url, timeout: asked.append(url)
    built.search("A cafe", lat=40.0, lon=-105.0, category="restaurant")
    built.search("A canyon", lat=40.0, lon=-105.0, category="outdoor")
    assert "&radius=2.0&" in asked[0] and "&radius=6.0&" in asked[1]


@pytest.mark.parametrize("ages,said", [("5-15", "a family with children ages 5-15."), ("", "a family with children.")])
def test_the_family_filter_knows_only_the_ages_it_is_told(ages, said):
    asked = []
    llm = SimpleNamespace(complete_json=lambda prompt, **kwargs: asked.append(prompt) or {"0": "approve"})
    FamilyFriendlyPOIProvider(SimpleNamespace(name="inner"), llm, children_ages=ages)._filter_with_llm([{"name": "A zoo"}])
    assert f"for {said}" in asked[0]


def test_two_layouts_never_hold_two_workers(tmp_path):
    from spool.store import SpoolStore
    settings = {"dashboard.name": "example", "layout.sources": "llm, static"}
    config = SimpleNamespace(get=lambda key, default=None: settings.get(key, default),
                             get_bool=lambda key, default=False: default, get_int=lambda key, default=0: default,
                             get_float=lambda key, default=0.0: default)
    nothing = SimpleNamespace(**{name: lambda *args, **kwargs: None for name in
                                 ("location", "weather", "poi", "photo", "geocoding", "layout", "hardware", "education", "llm", "routing")})
    ctx = feeds_mod.FeedContext(providers=nothing, config=config, secrets=SimpleNamespace(get=lambda key, default=None: default),
                                store=SpoolStore(str(tmp_path)), log=lambda text: None,
                                get_gps=dict, get_motion=dict, get_anchor=dict)
    groups = {spec.name: spec.serialize_group for spec in feeds_mod.build_feeds(ctx) if spec.name.startswith("layout.")}
    assert groups == {"layout.landscape": "layout", "layout.portrait": "layout"}
