#!/usr/bin/env python3
"""
Dashboard Server

Thin HTTP layer over the spool: providers fetch data on their own triggers
(motion events, intervals) via the SpoolScheduler and write per-feed JSON
envelopes; this server just serves them.

    /api/manifest         {deploy_version, server_start, feeds: {name: {version, updated, ...}}}
    /api/feed/<name>      spool envelope verbatim (ETag = version, 304 support)
    /api/refresh?feed=X   force a feed fetch (no feed param: the location sweep)
    /api/tv-input?to=X    POST: switch the TV's input (dashboard | previous)
    /api/tv-cast?tv=X&on=0|1  POST: mirror the second display on a Cast TV
    /api/message          POST {"text", "seconds", "sender", "person"}: a message over every display; no text: take it away
    /api/message/stream   POST {"seconds"} -> {"id"}: a message still being written; then
                          {"id", "more": text} for each piece, {"id", "end": true} after the last
    /api/message/write    POST {"about", "facts", "seconds", "sender"}: the dashboard's own model
                          writes one; the answer comes when it is over
    /api/message/events   the message feed as it changes, one server-sent event each

Legacy endpoints (/api/weather, /api/activities, ...) are kept during the
transition as ~5-line reshapes of spool envelopes so the existing HTML
dashboards run unmodified.
"""

import copy
import json
import os
import tempfile
import threading
import time
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import urllib.error
import urllib.parse
import urllib.request

# =============================================================================
# Configuration & Providers
# =============================================================================

CONFIG_FILE = os.environ.get("DASHBOARD_CONFIG_FILE", "/etc/dashboard/dashboard.conf")
SECRETS_FILE = os.environ.get("DASHBOARD_SECRETS_FILE", "/etc/dashboard/secrets.conf")

from providers import ProviderFactory, load_config, overpass
from providers.asked_route import saved_screens
from providers.asked_screen import DEFAULT_MINUTES, AskedScreens, AskGone, AskUnavailable
from providers.cards import Cards
from providers.secrets import ChainedSecretsProvider, ConfFileSecretsProvider, EnvSecretsProvider
from providers.motion import MotionManager
from providers.registry import init_registry
from providers.hardware.cast import cast_mirror_from_config
from providers.hardware.cec import tv_input_from_config
from providers.llm.base import LLMProviderChain
from providers.layout.catalog import load as load_catalog
from providers.layout.static import layouts_dir_of
from providers.location.manual import manual_location_expired, parse_until
from providers.message_writer import MessageWriter, WriterUnavailable
from providers.screen_message import DEFAULT_SECONDS, FEED as MESSAGE_FEED, MessageBoard, MessageGone
from spool import SpoolStore, SpoolScheduler, FeedContext, build_feeds
from spool.feeds import DEPLOYMENT_FEEDS, fetch_photos_for_activities, layout_form_factors, respool_layout

SERVER_START_TIME = datetime.now().isoformat()

config = load_config(CONFIG_FILE)
secrets = ChainedSecretsProvider([
    EnvSecretsProvider(),
    ConfFileSecretsProvider(SECRETS_FILE),
])

init_registry([CONFIG_FILE])  # a deployment's own providers
providers = ProviderFactory(config, secrets)
overpass.use_servers(config.get("overpass.servers", ""))

try:
    PORT = int(os.environ.get("DASHBOARD_PORT") or config.get_int("server.port", 5000))
except Exception:
    PORT = config.get_int("server.port", 5000)

GPS_POLL_INTERVAL = config.get_int("intervals.gps_poll", 5)
PEPLINK_POLL_INTERVAL = config.get_int("intervals.peplink_poll", 30)
SIGNIFICANT_MOVE_MILES = config.get_float("thresholds.significant_move_miles", 1.0)
MOTION_CHECK_INTERVAL = config.get_int("intervals.motion_check", 15)
MOTION_THRESHOLD_MPH = config.get_float("thresholds.motion_threshold_mph", 20)
STOPPED_DELAY_SECONDS = config.get_int("thresholds.stopped_delay_seconds", 60)
GPS_HOLD_SECONDS = config.get_int("thresholds.gps_hold_seconds", 300)

# Manual location fallback
_manual_lat_str = secrets.get("location.latitude")
_manual_lon_str = secrets.get("location.longitude")
MANUAL_LATITUDE = float(_manual_lat_str) if _manual_lat_str else None
MANUAL_LONGITUDE = float(_manual_lon_str) if _manual_lon_str else None
MANUAL_LOCATION_NAME = secrets.get("location.name") or config.get("location.name", "")
MANUAL_LOCATION_SUB = secrets.get("location.sub") or config.get("location.sub", "")
# Last day (YYYY-MM-DD) the manual location holds; empty = until it is removed
MANUAL_LOCATION_UNTIL = secrets.get("location.until") or config.get("location.until", "")

# Paths
STATE_FILE = config.get("paths.state_file", "/var/cache/dashboard/state.json")
SPOOL_DIR = config.get("paths.spool_dir", os.path.join(
    config.get("paths.cache_dir", "/var/cache/dashboard"), "spool"))
FRONTEND_DIR = config.get("paths.frontend_dir", "/var/www/dashboards/app")

# The location sweep — feeds refreshed together on motion triggers
LOCATION_SWEEP_FEEDS = ("activities", "photos", "nearby-place")

# =============================================================================
# Utilities
# =============================================================================

def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)

# =============================================================================
# Globals (initialized in main)
# =============================================================================

motion_manager: MotionManager = None
peplink_provider = None
tv_input = None
message_board = None
message_writer = None
asked_screens = None  # only where [asked-screen] enabled is set
MESSAGE_EVENTS_IDLE_SECONDS = 15  # nginx gives a silent connection up after 30
ASKED_SCREEN_PATHS = ("/api/screen", "/api/screen/job", "/api/screen/model")
ASKED_SCREEN_WAIT_SECONDS = 20    # the same
ASKED_SCREEN_MOST = 900 * 1024    # bytes: a page's request to the model has its rules, the data and a schema
cast_mirror = None
store: SpoolStore = None
scheduler: SpoolScheduler = None
feed_ctx: FeedContext = None
DEPLOY_VERSION = None


def get_anchor():
    return motion_manager.get_anchor_dict() if motion_manager else {}

def get_gps():
    return motion_manager.get_gps_dict() if motion_manager else {}

def get_motion():
    return motion_manager.get_motion_dict() if motion_manager else {}

# =============================================================================
# Motion callbacks -> scheduler triggers
# =============================================================================

def _trigger_location_sweep(force=False):
    if not scheduler:
        return
    for feed in LOCATION_SWEEP_FEEDS:
        scheduler.trigger(feed, force=force)

def _on_motion_stopped():
    """Motion stopped: sweep the location feeds (policies still rate-limit)."""
    _trigger_location_sweep(force=False)

def _on_significant_move(lat, lon):
    """Moved >1mi: regenerate regardless of rate limits."""
    _trigger_location_sweep(force=True)

def _on_initial_position(lat, lon):
    """First GPS fix: sweep — a same-day envelope within the distance
    threshold satisfies the policies and is served as-is (this is the old
    load-from-disk-cache-on-startup path)."""
    _trigger_location_sweep(force=False)

def init_motion_manager():
    global motion_manager
    motion_manager = MotionManager(
        location_provider=providers.location(),
        gps_poll_interval=GPS_POLL_INTERVAL,
        motion_check_interval=MOTION_CHECK_INTERVAL,
        motion_threshold_mph=MOTION_THRESHOLD_MPH,
        significant_move_miles=SIGNIFICANT_MOVE_MILES,
        stopped_delay_seconds=STOPPED_DELAY_SECONDS,
        gps_hold_seconds=GPS_HOLD_SECONDS,
        on_motion_stopped=_on_motion_stopped,
        on_significant_move=_on_significant_move,
        on_initial_position=_on_initial_position,
        log_func=log,
    )
    return motion_manager

# =============================================================================
# Anchor persistence (state.json survives; feed data lives in the spool)
# =============================================================================

def save_anchor_state():
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        anchor = get_anchor()
        data = {
            "anchor": anchor,
            "saved_at": datetime.now().isoformat(),
            "date": datetime.now().strftime("%Y-%m-%d"),
        }
        tmp = f"{STATE_FILE}.tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        log(f"Failed to save state: {e}")

def load_anchor_state():
    try:
        if not os.path.exists(STATE_FILE):
            return False
        with open(STATE_FILE) as f:
            data = json.load(f)
        if data.get("date") != datetime.now().strftime("%Y-%m-%d"):
            log("Persisted state is from a different day, ignoring")
            return False
        anchor = data.get("anchor") or {}
        if anchor.get("latitude") and anchor.get("longitude") and motion_manager:
            motion_manager.set_anchor(anchor["latitude"], anchor["longitude"])
            log(f"Restored anchor: {anchor['latitude']}, {anchor['longitude']}")
        return True
    except Exception as e:
        log(f"Failed to load state: {e}")
        return False

def start_at_itinerary_hotel():
    """Start from tonight's hotel when a trip itinerary is configured.

    The anchor saved in state.json can be the last stop of an earlier run, and
    a new position only replaces it after several polls. Without this the first
    search after an update ran for the old place. Returns True when the
    itinerary placed us."""
    if not config.get("itinerary.file", "") or not motion_manager:
        return False
    try:
        fix = motion_manager.poll_location()
    except Exception as e:
        log(f"Itinerary location not read at start: {e}")
        return False
    if not fix or fix.get("source") != "itinerary":
        return False
    motion_manager.set_anchor(fix["lat"], fix["lon"])
    return True


def expire_manual_location():
    """Drop the manual location once its end date has passed.

    A manual name beats reverse geocoding and a manual fix beats every coarse
    one, so left in place after a trip they pin the display to the old
    location. Clearing the anchor lets the rest of the location chain set a
    new one. Returns True when it dropped something."""
    global MANUAL_LATITUDE, MANUAL_LONGITUDE, MANUAL_LOCATION_NAME, MANUAL_LOCATION_SUB
    if MANUAL_LATITUDE is None and MANUAL_LONGITUDE is None and not MANUAL_LOCATION_NAME:
        return False
    if not manual_location_expired(MANUAL_LOCATION_UNTIL):
        return False
    log(f"Manual location ended {MANUAL_LOCATION_UNTIL}: no longer used")
    MANUAL_LATITUDE = MANUAL_LONGITUDE = None
    MANUAL_LOCATION_NAME = MANUAL_LOCATION_SUB = ""
    if feed_ctx:
        feed_ctx.manual_location_name = feed_ctx.manual_location_sub = ""
        feed_ctx._last_known_location_name = ""
    if motion_manager:
        motion_manager.clear_anchor()
    return True


def follow_location_source(previous, current):
    """Let go of the last hotel once the itinerary stops placing us.

    The hotel counts as a precise fix, which a coarse source may never move, so
    after a trip the anchor would stay there. Returns the source to compare
    with next time."""
    if previous == "itinerary" and current and current != previous and motion_manager:
        log(f"Itinerary has no hotel for today: location now from {current}")
        motion_manager.clear_anchor()
    return current or previous


def _anchor_saver_loop():
    """Persist the anchor periodically so restarts don't lose it, and drop it
    when the manual location or the itinerary's hotel ends."""
    last_saved = None
    source = None
    while True:
        time.sleep(60)
        try:
            expire_manual_location()
            source = follow_location_source(source, get_gps().get("source"))
            anchor = get_anchor()
            key = (anchor.get("latitude"), anchor.get("longitude"))
            if key != last_saved and key[0] is not None:
                save_anchor_state()
                last_saved = key
        except Exception as e:
            log(f"Anchor saver error: {e}")

# =============================================================================
# Deploy version (replaces the old hardcoded HTML file list)
# =============================================================================

def compute_deploy_version():
    """Hash of the deployed frontend + this server file. Changing it tells
    the UI to hard-reload (actual deployment, never data)."""
    import hashlib
    h = hashlib.md5()
    candidates = [os.path.abspath(__file__)]
    for root, _dirs, files in os.walk(FRONTEND_DIR):
        for name in sorted(files):
            candidates.append(os.path.join(root, name))
    for path in candidates:
        try:
            h.update(f"{path}:{os.path.getmtime(path)}".encode())
        except OSError:
            pass
    return h.hexdigest()[:12]

# =============================================================================
# Layouts asked for by hand
# =============================================================================

class LayoutRespools:
    """Forced layout respools, one after another.

    Each may be a model call of minutes, and anybody on the network can ask.
    One that is still waiting is not queued a second time; one asked for while
    the same one runs is, because the layout file may have changed since."""

    def __init__(self):
        self._waiting = set()
        self._guard = threading.Lock()
        self._turn = threading.Lock()

    def ask(self, form_factor, source):
        with self._guard:
            if (form_factor, source) in self._waiting:
                return
            self._waiting.add((form_factor, source))
        threading.Thread(target=self._run, args=(form_factor, source), daemon=True).start()

    def _run(self, form_factor, source):
        with self._turn:
            with self._guard:
                self._waiting.discard((form_factor, source))
            respool_layout(feed_ctx, form_factor=form_factor, source=source)

layout_respools = LayoutRespools()

# =============================================================================
# Immich pictures and videos kept on disk
# =============================================================================

IMMICH_CACHE_MAX_BYTES = config.get_int("immich.cache_max_mb", 4096) * 1024 * 1024

def in_parts(answer):
    """An answer, a megabyte at a time. One that breaks off before the length it
    gave is an error: read() with a size says nothing of it."""
    missing = int(answer.headers.get("Content-Length") or 0)
    while part := answer.read(1024 * 1024):
        missing -= len(part)
        yield part
    if missing > 0:
        raise OSError(f"broke off {missing} bytes before its end")

def keep_cached(path, chunks):
    """Write a file of the cache whole or not at all. Each writer has a name of
    its own: the kiosk and the television often ask for one video at once."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    handle, unfinished = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as f:
            for chunk in chunks:
                f.write(chunk)
        os.replace(unfinished, path)
    except BaseException:
        os.remove(unfinished)
        raise
    trim_cache(folder, IMMICH_CACHE_MAX_BYTES, keep=path)

def trim_cache(folder, limit, keep=None):
    """Over the limit, the files shown longest ago go, down to nine tenths of it.
    The one to `keep` is about to be shown, however large it is."""
    files = []
    for entry in os.scandir(folder):
        try:
            if entry.is_file() and entry.path != keep:
                info = entry.stat()
                files.append((info.st_mtime, info.st_size, entry.path))
        except OSError:
            pass  # gone in the meantime
    total = sum(size for _, size, _ in files)
    if total <= limit:
        return
    for _, size, path in sorted(files):
        try:
            os.remove(path)
        except OSError:
            continue
        total -= size
        if total <= limit * 0.9:
            break

def open_cached(path):
    """The cached file, opened and marked as just shown, or None."""
    try:
        f = open(path, "rb")
    except OSError:
        return None
    try:
        os.utime(path)
    except OSError:
        pass
    return f

# =============================================================================
# HTTP Server
# =============================================================================

class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    # ------------------------------------------------------------- responses

    def send_json(self, data, status=200, etag=None):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if etag:
            self.send_header("ETag", f'"{etag}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_not_modified(self, etag):
        self.send_response(304)
        self.send_header("ETag", f'"{etag}"')
        self.end_headers()

    def _etag_matches(self, etag):
        client = self.headers.get("If-None-Match", "")
        return etag and f'"{etag}"' in client

    def _refused(self):
        """True, and answered 403, for a request that would act and comes from
        neither this box nor the dashboard's own page. A page from elsewhere
        cannot send the header without a preflight, and this server answers
        none. nginx, on this box, names the caller in X-Real-IP."""
        caller = self.client_address[0]
        if caller in ("127.0.0.1", "::1"):
            caller = self.headers.get("X-Real-IP") or caller
        if caller in ("127.0.0.1", "::1") or (
                self.command == "POST" and self.headers.get("X-Dashboard-Action")):
            return False
        self.send_json({"error": "forbidden"}, 403)
        return True

    def _query(self):
        parsed = urllib.parse.urlparse(self.path)
        return {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query or "").items()}

    # ------------------------------------------------------------------ GET

    def do_GET(self):
        path = self.path.split("?")[0]

        handler = _ROUTES.get(path)
        if handler:
            handler(self)
            return

        if path.startswith("/api/feed/"):
            self._handle_feed(path[len("/api/feed/"):])
            return

        # A feed a deployment brought ([feeds] modules): its bare data
        if path.startswith("/api/") and path[len("/api/"):] in DEPLOYMENT_FEEDS:
            name = path[len("/api/"):]
            self._handle_simple_feed(name, f"{name} not available")
            return

        self.send_json({"error": "Not found"}, 404)

    def do_POST(self):
        path = self.path.split("?")[0]
        if path in ("/api/refresh", "/api/refresh-photos", "/api/cache/clear"):
            _ROUTES[path](self)
        elif path == "/api/tv-input":
            self._handle_tv_input()
        elif path == "/api/tv-cast":
            self._handle_tv_cast()
        elif path == "/api/message":
            self._handle_message()
        elif path == "/api/message/stream":
            self._handle_message_stream()
        elif path == "/api/message/write":
            self._handle_message_write()
        elif path in ASKED_SCREEN_PATHS and asked_screens:
            self._handle_asked_screen(path)
        else:
            self.send_json({"error": "Not found"}, 404)

    # ------------------------------------------------------------ new surface

    def _handle_manifest(self):
        """Manifest of all feeds. The ETag covers feed *versions* only — an
        identical refetch bumps `updated` but must not invalidate client
        ETags or polling would never 304."""
        etag = store.manifest_etag()
        if self._etag_matches(etag):
            self.send_not_modified(etag)
            return
        self.send_json({
            "deploy_version": DEPLOY_VERSION,
            "server_start": SERVER_START_TIME,
            "feeds": store.manifest(),
        }, etag=etag)

    def _handle_feed(self, name):
        if scheduler and name not in scheduler.feed_names() and store.read(name) is None:
            self.send_json({"error": f"Unknown feed: {name}"}, 404)
            return
        envelope = store.read(name)
        if envelope is None:
            self.send_json({"error": "Not yet spooled", "feed": name}, 503)
            return
        etag = envelope["version"]
        if self._etag_matches(etag):
            self.send_not_modified(etag)
            return
        self.send_json(envelope, etag=etag)

    def _handle_refresh(self):
        if self._refused():
            return
        params = self._query()
        feed = params.get("feed")
        source = params.get("source")

        # Layout respool with a forced backend:
        #   /api/refresh?feed=layout&source=static          (all form factors)
        #   /api/refresh?feed=layout.landscape&source=llm   (one form factor)
        # source=static pins the layout so the LLM-retry policy leaves it.
        if feed and source and (feed == "layout" or feed.startswith("layout.")):
            if source not in ("static", "llm"):
                self.send_json({"error": f"unknown layout source: {source}"}, 400)
                return
            form_factor = feed.partition(".")[2] or None
            if feed != "layout" and form_factor not in layout_form_factors(config):
                self.send_json({"error": f"unknown feed: {feed}"}, 404)
                return
            layout_respools.ask(form_factor, source)
            self.send_json({"status": "layout respool triggered",
                            "source": source,
                            "form_factor": form_factor or "all"})
            return

        if feed == "layout":
            # No source: force-regenerate every layout feed through the chain
            triggered = [name for name in scheduler.feed_names()
                         if name.startswith("layout.")
                         and scheduler.trigger(name, force=True)] if scheduler else []
            self.send_json({"status": "refresh triggered", "feeds": triggered})
            return

        if feed:
            ok = scheduler.trigger(feed, force=True) if scheduler else False
            status = "refresh triggered" if ok else "unknown feed"
            self.send_json({"status": status, "feed": feed}, 200 if ok else 404)
            return
        log("Manual refresh triggered")
        _trigger_location_sweep(force=True)
        anchor = get_anchor()
        self.send_json({
            "status": "refresh triggered",
            "anchor": {"lat": anchor.get("latitude"), "lon": anchor.get("longitude")},
        })

    def _handle_tv_input(self):
        """Switch the input of the TV on the second display (POST only).

        It acts on a device in the room, so it takes only requests from the
        dashboard's own page: a page from elsewhere cannot send the header
        without a preflight, and this server answers none."""
        if not tv_input:
            self.send_json({"error": "Not found"}, 404)
            return
        if self.headers.get("X-Dashboard-Action") != "tv-input":
            self.send_json({"error": "forbidden"}, 403)
            return
        result = tv_input.switch(self._query().get("to", ""))
        if "state" in result:
            store.write("tv-input", result["state"], persist=False)
        status = (200 if result["ok"]
                  else {"unknown action": 400, "busy": 409, "no TV connected": 409}
                  .get(result.get("error"), 502))
        self.send_json(result, status)

    def _handle_tv_cast(self):
        """Start or stop the mirror on one Cast TV, or stop all (POST only).
        Only for the dashboard's own page, as for the TV's input."""
        if not cast_mirror:
            self.send_json({"error": "Not found"}, 404)
            return
        if self.headers.get("X-Dashboard-Action") != "tv-cast":
            self.send_json({"error": "forbidden"}, 403)
            return
        query = self._query()
        if query.get("on") not in ("0", "1"):
            self.send_json({"error": "on must be 0 or 1"}, 400)
            return
        result = cast_mirror.set(query.get("tv", ""), query["on"] == "1")
        store.write("tv-cast", result["state"], persist=False)
        self.send_json(result, 200 if result["ok"] else
                       404 if result["error"] == "unknown TV" else 409)

    def _message_body(self, most=4096, action="message"):
        """A message request's JSON object, or None when it has been refused.
        Only for the dashboard's own page and its MCP server, as for the TV's input."""
        if self.headers.get("X-Dashboard-Action") != action:
            self.send_json({"error": "forbidden"}, 403)
            return None
        length = self.headers.get("Content-Length") or "0"
        if not length.isdigit() or int(length) > most:
            self.send_json({"error": "too large"}, 413)
            return None
        try:
            body = json.loads(self.rfile.read(int(length)) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("the body must be an object")
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
            return None
        return body

    def _handle_message(self):
        """Put a message on every display, or take it away (POST only)."""
        body = self._message_body()
        if body is None:
            return
        try:
            if "text" in body:
                shown = message_board.show(body["text"], body.get("seconds", DEFAULT_SECONDS),
                                           body.get("sender"), body.get("person", False))
            else:
                message_board.clear()
                shown = None
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
            return
        self.send_json({"ok": True, "message": shown})

    def _handle_message_stream(self):
        """Begin, add to or end a message that is still being written (POST only)."""
        body = self._message_body()
        if body is None:
            return
        try:
            if "id" not in body:
                self.send_json({"ok": True, "id": message_board.start(body.get("seconds", DEFAULT_SECONDS))})
                return
            if "more" in body:
                message_board.more(body["id"], body["more"])
            if body.get("end"):
                message_board.end(body["id"], broken=bool(body.get("broken")))
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
            return
        except MessageGone as e:
            self.send_json({"error": str(e)}, 410)
            return
        self.send_json({"ok": True})

    def _handle_message_write(self):
        """Have the dashboard's model write a message on the displays (POST only).
        The answer comes when it is over, up to a minute later, and says how it went."""
        body = self._message_body(most=32 * 1024)
        if body is None:
            return
        try:
            result = message_writer.write(body.get("about"), body.get("facts", ""),
                                          body.get("seconds", DEFAULT_SECONDS), body.get("sender"))
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
            return
        except WriterUnavailable as e:
            self.send_json({"error": str(e)}, 503)
            return
        self.send_json({"ok": result["outcome"] == "whole", **result})

    def _handle_asked_screen(self, path):
        """A screen asked for in a sentence (providers/asked_screen.py), POST only:

            /api/screen         {"sentence", "minutes", "by", "display", "wait"}: ask for one.
                                With no sentence: end it, with "id" only that one
            /api/screen/job     the page that makes it: {"id", "page"} and "claim": true,
                                "first" or "look": {"brief", "report"}, or "failed": why
            /api/screen/model   the same page: its way to the model
        """
        body = self._message_body(most=ASKED_SCREEN_MOST if path != "/api/screen" else 4096, action="screen")
        if body is None:
            return
        try:
            self.send_json({"ok": True, **{"/api/screen": self._asked_screen, "/api/screen/job": self._asked_job,
                                           "/api/screen/model": self._asked_model}[path](body)})
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
        except AskGone as e:
            self.send_json({"error": str(e)}, 410)
        except AskUnavailable as e:
            self.send_json({"error": str(e)}, 503)

    @staticmethod
    def _asked_screen(body):
        if "sentence" not in body:
            return {"ended": asked_screens.end(body.get("id"))}
        wait = body.get("wait", 0)
        return asked_screens.ask(body["sentence"], body.get("minutes"), body.get("by"), body.get("display"),
                                 wait if isinstance(wait, (int, float)) else 0)

    @staticmethod
    def _asked_job(body):
        job, page = body.get("id"), body.get("page")
        if "failed" in body:
            asked_screens.failed(job, page, body["failed"])
        elif "first" in body or "look" in body:
            done, tell = (("first", asked_screens.drawn) if "first" in body else ("look", asked_screens.looked))
            said = body[done] if isinstance(body[done], dict) else {}
            tell(job, page, said.get("brief"), said.get("report"))
        else:
            return {"yours": asked_screens.claim(job, page)}
        return {}

    @staticmethod
    def _asked_model(body):
        """A model often thinks for longer than nginx holds a silent request open
        (30 seconds), so the page asks, and then asks for the answer until it is there."""
        job, page = body.get("id"), body.get("page")
        if "number" in body:
            return asked_screens.answer(job, page, body["number"], ASKED_SCREEN_WAIT_SECONDS)
        return {"number": asked_screens.model(job, page, body.get("kind"), body.get("system"), body.get("user"),
                                              body.get("turns"), body.get("schema"))}

    def _handle_message_events(self):
        """The message feed's envelope, now and at each change, for as long as the page listens."""
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")  # nginx: pass each one on at once
        self.end_headers()
        seen = None
        try:
            while True:
                revision = message_board.wait(seen, MESSAGE_EVENTS_IDLE_SECONDS)
                if revision == seen:
                    self.wfile.write(b": still here\n\n")
                else:
                    self.wfile.write(b"data: " + json.dumps(store.read(MESSAGE_FEED)).encode() + b"\n\n")
                seen = revision
        except OSError:
            pass  # the page is gone

    # --------------------------------------------------------- legacy surface

    def _feed_data(self, name, default=None):
        return store.data(name, default) if store else default

    def _feed_updated(self, name):
        envelope = store.read(name) if store else None
        return envelope["updated"] if envelope else None

    def _handle_version(self):
        # Old UI polls this for auto-reload; consolidated into the manifest
        # for the new UI.
        self.send_json({
            "version": DEPLOY_VERSION,
            "server_start": SERVER_START_TIME,
        })

    def _handle_gps(self):
        gps = self._feed_data("gps") or {}
        self.send_json({
            "response": {
                "location": {
                    "latitude": gps.get("latitude"),
                    "longitude": gps.get("longitude"),
                    "speed": gps.get("speed", 0),
                }
            },
            "updated": self._feed_updated("gps"),
        })

    def _handle_motion(self):
        motion = self._feed_data("motion") or {}
        self.send_json({**motion, "updated": self._feed_updated("motion")})

    def _handle_status(self):
        self.send_json({
            "gps": self._feed_data("gps") or {},
            "motion": self._feed_data("motion") or {},
            "anchor": get_anchor(),
            "activities_updated": self._feed_updated("activities"),
            "photos_updated": self._feed_updated("photos"),
            "peplink_updated": self._feed_updated("peplink"),
        })

    def _handle_activities(self):
        data = self._feed_data("activities")
        if data:
            self.send_json({**data, "updated": self._feed_updated("activities")})
        else:
            self.send_json({
                "location_name": MANUAL_LOCATION_NAME or "Your Location",
                "location_sub": MANUAL_LOCATION_SUB,
                "activities": [],
                "updated": None,
            })

    def _handle_photos(self):
        data = self._feed_data("photos") or {"photos": [], "location_name": ""}
        self.send_json({**data, "updated": self._feed_updated("photos")})

    def _handle_weather(self):
        data = self._feed_data("weather")
        if data:
            self.send_json(data)
        else:
            self.send_json({"error": "Weather not yet available"}, 500)

    def _handle_victron(self):
        data = self._feed_data("victron")
        if data:
            self.send_json(data)
        else:
            self.send_json({"error": "VRM not configured"}, 500)

    def _handle_peplink(self):
        data = self._feed_data("peplink")
        if data:
            self.send_json({**data, "updated": self._feed_updated("peplink")})
        else:
            self.send_json({"wan": {}, "speedfusion": {"status": "UNKNOWN"},
                            "clients": 0, "updated": None})

    def _handle_airstream_photos(self):
        data = self._feed_data("airstream-photos") or {"photos": []}
        self.send_json(data)

    def _handle_nearby_place(self):
        data = self._feed_data("nearby-place")
        if data:
            self.send_json(data)
        else:
            anchor = get_anchor()
            self.send_json({"place": None,
                            "lat": anchor.get("latitude"),
                            "lon": anchor.get("longitude")})

    def _handle_immich_photo(self):
        """Proxy an Immich thumbnail so the kiosk can hotlink it.

        Immich thumbnails need an x-api-key header (not settable from an <img>),
        so the server fetches with the key and streams the bytes back, cached on
        disk under SPOOL_DIR/immich-cache. The Immich POI provider pre-sets
        photo_url to /api/immich-photo?id=<assetId>.
        """
        asset_id = (self._query().get("id") or "").strip()
        # Immich asset ids are UUIDs; allow only safe characters.
        if not asset_id or not all(c.isalnum() or c in "-_" for c in asset_id):
            self.send_json({"error": "bad id"}, 400)
            return

        endpoint = (secrets.get("immich.endpoint") or "").rstrip("/")
        # immich.token may hold several keys (one per family member); any single
        # key can fetch any accessible thumbnail — try them until one works.
        keys = [k.strip() for k in (secrets.get("immich.token") or "").split(",") if k.strip()]
        if not endpoint or not keys:
            self.send_json({"error": "immich not configured"}, 503)
            return

        cache_dir = os.path.join(SPOOL_DIR, "immich-cache")
        cache_path = os.path.join(cache_dir, f"{asset_id}.jpg")

        data = None
        cached = open_cached(cache_path)
        if cached:
            with cached:
                data = cached.read()

        if data is None:
            api_base = endpoint if endpoint.endswith("/api") else endpoint + "/api"
            url = f"{api_base}/assets/{asset_id}/thumbnail?size=preview"
            last_err = None
            for key in keys:
                req = urllib.request.Request(url)
                req.add_header("x-api-key", key)
                try:
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        data = resp.read()
                    break
                except Exception as e:
                    last_err = e
            if data is None:
                log(f"immich-photo fetch failed for {asset_id}: {last_err}")
                self.send_json({"error": "not found"}, 404)
                return
            try:
                keep_cached(cache_path, [data])
            except OSError as e:
                log(f"immich-photo not kept: {e}")

        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle_immich_video(self):
        """Proxy an Immich video (short clip / live-photo motion) for playback.

        Same key-auth story as _handle_immich_photo, but the payload is the
        /assets/<id>/video/playback stream, cached on disk as mp4. Serves HTTP
        Range requests from the cached file so <video> seeking/looping works.
        """
        asset_id = (self._query().get("id") or "").strip()
        if not asset_id or not all(c.isalnum() or c in "-_" for c in asset_id):
            self.send_json({"error": "bad id"}, 400)
            return

        endpoint = (secrets.get("immich.endpoint") or "").rstrip("/")
        keys = [k.strip() for k in (secrets.get("immich.token") or "").split(",") if k.strip()]
        if not endpoint or not keys:
            self.send_json({"error": "immich not configured"}, 503)
            return

        cache_dir = os.path.join(SPOOL_DIR, "immich-cache")
        cache_path = os.path.join(cache_dir, f"{asset_id}.mp4")

        video = open_cached(cache_path)
        if not video:
            api_base = endpoint if endpoint.endswith("/api") else endpoint + "/api"
            url = f"{api_base}/assets/{asset_id}/video/playback"
            last_err = None
            for key in keys:
                req = urllib.request.Request(url)
                req.add_header("x-api-key", key)
                try:
                    # Stream to disk in chunks — playback files run tens of MB.
                    with urllib.request.urlopen(req, timeout=180) as resp:
                        keep_cached(cache_path, in_parts(resp))
                    break
                except Exception as e:
                    last_err = e
            video = open_cached(cache_path)
            if not video:
                log(f"immich-video fetch failed for {asset_id}: {last_err}")
                self.send_json({"error": "not found"}, 404)
                return
        with video:
            self._send_video(video)

    def _send_video(self, video):
        """An open file as mp4, whole or the part that a Range header asks for."""
        size = os.fstat(video.fileno()).st_size
        start, end, status = 0, size - 1, 200
        range_header = (self.headers.get("Range") or "").strip()
        if range_header.startswith("bytes="):
            try:
                spec = range_header[len("bytes="):].split(",")[0]
                s, _, e = spec.partition("-")
                if s:
                    start = int(s)
                    end = int(e) if e else size - 1
                elif e:  # suffix range: last N bytes
                    start = max(0, size - int(e))
                end = min(end, size - 1)
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                status = 206
            except ValueError:
                start, end, status = 0, size - 1, 200

        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "public, max-age=86400")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            video.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = video.read(min(1024 * 256, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass  # player seeked/closed mid-stream — normal for <video>

    def _handle_simple_feed(self, name, error):
        data = self._feed_data(name)
        if data:
            self.send_json(data)
        else:
            self.send_json({"error": error}, 500)

    def _handle_canvas(self):
        self._handle_simple_feed("canvas", "Canvas not configured")

    def _handle_school_calendar(self):
        self._handle_simple_feed("school-calendar", "School calendar not configured")

    def _handle_cache_clear(self):
        if self._refused():
            return
        params = self._query()
        result = providers.clear_cache(params.get("provider"))
        log(f"Cache cleared: {result}")
        self.send_json({"status": "cache cleared", **result})

    def _handle_refresh_photos(self):
        """Re-fetch photos for the current activities (background)."""
        if self._refused():
            return
        envelope = store.read("activities")
        data = envelope["data"] if envelope else None
        activities = copy.deepcopy(data.get("activities", [])) if data else []
        self.send_json({"status": "photo refresh triggered",
                        "activities_count": len(activities)})
        if not activities or not data:
            return

        def refetch():
            log("Photo refresh: background thread starting")
            before = [(act.pop("photo_url", None), act.get("photo_source")) for act in activities]
            own = [i for i, (url, _) in enumerate(before) if (url or "").startswith("/api/")]
            for i in own:  # a family photo is not looked up again
                activities[i]["photo_url"] = before[i][0]
            fetch_photos_for_activities(feed_ctx, activities)
            for act, (url, source) in zip(activities, before):
                if not act.get("photo_url") and url:
                    act["photo_url"], act["photo_source"] = url, source
            if store.read("activities")["version"] != envelope["version"]:
                log("Photo refresh: the list is another one by now, and stays as it is")
                return
            store.write("activities", {**data, "activities": activities},
                        source=envelope.get("source"))
            log("Photo refresh: background thread complete")
        threading.Thread(target=refetch, daemon=True).start()


_ROUTES = {
    # New surface
    "/api/manifest": DashboardHandler._handle_manifest,
    "/api/refresh": DashboardHandler._handle_refresh,
    "/api/message/events": DashboardHandler._handle_message_events,
    # Legacy surface (transition only — reshapes of spool envelopes)
    "/api/version": DashboardHandler._handle_version,
    "/api/gps": DashboardHandler._handle_gps,
    "/api/motion": DashboardHandler._handle_motion,
    "/api/status": DashboardHandler._handle_status,
    "/api/activities": DashboardHandler._handle_activities,
    "/api/photos": DashboardHandler._handle_photos,
    "/api/weather": DashboardHandler._handle_weather,
    "/api/victron": DashboardHandler._handle_victron,
    "/api/peplink": DashboardHandler._handle_peplink,
    "/api/airstream-photos": DashboardHandler._handle_airstream_photos,
    "/api/nearby-place": DashboardHandler._handle_nearby_place,
    "/api/immich-photo": DashboardHandler._handle_immich_photo,
    "/api/immich-video": DashboardHandler._handle_immich_video,
    "/api/canvas": DashboardHandler._handle_canvas,
    "/api/school-calendar": DashboardHandler._handle_school_calendar,
    "/api/cache/clear": DashboardHandler._handle_cache_clear,
    "/api/refresh-photos": DashboardHandler._handle_refresh_photos,
}

# =============================================================================
# Main
# =============================================================================

def asked_screens_from_config():
    """The screens that can be asked for in a sentence, or None: off unless
    [asked-screen] enabled is set."""
    if not config.get_bool("asked-screen.enabled", False):
        return None
    home_dir = os.path.join(layouts_dir_of(config), "home")
    dashboard = config.get("dashboard.name", "dashboard")
    try:
        catalog = load_catalog(config.get("layout.pane_catalog", ""))
    except (OSError, ValueError):
        catalog = []

    def screens():
        layouts = [store.data(f"layout.{form}") for form in layout_form_factors(config)]
        return saved_screens(layouts, home_dir, dashboard, set(store.cards.names()), catalog)
    records = config.get("asked-screen.records_dir", "") or os.path.join(
        config.get("paths.cache_dir", "/var/cache/dashboard"), "asked-screens")
    log(f"Screens can be asked for in a sentence; what was asked and answered is kept in {records}")
    return AskedScreens(store, LLMProviderChain(config, secrets, purpose="asked-screen"), screens,
                        config.get_int("asked-screen.minutes", DEFAULT_MINUTES), records, log)


def listen():
    """The server's socket: on its own box only, for nginx, unless [server] bind
    says otherwise."""
    return ThreadingHTTPServer((config.get("server.bind", "127.0.0.1"), PORT), DashboardHandler)


def main():
    global store, scheduler, feed_ctx, peplink_provider, tv_input, cast_mirror, message_board, message_writer
    global asked_screens, DEPLOY_VERSION

    log("Starting Dashboard Server (spool architecture)")
    DEPLOY_VERSION = compute_deploy_version()

    if not expire_manual_location() and (MANUAL_LATITUDE is not None or MANUAL_LOCATION_NAME):
        last_day = parse_until(MANUAL_LOCATION_UNTIL)
        if MANUAL_LOCATION_UNTIL and not last_day:
            log(f"WARNING: location.until is not a YYYY-MM-DD date: {MANUAL_LOCATION_UNTIL!r}")
        log(f"Manual location in effect: {MANUAL_LOCATION_NAME or 'unnamed'} "
            f"(until {last_day or 'it is removed from secrets.conf'})")

    store = SpoolStore(SPOOL_DIR, log_func=log, cards=Cards(config, log))

    # Motion manager (GPS, motion, anchor tracking) — only for dashboards
    # with a configured location provider (the Canvas box has none)
    has_location = bool(config.get("location.provider", ""))
    if has_location:
        init_motion_manager()

    # Factory callbacks for any remaining cache predicates
    def _get_location_for_cache():
        anchor = get_anchor()
        return (anchor.get("latitude"), anchor.get("longitude"))

    def _get_motion_for_cache():
        motion = get_motion()
        return {"is_moving": motion.get("is_moving", False),
                "speed_mps": motion.get("speed_mph", 0) / 2.23694}

    providers.set_location_callback(_get_location_for_cache)
    providers.set_motion_callback(_get_motion_for_cache)
    providers.set_log_func(log)

    # Peplink provider with its own poll thread
    peplink_provider = providers.hardware("peplink")
    if peplink_provider:
        peplink_provider._poll_interval = PEPLINK_POLL_INTERVAL
        peplink_provider._log = log
        log(f"Peplink provider initialized (poll interval: {PEPLINK_POLL_INTERVAL}s)")

    # A growing message changes several times a second: only its end is logged
    message_board = MessageBoard(lambda data: store.write(
        MESSAGE_FEED, data, persist=False, quiet=bool(data) and data.get("streamed") == "growing"))
    message_writer = MessageWriter(message_board, LLMProviderChain(config, secrets, purpose="message"), log)
    asked_screens = asked_screens_from_config()

    # The TV on the second display, switched over HDMI-CEC
    tv_input = tv_input_from_config(config, log)
    if tv_input:
        tv_input.on_change = lambda state: store.write("tv-input", state, persist=False)

    # The Cast TVs that can mirror the second display
    cast_mirror = cast_mirror_from_config(config, log)
    if cast_mirror:
        cast_mirror.on_change = lambda state: store.write("tv-cast", state, persist=False)

    # Feed context + table
    feed_ctx = FeedContext(
        providers=providers,
        config=config,
        secrets=secrets,
        store=store,
        log=log,
        get_gps=get_gps,
        get_motion=get_motion,
        get_anchor=get_anchor,
        manual_location_name=MANUAL_LOCATION_NAME,
        manual_location_sub=MANUAL_LOCATION_SUB,
    )
    # Seed the geocoding fallback from the last spooled location
    activities_data = store.data("activities") or {}
    saved_loc = activities_data.get("location_name", "")
    if saved_loc and saved_loc not in ("Your Location", "Unknown"):
        feed_ctx._last_known_location_name = saved_loc

    feeds = build_feeds(feed_ctx, get_peplink_provider=lambda: peplink_provider,
                        tv_input=tv_input, cast_mirror=cast_mirror)

    scheduler = SpoolScheduler(
        store, feeds, feed_ctx,
        tick_seconds=config.get_float("spool.tick", 5.0),
        max_workers=config.get_int("spool.workers", 3),
    )

    # Restore anchor, then start everything
    if motion_manager:
        load_anchor_state()
        if not start_at_itinerary_hotel() and MANUAL_LATITUDE and MANUAL_LONGITUDE:
            anchor = get_anchor()
            if not anchor.get("latitude"):
                motion_manager.set_anchor(MANUAL_LATITUDE, MANUAL_LONGITUDE)
                log(f"Anchor set from manual location: {MANUAL_LATITUDE}, {MANUAL_LONGITUDE}")
        motion_manager.start()
        threading.Thread(target=_anchor_saver_loop, daemon=True).start()

    if peplink_provider:
        peplink_provider.start()
    scheduler.start()

    server = listen()
    log(f"Server running on port {PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("Shutting down")
        server.shutdown()

if __name__ == "__main__":
    main()
