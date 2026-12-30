"""
Alert evaluation — descriptive, per-pane alerts derived from spooled data.

Alerts are TEXT, not booleans: the layout LLM reads the message to judge
importance ("Toilet tank 88% — needs dumping" outranks "AQI 62"). Each alert:

    {"message": "...", "severity": "info" | "warning" | "critical"}

evaluate_alerts() returns {pane_name: [alerts]} keyed by pane catalog names.
Spooled as the volatile `alerts` feed (content-hash versioning keeps the
manifest quiet unless the alert set changes); the layout policy regenerates
layouts when the alert hash changes so alerting panes get promoted.

Where a reading becomes one is the table of lines the screens draw by
(providers/lines.json, with a deployment's own under [lines]): serious is a
warning here, and a crisis is critical. The two steps before those are for the
screens only. A feed's card says how old a reading may be and still warn.
"""

from datetime import datetime
from typing import Dict, Iterator, List, Optional

from providers.cards import Cards
from providers.failures import say

#: What a level of the table is called here; a milder one is no alert
SEVERITY = {"serious": "warning", "crisis": "critical"}

#: What [alerts] could set until the lines moved into one table
_OLD_SETTINGS = ("battery_warning_soc", "battery_critical_soc", "waste_warning_level", "waste_critical_level",
                 "fresh_warning_level", "propane_warning_level", "freezer_warning_f", "fridge_warning_f",
                 "battery_compartment_warning_f")


def say_old_settings(config, log) -> None:
    """A line of [alerts] that no longer counts is said, not passed over."""
    left = [key for key in _OLD_SETTINGS if isinstance(config.get(f"alerts.{key}", None), str)]
    if left:
        log(f"[alerts] {', '.join(left)}: no longer read, the lines are under [lines] now (docs/CONFIGURATION.md)")


def _alert(message: str, severity: str = "warning") -> Dict:
    return {"message": message, "severity": severity}


def _c_to_f(c):
    return c * 9 / 5 + 32


def _too_old(cards: Cards, envelope: Dict, part: str = "") -> bool:
    """Whether the envelope's reading is so old that it warns of nothing, or that one part of it:
    where `source.parts` has the time of each part that got no answer, the others are new."""
    source = envelope.get("source") or {}
    read = source["parts"].get(part) if part and source.get("parts") else source.get("read")
    try:
        age = datetime.now().timestamp() - datetime.fromisoformat(read or envelope.get("updated")).timestamp()
    except (TypeError, ValueError):
        return False
    return age > cards.of(envelope["feed"]).gone_after * 60


def _with_figure(items, key: str) -> Iterator[Dict]:
    """The items whose figure is a number. One odd figure must not take the
    warnings of all the others with it."""
    for item in items or []:
        if isinstance(item, dict) and isinstance(item.get(key), (int, float)):
            yield item


def evaluate_alerts(store, cards: Optional[Cards] = None) -> Dict[str, List[Dict]]:
    """Evaluate all alert rules against the current spool. Never raises."""
    cards = cards or Cards()
    alerts: Dict[str, List[Dict]] = {}

    def add(pane, message, severity="warning"):
        alerts.setdefault(pane, []).append(_alert(message, severity))

    try:
        _victron_alerts(store, cards, add)
    except Exception as e:
        say("alerts: power and water", e, "the rest of these warnings are left out")
    try:
        _network_alerts(store, cards, add)
    except Exception as e:
        say("alerts: network", e, "the rest of these warnings are left out")
    try:
        _school_alerts(store, cards, add)
    except Exception as e:
        say("alerts: school", e, "the rest of these warnings are left out")

    return alerts


def _victron_alerts(store, cards, add):
    envelope = store.read("victron") or {}
    if (envelope.get("source") or {}).get("stand_in"):
        return  # a fixed copy from the configuration: no reading to act on
    if not envelope or _too_old(cards, envelope):
        return
    data = envelope.get("data") or {}

    def severity(path, value, item):
        return SEVERITY.get(cards.level("victron", path, value, item, data))

    # Batteries
    for battery in _with_figure(data.get("batteries"), "soc"):
        name = battery.get("name", "Battery")
        soc = battery["soc"]
        found = severity("batteries[].soc", soc, battery)
        if soc == 0:
            add("victron-battery",
                f"{name} reads 0% — possible sensor fault", "info")
        elif found:
            critically = "critically " if found == "critical" else ""
            add("victron-battery", f"{name} {critically}low at {soc}%", found)

    # Tanks: what each holds says which line it has
    propane = []
    for tank in _with_figure(data.get("tanks"), "level"):
        name = tank.get("name", "Tank")
        tank_type = (tank.get("type") or "").lower()
        level = tank["level"]
        found = severity("tanks[].level", level, tank)
        line = cards.line_of("victron", "tanks[].level", tank)
        if line == "propane":
            propane.append((level, found))
        elif found and line == "waste":
            now = found == "critical"
            if "black" in tank_type or "sewage" in tank_type:
                add("victron-water", f"{name} at {level}% — needs dumping {'now' if now else 'soon'}", found)
            else:
                add("victron-water", f"{name} at {level}%{' — nearly full' if now else ''}", found)
        elif found:
            add("victron-water", f"{'Fresh water' if 'fresh' in tank_type else name} down to {level}%", found)

    # One full tank is enough: only when every one is low is it a warning
    if propane and all(found for _, found in propane):
        level, found = max(propane, key=lambda one: one[0])
        add("victron-propane", f"All propane tanks are low, the fullest at {level}%", found)

    # Temperatures: what each sensor is called says which line it has
    for sensor in _with_figure(data.get("temperatures"), "temperature"):
        found = severity("temperatures[].temperature", sensor["temperature"], sensor)
        if found:
            line = cards.line_of("victron", "temperatures[].temperature", sensor)
            what = {"freezer": "Freezer", "fridge": "Fridge", "battery_bay": "Battery compartment"}.get(line, sensor["name"])
            add("victron-temps", f"{what} at {_c_to_f(sensor['temperature']):.0f}°F"
                                 f"{' — water freezes there' if line == 'inside_temp' else ''}", found)

    # Shore power: on_shore false while multiplus shows AC consumption
    multiplus = data.get("multiplus") or {}
    if multiplus and multiplus.get("on_shore") is False:
        add("victron-ac", "Not on shore power — running on inverter/battery",
            "info")


def _network_alerts(store, cards, add):
    envelope = store.read("peplink") or {}
    data = {} if not envelope or _too_old(cards, envelope) else envelope.get("data") or {}
    speedfusion = data.get("speedfusion") or {}
    status = speedfusion.get("status")
    # UNKNOWN: the router has no such link set up, or did not say
    if status and status not in ("CONNECTED", "UNKNOWN"):
        add("network-status", f"SpeedFusion VPN {status.lower()}")

    llm = store.data("llm-status") or {}
    if llm.get("state") and llm["state"] != "ok":
        add("network-status",
            f"{llm.get('detail') or 'AI offline'} — recommendations and "
            f"descriptions are limited")


def _school_alerts(store, cards, add):
    envelope = store.read("canvas") or {}

    def recent(part):
        return [] if not envelope or _too_old(cards, envelope, part) else (envelope.get("data") or {}).get(part) or []

    overdue = recent("overdue")
    found = SEVERITY.get(cards.level("canvas", "overdue", len(overdue)))
    if found:
        plural = "s" if len(overdue) != 1 else ""
        add("assignments",
            f"{len(overdue)} assignment{plural} overdue", found)

    for grade in _with_figure(recent("grades"), "current_score"):
        score = grade["current_score"]
        course = grade.get("course_name", "a course")
        found = SEVERITY.get(cards.level("canvas", "grades[].current_score", score, grade))
        if found:
            grave = "Failing grade" if found == "critical" else "Low grade"
            add("canvas-grades", f"{grave} in {course} ({score:.0f}%)", found)
