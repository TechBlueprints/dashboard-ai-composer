"""
Alert evaluation — descriptive, per-pane alerts derived from spooled data.

Alerts are TEXT, not booleans: the layout LLM reads the message to judge
importance ("Toilet tank 88% — needs dumping" outranks "AQI 62"). Each alert:

    {"message": "...", "severity": "info" | "warning" | "critical"}

evaluate_alerts() returns {pane_name: [alerts]} keyed by pane catalog names.
Spooled as the volatile `alerts` feed (content-hash versioning keeps the
manifest quiet unless the alert set changes); the layout policy regenerates
layouts when the alert hash changes so alerting panes get promoted.

Thresholds are config-overridable:

    [alerts]
    battery_warning_soc = 20
    battery_critical_soc = 10
    waste_warning_level = 80
    waste_critical_level = 90
    fresh_warning_level = 15
    propane_warning_level = 10
    freezer_warning_f = 20
    fridge_warning_f = 45
    battery_compartment_warning_f = 100
"""

from datetime import datetime
from typing import Dict, Iterator, List

from providers.failures import say

#: A reading older than this says nothing of now, and warns of nothing
OLD_AFTER_SECONDS = 24 * 3600


def _alert(message: str, severity: str = "warning") -> Dict:
    return {"message": message, "severity": severity}


def _c_to_f(c):
    return c * 9 / 5 + 32


def _too_old(envelope: Dict, part: str = "") -> bool:
    """Whether the envelope's reading is more than a day old, or that one part of it:
    where `source.parts` has the time of each part that got no answer, the others are new."""
    source = envelope.get("source") or {}
    read = source["parts"].get(part) if part and source.get("parts") else source.get("read")
    try:
        age = datetime.now().timestamp() - datetime.fromisoformat(read or envelope.get("updated")).timestamp()
    except (TypeError, ValueError):
        return False
    return age > OLD_AFTER_SECONDS


def _with_figure(items, key: str) -> Iterator[Dict]:
    """The items whose figure is a number. One odd figure must not take the
    warnings of all the others with it."""
    for item in items or []:
        if isinstance(item, dict) and isinstance(item.get(key), (int, float)):
            yield item


def evaluate_alerts(store, config=None) -> Dict[str, List[Dict]]:
    """Evaluate all alert rules against the current spool. Never raises."""
    def cfg(key, default):
        try:
            return config.get_float(f"alerts.{key}", default) if config else default
        except Exception:
            return default

    alerts: Dict[str, List[Dict]] = {}

    def add(pane, message, severity="warning"):
        alerts.setdefault(pane, []).append(_alert(message, severity))

    try:
        _victron_alerts(store, cfg, add)
    except Exception as e:
        say("alerts: power and water", e, "the rest of these warnings are left out")
    try:
        _network_alerts(store, add)
    except Exception as e:
        say("alerts: network", e, "the rest of these warnings are left out")
    try:
        _school_alerts(store, add)
    except Exception as e:
        say("alerts: school", e, "the rest of these warnings are left out")

    return alerts


def _victron_alerts(store, cfg, add):
    envelope = store.read("victron") or {}
    if (envelope.get("source") or {}).get("stand_in"):
        return  # a fixed copy from the configuration: no reading to act on
    if _too_old(envelope):
        return
    data = envelope.get("data") or {}

    # Batteries
    warn_soc = cfg("battery_warning_soc", 20)
    crit_soc = cfg("battery_critical_soc", 10)
    for battery in _with_figure(data.get("batteries"), "soc"):
        name = battery.get("name", "Battery")
        soc = battery["soc"]
        if soc == 0:
            add("victron-battery",
                f"{name} reads 0% — possible sensor fault", "info")
        elif soc < crit_soc:
            add("victron-battery", f"{name} critically low at {soc}%", "critical")
        elif soc < warn_soc:
            add("victron-battery", f"{name} low at {soc}%")

    # Tanks: split water vs propane by type string
    waste_warn = cfg("waste_warning_level", 80)
    waste_crit = cfg("waste_critical_level", 90)
    fresh_warn = cfg("fresh_warning_level", 15)
    propane_warn = cfg("propane_warning_level", 10)

    propane_levels = []
    for tank in _with_figure(data.get("tanks"), "level"):
        name = tank.get("name", "Tank")
        tank_type = (tank.get("type") or "").lower()
        level = tank["level"]
        if "black" in tank_type or "sewage" in tank_type:
            if level >= waste_crit:
                add("victron-water",
                    f"{name} at {level}% — needs dumping now", "critical")
            elif level >= waste_warn:
                add("victron-water", f"{name} at {level}% — needs dumping soon")
        elif "waste" in tank_type or "grey" in tank_type or "gray" in tank_type:
            if level >= waste_crit:
                add("victron-water", f"{name} at {level}% — nearly full", "critical")
            elif level >= waste_warn:
                add("victron-water", f"{name} at {level}%")
        elif "fresh" in tank_type:
            if level <= fresh_warn:
                add("victron-water", f"Fresh water down to {level}%")
        elif "fuel" in tank_type or "lpg" in tank_type or "propane" in tank_type:
            propane_levels.append(level)

    if propane_levels and all(l <= propane_warn for l in propane_levels):
        add("victron-propane",
            f"All propane tanks at or below {propane_warn}%")

    # Temperatures (feed values are °C)
    freezer_warn = cfg("freezer_warning_f", 20)
    fridge_warn = cfg("fridge_warning_f", 45)
    compartment_warn = cfg("battery_compartment_warning_f", 100)
    for sensor in _with_figure(data.get("temperatures"), "temperature"):
        name = (sensor.get("name") or "").lower()
        temp_f = _c_to_f(sensor["temperature"])
        if "freezer" in name and temp_f > freezer_warn:
            add("victron-temps", f"Freezer at {temp_f:.0f}°F")
        elif "fridge" in name and temp_f > fridge_warn:
            add("victron-temps", f"Fridge at {temp_f:.0f}°F")
        elif "battery" in name and temp_f > compartment_warn:
            add("victron-temps", f"Battery compartment at {temp_f:.0f}°F")

    # Shore power: on_shore false while multiplus shows AC consumption
    multiplus = data.get("multiplus") or {}
    if multiplus and multiplus.get("on_shore") is False:
        add("victron-ac", "Not on shore power — running on inverter/battery",
            "info")


def _network_alerts(store, add):
    envelope = store.read("peplink") or {}
    data = {} if _too_old(envelope) else envelope.get("data") or {}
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


def _school_alerts(store, add):
    envelope = store.read("canvas") or {}

    def recent(part):
        return [] if _too_old(envelope, part) else (envelope.get("data") or {}).get(part) or []

    overdue = recent("overdue")
    if overdue:
        plural = "s" if len(overdue) != 1 else ""
        severity = "critical" if len(overdue) >= 3 else "warning"
        add("assignments",
            f"{len(overdue)} assignment{plural} overdue", severity)

    for grade in _with_figure(recent("grades"), "current_score"):
        score = grade["current_score"]
        course = grade.get("course_name", "a course")
        if score < 60:
            add("canvas-grades", f"Failing grade in {course} ({score:.0f}%)",
                "critical")
        elif score < 70:
            add("canvas-grades", f"D grade in {course} ({score:.0f}%)")
