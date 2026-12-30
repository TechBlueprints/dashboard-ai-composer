#!/usr/bin/env python3
"""
Dashboard MCP server

Lets an assistant see and change this dashboard over MCP: which panes
each screen shows, its colours, a feed fetched again, a message typed out on
every display, the TV's input; and, where the settings turn it on, a screen asked
for in a sentence.
docs/DASHBOARD_MCP.md has the tools, the setup and the ways back.

It runs beside dashboard_server.py as a service of its own, so a fault here
cannot take the screen down, and it has no other way in than that server's own
HTTP endpoints and one directory of layouts (providers/layout/custom.py). The
hand-written layouts are never written.

    POST /mcp       MCP, streamable HTTP: one JSON-RPC message in, one JSON
                    answer out. No sessions, no event stream.
    GET  /health    open, says only that it runs

Every /mcp request needs `Authorization: Bearer <key>`. Standard library only,
like the dashboard server, so the box needs nothing installed.

Environment:
    DASHBOARD_MCP_KEYS      accepted keys, comma list of id:key. Required.
    DASHBOARD_MCP_HOST      address to listen on (default 127.0.0.1)
    DASHBOARD_MCP_PORT      port (default 8770)
    DASHBOARD_CONFIG_FILE   as for the dashboard server
"""

import copy
import hmac
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from providers.asked_screen import DEFAULT_MINUTES, FEED as ASKED_SCREEN, MAX_SENTENCE, MINUTES, MOST_WAIT
from providers.config import load_config
from providers.layout.catalog import load as load_catalog, load_looks
from providers.layout.custom import CustomLayoutStore
from providers.layout.schema import NIGHT_MODES, validate_layout
from providers.layout.static import StaticLayoutProvider
from providers.message_writer import MAX_ABOUT, MAX_FACTS, OUTCOMES, WHOLE_SECONDS
from providers.screen_message import DEFAULT_SECONDS, MAX_CHARS, MAX_LINES, MAX_SENDER, SECONDS

SERVER_INFO = {"name": "dashboard", "version": "1.0.0"}
PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
MAX_BODY_BYTES = 256 * 1024
DROP_BYTES, DROP_SECONDS = 16 * MAX_BODY_BYTES, 5   # of a refused request, read before hanging up
MIN_KEY_LENGTH = 32
APPLY_TIMEOUT_SECONDS = 8
TV_INPUTS = ("dashboard", "previous")

def _title(look):
    return look.get("title") or look["name"]


def instructions_for(looks, asks=False):
    """What the server tells a caller at the start. ``looks``: the catalogue's
    looks (providers/layout/catalog.py), each a fixed whole-screen design.
    ``asks``: whether a screen can be asked for in a sentence here."""
    about_asking = (
        " ask_screen puts a screen that answers one sentence on the displays for a while, made from the "
        "dashboard's own data; it changes no layout either." if asks else "")
    about_looks = ""
    if looks:
        names = " or ".join(f'"{look["name"]}"' for look in looks)
        titles = " or ".join(_title(look) for look in looks)
        about_looks = (
            f"A state with \"screen\": {names} is drawn by a fixed {titles} design: its slots do not "
            "show, and only its colours (set_theme), dwellSeconds and display have an effect. "
            "To choose the panes of such a state, take its \"screen\" setting out, and tell the "
            f"person first that this replaces the {titles} look on that display. ")
    return (
        "Controls one wall dashboard. Read get_layout before changing anything. "
        + about_looks +
        "list_panes says which panes have data on this dashboard. Try a layout with check_layout, "
        "then set_layout. Every change shows at once and can be taken back with undo_layout. "
        "show_message covers every display with your words for a while; write_message has the "
        "dashboard's own model word a text and write it there in sight. Neither changes a layout."
        + about_asking
    )


def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] [mcp] {msg}", flush=True)


class ToolError(Exception):
    """Something the caller can act on; its text is the tool's answer."""


# =============================================================================
# What the tools do
# =============================================================================

class Dashboard:
    def __init__(self, config, api_url=None):
        self.name = config.get("dashboard.name", "dashboard")
        self.form_factors = config.get_list("layout.form_factors", ["landscape", "portrait"])
        port = config.get_int("server.port", 5000)
        self._api = (api_url or f"http://127.0.0.1:{port}").rstrip("/")
        self._catalog_path = config.get("layout.pane_catalog", "")
        self.asks = config.get_bool("asked-screen.enabled", False)
        custom_dir = config.get("layout.custom_dir", "")
        self._custom = CustomLayoutStore(custom_dir) if custom_dir else None
        # Built without the custom directory's say: the hand-written layout
        self._hand_written = StaticLayoutProvider(
            layouts_dir=config.get("layout.layouts_dir", "") or None, log_func=log)
        self._lock = threading.Lock()  # one change at a time, to the end

    # --------------------------------------------------------- the dashboard

    def _call(self, path, method="GET", headers=None, body=None, timeout=30):
        """(status, body) of one of the dashboard server's own endpoints."""
        request = urllib.request.Request(
            f"{self._api}{path}", method=method, headers=headers or {},
            data=json.dumps(body or {}).encode() if method == "POST" else None)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.load(e)
            except ValueError:
                return e.code, {}
        except (OSError, ValueError) as e:
            raise ToolError(f"The dashboard's server does not answer: {e}")

    def _feeds(self):
        return self._call("/api/manifest")[1].get("feeds", {})

    def _shown(self, form_factor):
        """The layout document the screens draw now, or None."""
        status, envelope = self._call(f"/api/feed/layout.{form_factor}")
        return envelope.get("data") if status == 200 else None

    def _catalog(self):
        try:
            return load_catalog(self._catalog_path)
        except (OSError, ValueError) as e:
            raise ToolError(f"The list of panes cannot be read: {e}")

    def looks(self):
        """The catalogue's looks; [] when it names none or cannot be read."""
        return load_looks(self._catalog_path) or []

    def _known_form_factor(self, form_factor):
        if form_factor not in self.form_factors:
            raise ToolError(f"form_factor must be one of {self.form_factors}")
        return form_factor

    def _history(self, form_factor):
        if not self._custom:
            return []
        try:
            return self._custom.entries(self.name, form_factor)
        except ValueError as e:
            raise ToolError(str(e))

    # ----------------------------------------------------------------- reads

    def get_status(self, _by):
        manifest = self._call("/api/manifest")[1]
        feeds = manifest.get("feeds", {})
        screens = {}
        for ff in self.form_factors:
            history = self._history(ff)
            screens[ff] = {
                "layout": "custom" if history and history[-1].get("layout") else "hand-written",
                "changes_that_can_be_undone": len(history),
            }
        status = {
            "dashboard": self.name,
            "server_started": manifest.get("server_start"),
            "form_factors": screens,
            # When each feed's readings are from, not only when they were fetched
            "feeds": {name: feed.get("read") or feed.get("updated") for name, feed in sorted(feeds.items())},
        }
        if "tv-input" in feeds:
            status["tv_input"] = self._call("/api/feed/tv-input")[1].get("data")
        if "message" in feeds:
            message = self._call("/api/feed/message")[1].get("data") or {}
            status["message_on_screen"] = message.get("text") or (
                "(one is being written)" if message.get("streamed") == "waiting" else None)
        if self.asks and ASKED_SCREEN in feeds:
            asked = self._call(f"/api/feed/{ASKED_SCREEN}")[1].get("data")
            status["asked_screen"] = asked and {
                key: asked[key] for key in ("sentence", "by", "state", "displays", "minutes", "says") if key in asked
            } | {"until": _clock(asked["until"])}
        return status

    def list_panes(self, _by):
        feeds = set(self._feeds())
        panes = []
        for pane in self._catalog():
            missing = [f for f in pane.get("feeds", []) if f not in feeds]
            panes.append({
                "name": pane["name"],
                "description": pane.get("description", ""),
                "smallest_share_of_screen": (pane.get("size") or {}).get("min"),
                "aspect": pane.get("aspect"),
                "not_together_with": pane.get("conflictsWith", []),
                "feeds_missing_on_this_dashboard": missing,
            })
        return {"panes": panes}

    def get_layout(self, _by, form_factor="landscape"):
        self._known_form_factor(form_factor)
        layout = self._shown(form_factor)
        if layout is None:
            raise ToolError(f"No {form_factor} layout is in effect yet")
        history = self._history(form_factor)
        return {
            "layout": layout,
            "set_by": ({k: history[-1].get(k) for k in ("by", "note", "saved_at")}
                       if history and history[-1].get("layout") else "hand-written"),
            "notes": self._look_notes(layout),
            "changes": [{k: e.get(k) for k in ("saved_at", "by", "note")} for e in history],
        }

    def check_layout(self, _by, layout, form_factor="landscape"):
        self._known_form_factor(form_factor)
        _, errors, notes = self._examine(layout, form_factor)
        return {"valid": not errors, "errors": errors, "notes": notes}

    # ---------------------------------------------------------------- writes

    def set_layout(self, by, layout, note, form_factor="landscape"):
        self._known_form_factor(form_factor)
        layout, errors, notes = self._examine(layout, form_factor)
        if errors:
            raise ToolError("Not changed. The layout has faults: " + "; ".join(errors))
        self._change(form_factor, layout, by, note)
        return {"changed": True, "showing": layout, "notes": notes}

    def set_theme(self, by, note, form_factor="landscape", night_mode=None, **asked):
        """``asked``: for each look of the catalogue, ``<look>`` (its colours)
        and ``<look>_until`` (their last day), as set_theme's schema lists."""
        self._known_form_factor(form_factor)
        names = [look["name"] for look in self.looks()]
        known = [arg for name in names for arg in (name, f"{name}_until")]
        unknown = sorted(set(asked) - set(known))
        if unknown:
            raise ToolError(f"{unknown[0]} is not an argument of set_theme")
        asked = {arg: value for arg, value in asked.items() if value is not None}
        if night_mode is None and not asked:
            said = ["night_mode"] + known
            raise ToolError("Say at least one of " + (
                f"{', '.join(said[:-1])} and {said[-1]}" if len(said) > 1 else said[0]))
        layout = copy.deepcopy(self._shown(form_factor))
        if layout is None:
            raise ToolError(f"No {form_factor} layout is in effect yet")
        theme = dict(layout.get("theme") or {})
        if night_mode is not None:
            theme["nightMode"] = night_mode
        for name in names:
            if name in asked:
                theme[name] = asked[name]
                theme.pop(f"{name}Until", None)  # the last day belonged to the old colours
            if f"{name}_until" in asked:
                theme[f"{name}Until"] = asked[f"{name}_until"]
        layout["theme"] = theme
        return self.set_layout(by, layout, note, form_factor)

    def undo_layout(self, by, form_factor="landscape"):
        self._known_form_factor(form_factor)
        with self._lock:
            before = self._history(form_factor)
            if not before:
                raise ToolError("There is no change to undo: the hand-written layout is in effect")
            undone = before[-1]
            self._apply(form_factor, before, lambda: self._custom.pop(self.name, form_factor))
        log(f"{by}: undid {form_factor} {undone.get('note', '')!r}")
        return {"undone": {k: undone.get(k) for k in ("saved_at", "by", "note", "layout")},
                "showing": self._shown(form_factor)}

    def reset_layout(self, by, note, form_factor="landscape"):
        self._known_form_factor(form_factor)
        if not (self._history(form_factor) or [{}])[-1].get("layout"):
            return {"changed": False, "reason": "The hand-written layout is already in effect"}
        self._change(form_factor, None, by, note)
        return {"changed": True, "showing": self._shown(form_factor)}

    def refresh_feed(self, by, feed):
        if feed not in self._feeds():
            raise ToolError(f"No feed {feed!r} here. get_status lists them")
        if feed == "layout" or feed.startswith("layout."):
            raise ToolError("Layouts are changed with set_layout, undo_layout and reset_layout")
        status, body = self._call(f"/api/refresh?feed={urllib.parse.quote(feed)}", "POST")
        if status != 200:
            raise ToolError(f"{feed} is not fetched on a schedule, so it cannot be asked for again")
        log(f"{by}: refresh {feed}")
        return body

    def show_message(self, by, text, seconds=DEFAULT_SECONDS, sender=None):
        # The caller's own words unless it names somebody else
        person = bool(sender and sender.strip()) and sender.strip().lower() != by.lower()
        shown = self._message({"text": text, "seconds": seconds, "person": person,
                               "sender": sender if person else by.capitalize()})
        log(f"{by}: message for {seconds} s: {shown['text']!r}")
        return {"showing": shown["text"], "seconds": seconds,
                "note": "Every display starts typing it at the same moment, in about 5 seconds"}

    def write_message(self, by, about, facts, seconds=DEFAULT_SECONDS):
        status, said = self._call("/api/message/write", "POST", {
            "X-Dashboard-Action": "message", "Content-Type": "application/json"},
            {"about": about, "facts": facts, "seconds": seconds, "sender": by.capitalize()},
            timeout=WHOLE_SECONDS + 10)
        if status == 404:
            raise ToolError("This dashboard's server is too old to write messages")
        if status != 200:
            raise ToolError(f"No message was begun, the displays are as they were: {said.get('error', status)}")
        outcome = said["outcome"]
        log(f"{by}: message about {about!r}: {outcome}")
        if outcome == "whole":
            return {"showing": said["text"], "seconds": said["seconds"],
                    "first_word_after_seconds": said["first_word_after"],
                    "note": "It is whole and on every display. If a fact in it is wrong, clear_message takes it away"}
        if outcome in ("taken-away", "replaced"):
            return {"showing": None, "note": f"Not finished: {OUTCOMES[outcome]}. Do not send it again unasked"}
        if outcome in ("no-answer", "empty"):
            raise ToolError(f"There is no message: {OUTCOMES[outcome]}. The displays say so for a few seconds. "
                            "show_message can show words of your own")
        raise ToolError(f"The message is not whole: {OUTCOMES[outcome]}. It reads: {said['text']!r}. "
                        "clear_message takes it away, show_message puts words of your own in its place")

    def clear_message(self, by):
        self._message({})
        log(f"{by}: message cleared")
        return {"cleared": True}

    def ask_screen(self, by, sentence, minutes=None, display=None):
        status, said = self._screen({"sentence": sentence, "minutes": minutes, "display": display,
                                     "by": by.capitalize(), "wait": MOST_WAIT})
        if status != 200:
            raise ToolError(f"Nothing was begun, the displays are as they were: {said.get('error', status)}")
        state = said["state"]
        log(f"{by}: a screen for {sentence!r}: {state} after {said['seconds']} s")
        if state == "standing":
            where = "every display" if said["display"] == "all" else f"display {said['display']}"
            shows = {"until": _clock(said["until"]), "minutes": said["minutes"], "on": where}
            if said["kind"] == "saved":
                return {"showing": f"the saved screen {said['title']!r}", "frames": said["frames"], **shows,
                        "note": ("That display has no other screen: it shows this one at any time" if said.get("only")
                                 else "One of the dashboard's own screens. It stays until then, or until somebody "
                                      "turns to another at the display")}
            return {"showing": f"a new screen, {said['title']!r}", "frames": said["frames"], **shows,
                    "note": "The dashboard's model made it and is looking at it once more: it may change once in the "
                            "next half minute. end_screen, or Close on the touchscreen, takes it away"}
        if state == "working":
            return {"showing": None, "note": "It is still being made, and the displays say so. It comes by itself "
                                             "within a minute or two, or the displays say that none came; get_status "
                                             "has how it is. Do not ask again: that would begin anew"}
        if state == "over":
            return {"showing": None, "note": "Somebody ended it, or another sentence took its place, before it was "
                                             "there. Do not ask again unasked"}
        raise ToolError(f"There is no screen: {said['says']} ({said['why']}). The displays say so for a few seconds "
                        "and are then as before")

    def end_screen(self, by):
        status, said = self._screen({})
        if status != 200:
            raise ToolError(f"Not ended: {said.get('error', status)}")
        log(f"{by}: the asked screen ended")
        return {"ended": said["ended"], **({} if said["ended"] else {"note": "None was asked for"})}

    def _screen(self, body):
        status, said = self._call("/api/screen", "POST", {
            "X-Dashboard-Action": "screen", "Content-Type": "application/json"},
            {key: value for key, value in body.items() if value is not None}, timeout=MOST_WAIT + 10)
        if status == 404:
            raise ToolError("This dashboard's server does not take sentences: it is too old, or was not "
                            "restarted since that was turned on")
        return status, said

    def _message(self, body):
        status, answer_ = self._call("/api/message", "POST", {
            "X-Dashboard-Action": "message", "Content-Type": "application/json"}, body)
        if status == 404:
            raise ToolError("This dashboard's server is too old to show messages")
        if status != 200:
            raise ToolError(f"No message was changed: {answer_.get('error', status)}")
        return answer_.get("message")

    def switch_tv_input(self, by, to):
        status, body = self._call(f"/api/tv-input?to={urllib.parse.quote(to)}", "POST",
                                  {"X-Dashboard-Action": "tv-input"})
        if status == 404:
            raise ToolError("This dashboard has no TV input control")
        if status != 200:
            raise ToolError(f"The TV was not switched: {body.get('error', status)}")
        log(f"{by}: TV input to {to}")
        return body

    # -------------------------------------------------------- how it is done

    def _examine(self, layout, form_factor):
        """(the layout as it would be saved, its faults, what to know about it)"""
        layout = {k: v for k, v in layout.items() if k != "_meta"}
        layout.setdefault("schema", "layout/v2")
        layout.setdefault("dashboard", self.name)
        layout.setdefault("formFactor", form_factor)
        feeds = self._feeds()
        catalog = self._catalog()
        try:
            _, errors = validate_layout(layout, catalog=catalog, feed_names=list(feeds),
                                        looks=load_looks(self._catalog_path))
        except (TypeError, ValueError, AttributeError) as e:
            return layout, [f"the document is malformed: {e}"], []
        if layout["dashboard"] != self.name:
            errors.append(f"dashboard must be {self.name!r}")
        if layout["formFactor"] != form_factor:
            errors.append(f"formFactor must be {form_factor!r}")
        if errors:
            return layout, errors, []

        notes = self._look_notes(layout)
        needs = {p["name"]: p.get("feeds", []) for p in catalog}
        for name, state in layout["states"].items():
            for pane in _panes(state["slots"]):
                missing = [f for f in needs.get(pane, []) if f not in feeds]
                if missing:
                    notes.append(f"states.{name}: {pane} has no data here for {', '.join(missing)}")
        now = self._shown(form_factor) or {}
        gone = _displays(now) - _displays(layout)
        if gone:
            notes.append(f"No state is left for display {', '.join(map(str, sorted(gone)))}, "
                         "which has one now")
        return layout, errors, notes

    def _look_notes(self, layout):
        titles = {look["name"]: _title(look) for look in self.looks()}
        return [f"states.{name} is drawn by the {titles.get(state['screen'], state['screen'])} "
                "design: its slots do not show"
                for name, state in (layout.get("states") or {}).items()
                if isinstance(state, dict) and state.get("screen")]

    def _change(self, form_factor, layout, by, note):
        with self._lock:
            if not self._custom:
                raise ToolError("Layout changes are off here: [layout] custom_dir is not set")
            before = self._history(form_factor)
            self._apply(form_factor, before, lambda: self._custom.push(
                self.name, form_factor, layout, by=by, note=note))
        log(f"{by}: {'set' if layout else 'reset'} {form_factor} layout: {note!r}")

    def _apply(self, form_factor, before, change):
        """Make a change to the custom layouts and see it on the dashboard;
        put things back as they were when it does not get there."""
        try:
            change()
        except (OSError, ValueError) as e:
            raise ToolError(f"Not changed, it could not be saved: {e}")
        entry = (self._history(form_factor) or [{}])[-1]
        wanted = entry.get("layout") or self._hand_written.get_layout(self.name, form_factor)
        try:
            self._show(form_factor, wanted)
        except ToolError as e:
            self._custom.replace(self.name, form_factor, before)
            try:
                self._respool(form_factor)
            except ToolError:
                pass  # it takes the old layout when it is back
            raise ToolError(f"Not changed. {e}")

    def _respool(self, form_factor):
        status, body = self._call(
            f"/api/refresh?feed=layout.{form_factor}&source=static", "POST")
        if status != 200:
            raise ToolError(f"The dashboard refused: {body.get('error', status)}")

    def _show(self, form_factor, wanted):
        self._respool(form_factor)
        deadline = time.monotonic() + APPLY_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if self._shown(form_factor) == wanted:
                return
            time.sleep(0.1)
        raise ToolError("The dashboard did not take the layout. Its log says why "
                        "(journalctl -u dashboard-server)")


def _clock(ms):
    at = datetime.fromtimestamp(ms / 1000)
    return f"{at.hour % 12 or 12}:{at:%M %p}"


def _panes(slots):
    """Every pane name in a valid state's slots."""
    for slot in slots:
        if isinstance(slot, str):
            yield slot
        elif "pane" in slot:
            yield slot["pane"]
        elif "group" in slot:
            yield from _panes(slot["group"])
        elif "rotation" in slot:
            yield from _panes(slot["rotation"]["members"])


def _displays(layout):
    return {s.get("display", 1) for s in (layout.get("states") or {}).values()}


# =============================================================================
# The tools as MCP lists them
# =============================================================================

_FORM_FACTOR = {"type": "string", "description":
                "Which way the screen stands. The displays in use are landscape.",
                "default": "landscape"}
_NOTE = {"type": "string", "description":
         "What was asked for, in a few words. Kept with the change."}
_LAYOUT = {"type": "object", "description":
           "The whole layout/v2 document, as get_layout returns it with the change made. "
           "states: name -> {slots, dwellSeconds (10-600, needed when states take turns), "
           "display (1 = touchscreen, 2 = television), screen, when}. A slot is one of "
           "{\"pane\": name}, {\"group\": [names or {pane, weight}], \"direction\": \"column\"|\"row\"} "
           "or {\"rotation\": {\"dwellSeconds\": n, \"members\": [...]}}, each with an optional "
           "weight 0.1-10 for its share of the screen."}


def _tool(name, title, description, properties=None, required=(), reads=False, undoable=True):
    return {
        "name": name, "title": title, "description": description,
        "inputSchema": {"type": "object", "properties": properties or {},
                        "required": list(required), "additionalProperties": False},
        "annotations": {"readOnlyHint": reads, "destructiveHint": not (reads or undoable),
                        "openWorldHint": False},
    }


def _look_colours(looks):
    """set_theme's arguments for the looks: ``<look>`` and ``<look>_until``."""
    properties = {}
    for look in looks:
        name, themes = look["name"], list(look.get("themes") or [])
        properties[name] = {"type": "string", "enum": sorted(themes), "description":
                            f"Colours of the {_title(look)} screens, on every display"}
        properties[f"{name}_until"] = {"type": "string", "description":
                                       "Last day for those colours, YYYY-MM-DD; "
                                       f"its own ({themes[0]}) after it"}
    return properties


def tools_for(looks, asks=False):
    """The tools, with set_theme offering the colours of these looks, and those
    for a screen asked for in a sentence where that is turned on."""
    tools = [dict(tool) for tool in _FIXED_TOOLS + (_ASKING_TOOLS if asks else [])]
    for tool in tools:
        if tool["name"] == "set_theme":
            schema = dict(tool["inputSchema"])
            schema["properties"] = {"night_mode": schema["properties"]["night_mode"],
                                    **_look_colours(looks),
                                    **{k: v for k, v in schema["properties"].items()
                                       if k != "night_mode"}}
            tool["inputSchema"] = schema
    return tools


_FIXED_TOOLS = [
    _tool("get_status", "Dashboard status",
          "What this dashboard is, which layouts are in effect, when each feed was last "
          "updated, and what the TV is on.", reads=True),
    _tool("list_panes", "List panes",
          "Every pane a layout can show: what it is, how much of the screen it needs, which "
          "panes it cannot stand beside, and whether its data exists on this dashboard.",
          reads=True),
    _tool("get_layout", "Get layout",
          "The layout the screens draw now, who set it, and the changes that can be undone.",
          {"form_factor": _FORM_FACTOR}, reads=True),
    _tool("check_layout", "Check layout",
          "Check a layout without showing it: its faults, and what would not show.",
          {"layout": _LAYOUT, "form_factor": _FORM_FACTOR}, ["layout"], reads=True),
    _tool("set_layout", "Set layout",
          "Show a layout on the dashboard at once. A layout with faults changes nothing.",
          {"layout": _LAYOUT, "note": _NOTE, "form_factor": _FORM_FACTOR}, ["layout", "note"]),
    _tool("set_theme", "Set colours",
          "Change the dashboard's colours or night mode, and nothing else.",
          {"night_mode": {"type": "string", "enum": list(NIGHT_MODES),
                          "description": "auto is night from 8 PM to 7 AM"},
           "note": _NOTE, "form_factor": _FORM_FACTOR}, ["note"]),
    _tool("undo_layout", "Undo last change",
          "Take the last layout or colour change back.", {"form_factor": _FORM_FACTOR}),
    _tool("reset_layout", "Back to the hand-written layout",
          "Show the layout the dashboard came with. This can be undone too.",
          {"note": _NOTE, "form_factor": _FORM_FACTOR}, ["note"]),
    _tool("refresh_feed", "Fetch data again",
          "Fetch one feed's data again now, for instance weather. activities and photos "
          "search for many minutes: only when asked for.",
          {"feed": {"type": "string", "description": "A feed name from get_status"}}, ["feed"]),
    _tool("show_message", "Show a message",
          "Cover every display of this dashboard with a short message, typed out word by word in "
          "large capitals, and go back to the screens after it. Takes the place of a message "
          "already there. Its Dismiss button on the touchscreen takes it away sooner. For exact "
          "words; to have a text worded for you from facts, use write_message.",
          {"text": {"type": "string", "description":
                    f"The words as given. A line break starts a new part: it comes below, after a short pause. At most {MAX_CHARS} "
                    f"characters on {MAX_LINES} lines."},
           "seconds": {"type": "integer", "default": DEFAULT_SECONDS, "description":
                       f"How long it stays, {SECONDS[0]} to {SECONDS[1]}, counted from its first word. Long "
                       "enough for people across the room to notice it, walk over and read it twice: "
                       f"leave it at {DEFAULT_SECONDS} for a line or two, 120 or more for a joke, for "
                       "longer text, or when someone is being called over to read it"},
           "sender": {"type": "string", "maxLength": MAX_SENDER, "description":
                      "The first name of the person whose words these are, when someone gave you the words to "
                      "show. Leave it out for words of your own, such as a joke you were asked for: the "
                      "screen says who a message is from, and then that is you"}}, ["text"]),
    _tool("write_message", "Have a message written",
          "Cover every display with a message that the dashboard's own language model words and "
          "writes there while people watch, as in a chat. You give the subject and the facts, not "
          "the wording. Prefer it over show_message when the text still has to be worded and is "
          "more than a line or two: a summary, an explanation, the answer to a question, a story, "
          "a good morning with the day's plan. Do not use it for exact words, whether yours or "
          "somebody's you pass on, for anything that has to be right to the letter, or for what "
          "must be seen at once, such as a call to dinner: that is show_message. The model thinks "
          "first, often 5 to 20 seconds; until its first word the displays say that a message from you is "
          f"being written. The call answers when it is over, after {WHOLE_SECONDS} seconds at most, "
          "with the words as they were shown, or with what went wrong. One call for one message: a "
          "second takes the first one's place, finished or not. Its Dismiss button and "
          "clear_message take it away.",
          {"about": {"type": "string", "description":
                     "What the message is to say and to whom, in a sentence or two, with its tone and "
                     "length where they matter: \"Good morning for the children, cheerful, three "
                     "sentences: the weather and what is planned\". About 50 words come where you "
                     f"name no length. At most {MAX_ABOUT} characters"},
           "facts": {"type": "string", "description":
                     "Everything the text may say, as short notes: names, times, numbers, places. The "
                     "model knows nothing else: not the date, not this conversation, not what the "
                     "dashboard shows. Leave out what people in the room should not read. Empty only for a "
                     f"text that needs none, such as a joke. At most {MAX_FACTS} characters"},
           "seconds": {"type": "integer", "default": DEFAULT_SECONDS, "description":
                       f"How long it stays, {SECONDS[0]} to {SECONDS[1]}, counted from its last word. A long "
                       "text stays longer by itself, until it can have been read"}}, ["about", "facts"]),
    _tool("clear_message", "Take the message away",
          "Take the message off the displays now."),
    _tool("switch_tv_input", "Switch the TV's input",
          "Put the TV on this dashboard, or back on what it was on before (at a hotel, the "
          "hotel's own box).",
          {"to": {"type": "string", "enum": list(TV_INPUTS)}}, ["to"]),
]
#: Only where [asked-screen] enabled is set
_ASKING_TOOLS = [
    _tool("ask_screen", "Ask for a screen",
          "Put a whole screen on the displays that shows what one sentence asks for, in place of the home "
          "screens for a while. If one of the dashboard's own saved screens shows it, that one comes, within "
          "seconds. Otherwise the dashboard's own model makes a new one from the dashboard's data, which takes "
          "about half a minute to two minutes; until then the displays say that it is being made. Use it for "
          "readings, lists and comparisons people want to look at (\"Show me places to eat\"), and when "
          "something the dashboard knows needs a closer look. For words of any kind use show_message or "
          "write_message. It knows only what the dashboard's feeds have: nothing from this conversation. One "
          "call for one screen: a second takes the first one's place. The call answers when the screen stands, "
          f"or after {MOST_WAIT} seconds with how far it is.",
          {"sentence": {"type": "string", "description":
                        "What the screen is to show, in one sentence, as a person in the room would say it. At "
                        f"most {MAX_SENTENCE} characters"},
           "minutes": {"type": "integer", "description":
                       f"How long it stands, {MINUTES[0]} to {MINUTES[1]}. Leave it out unless somebody said: then "
                       f"it is what the sentence says, else {DEFAULT_MINUTES} or this dashboard's own setting"},
           "display": {"type": "integer", "description":
                       "Where a new screen stands: 1 is the touchscreen, 2 the television. Leave it out for every "
                       "display. A saved screen comes on the display it belongs to"}}, ["sentence"]),
    _tool("end_screen", "End the asked screen",
          "Take the screen that ask_screen brought off the displays, or stop its making, and show the home "
          "screens again."),
]
#: The tools and opening words for this tree's own catalogue (or the box's
#: merged one). A running server asks its dashboard instead (_tools_of).
TOOLS = tools_for(load_looks() or [])
INSTRUCTIONS = instructions_for(load_looks() or [])


def _looks_of(dashboard):
    looks = getattr(dashboard, "looks", None)
    found = looks() if callable(looks) else None
    return found if isinstance(found, list) else (load_looks() or [])


def _asks(dashboard):
    return getattr(dashboard, "asks", False) is True


def _tools_of(dashboard):
    return tools_for(_looks_of(dashboard), _asks(dashboard))
_TYPES = {"string": str, "object": dict, "integer": int}


def check_arguments(tool, arguments):
    """The faults of a call's arguments against the tool's own schema."""
    schema = tool["inputSchema"]
    faults = [f"{name} is required" for name in schema["required"] if name not in arguments]
    for name, value in arguments.items():
        spec = schema["properties"].get(name)
        if spec is None:
            faults.append(f"{name} is not an argument of {tool['name']}")
        elif not isinstance(value, _TYPES[spec["type"]]) or isinstance(value, bool):
            faults.append(f"{name} must be a {spec['type']}")
        elif "enum" in spec and value not in spec["enum"]:
            faults.append(f"{name} must be one of {spec['enum']}")
    return faults


# =============================================================================
# MCP
# =============================================================================

class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def answer(dashboard, message, by):
    """The JSON-RPC answer to one message, or None for a notification."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _rpc_error(None, -32600, "Not a JSON-RPC 2.0 message")
    if "id" not in message or "method" not in message:
        return None  # a notification, or an answer to a question never asked
    try:
        params = message.get("params") or {}
        if not isinstance(params, dict):
            raise RpcError(-32602, "params must be an object")
        result = _dispatch(dashboard, message["method"], params, by)
    except RpcError as e:
        return _rpc_error(message["id"], e.code, str(e))
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def _rpc_error(message_id, code, text):
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": text}}


def _dispatch(dashboard, method, params, by):
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {
            "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[-1],
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
            "instructions": instructions_for(_looks_of(dashboard), _asks(dashboard)),
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": _tools_of(dashboard)}
    if method == "tools/call":
        return _call_tool(dashboard, params, by)
    raise RpcError(-32601, f"Unknown method: {method}")


def _call_tool(dashboard, params, by):
    name = params.get("name")
    tool = ({tool["name"]: tool for tool in _tools_of(dashboard)}.get(name)
            if isinstance(name, str) else None)
    if not tool:
        raise RpcError(-32602, f"Unknown tool: {name}")
    arguments = params.get("arguments") or {}
    if not isinstance(arguments, dict):
        raise RpcError(-32602, "arguments must be an object")
    try:
        faults = check_arguments(tool, arguments)
        if faults:
            raise ToolError("; ".join(faults))
        text, failed = json.dumps(getattr(dashboard, name)(by, **arguments)), False
    except ToolError as e:
        text, failed = str(e), True
    except Exception as e:  # a fault of ours: the caller hears of it, the log has it
        log(f"{by}: {name} failed: {type(e).__name__}: {e}")
        text, failed = f"{name} failed inside the dashboard's MCP server", True
    return {"content": [{"type": "text", "text": text}], "isError": failed}


# =============================================================================
# HTTP
# =============================================================================

def parse_keys(raw):
    """{key: id} from "id:key, id:key"."""
    keys = {}
    for item in raw.split(","):
        key_id, _, key = item.strip().partition(":")
        if key_id and key:
            if len(key) < MIN_KEY_LENGTH:
                raise ValueError(f"the key of {key_id!r} is shorter than {MIN_KEY_LENGTH} characters")
            keys[key] = key_id
    return keys


def _no_constant(name):
    raise ValueError(f"{name} is not JSON")


class McpHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60  # a caller that stops mid-request does not hold its thread

    def log_message(self, format, *args):
        pass

    def _send(self, status, body=None, headers=()):
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        if data:
            self.send_header("Content-Type", "application/json")
        for name, value in headers:
            self.send_header(name, value)
        if status >= 400:
            # What was sent may not have been read: do not take it for the next request
            self.close_connection = True
            self.send_header("Connection", "close")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _refuse(self, status, body, headers=()):
        """An answer to a request whose body was not read. What of it still comes is read and
        dropped: hanging up on a caller that is still sending can cost it the answer."""
        self._send(status, body, headers)
        length = self.headers.get("Content-Length", "")
        left, until = min(int(length), DROP_BYTES) if length.isdecimal() else 0, time.monotonic() + DROP_SECONDS
        self.connection.settimeout(1)
        try:
            while left > 0 and time.monotonic() < until:
                dropped = len(self.rfile.read1(min(left, 64 * 1024)))
                left = left - dropped if dropped else 0
        except OSError:
            pass

    def _caller(self):
        """The id of the key this request carries, or None."""
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer":
            return None
        found = None
        for key, key_id in self.server.keys.items():
            # every key is compared, so the time taken does not say which matched
            if hmac.compare_digest(token.strip().encode(), key.encode()):
                found = key_id
        return found

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"status": "ok"})
        elif self.path == "/mcp":
            self._send(405, {"error": "no event stream here"}, [("Allow", "POST")])
        else:
            self._send(404, {"error": "Not found"})

    def do_DELETE(self):
        self._send(405, {"error": "no sessions here"}, [("Allow", "POST")])

    def do_POST(self):
        if self.path != "/mcp":
            self._refuse(404, {"error": "Not found"})
            return
        if self.headers.get("Origin"):
            self._refuse(403, {"error": "not for web pages"})
            return
        by = self._caller()
        if by is None:
            log(f"refused {self.client_address[0]}: no valid key")
            self._refuse(401, {"error": "unauthorized"},
                         [("WWW-Authenticate", 'Bearer realm="dashboard-mcp"')])
            return
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal():
            self._send(411, {"error": "Content-Length is required"})
            return
        if int(length) > MAX_BODY_BYTES:
            self._refuse(413, {"error": "too large"})
            return
        try:
            message = json.loads(self.rfile.read(int(length)), parse_constant=_no_constant)
        except (ValueError, RecursionError):
            self._send(400, _rpc_error(None, -32700, "Not JSON"))
            return
        reply = answer(self.server.dashboard, message, by)
        if reply is None:
            self._send(202)
        else:
            self._send(200, reply)


class McpServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, dashboard, keys):
        super().__init__(address, McpHandler)
        self.dashboard = dashboard
        self.keys = keys


def main():
    try:
        keys = parse_keys(os.environ.get("DASHBOARD_MCP_KEYS", ""))
    except ValueError as e:
        raise SystemExit(f"dashboard-mcp: {e}")
    if not keys:
        raise SystemExit("dashboard-mcp: DASHBOARD_MCP_KEYS has no id:key; refusing to start")
    config = load_config(os.environ.get("DASHBOARD_CONFIG_FILE", "/etc/dashboard/dashboard.conf"))
    host = os.environ.get("DASHBOARD_MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("DASHBOARD_MCP_PORT", "8770"))
    server = McpServer((host, port), Dashboard(config), keys)
    log(f"listening on {host}:{port} for {', '.join(sorted(keys.values()))}")
    server.serve_forever()


if __name__ == "__main__":
    main()
