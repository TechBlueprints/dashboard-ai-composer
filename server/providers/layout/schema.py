"""
layout/v2 schema validation (stdlib only, matching the zero-dependency server).

v2 contract: the LLM (or a static file) makes EDITORIAL choices only — which
panes appear, how important they are, what groups together, what rotates.
All geometry is computed by the frontend packer from the pane catalog's size
constraints, so this validator checks facts, not grid arithmetic.

A layout document:

    {
      "schema": "layout/v2",
      "dashboard": "airstream",
      "formFactor": "landscape",
      "theme": {"nightMode": "auto"},              # optional; and for a look named
                                                   # "lcars" (catalog.py, "Looks"):
                                                   # "lcars": its colours, one of its themes;
                                                   # "lcarsUntil": their last day, YYYY-MM-DD;
                                                   # "lcarsMap": one of its "Map" setting's
                                                   # values; "look": the look that draws what
                                                   # covers a whole display (a message) where
                                                   # no state names one
      "states": {
        "driving": {                                # conditional state
          "when": {"feed": "motion", "path": "is_moving", "equals": true},
          "slots": [
            {"pane": "motion-speed", "weight": 2},
            {"pane": "map", "weight": 1},
            {"rotation": {"dwellSeconds": 30, "members": [
                {"group": ["victron-battery", "victron-water"]},
                {"pane": "weather-current"}
            ]}}
          ]
        },
        "overview": {"dwellSeconds": 45, "slots": [ ... ]}   # ring member
      }
    }

Slot content (exactly one of):
    pane      one pane name
    group     2+ pane names shown together, packed inside the slot
              (the LLM's own composed subpane)
    rotation  {dwellSeconds, members: [{pane}|{group}]} — members take turns

Rules enforced here:
    - conflicts: panes visible SIMULTANEOUSLY (different slots of one state,
      or within one group) must not be in each other's conflictsWith
      (symmetric even if declared one-sided). Rotation members are exempt —
      they take turns.
    - budget: each state's slot minimum costs must sum to <= 1.0 of the
      screen. pane cost = size.min; group cost = sum of member mins;
      rotation cost = max member cost.
    - states: first matching `when` wins; when-less states form the dwell
      ring (dwellSeconds required if more than one).
    - display: optional number of the display a state is for (default 1, the
      main one). The browser on a second display opens the app with
      ?display=2. Display 1 needs a state without `when`.
    - screen: optional name of a look: a whole-screen design that draws the
      state in place of its packed slots. The looks are in the catalogue
      (catalog.py, "Looks"); "lcars" is this tree's own. The slots stay in the
      document: they are what the state shows if the setting is removed, or
      if the page has no such look.
"""

from datetime import date
from typing import Dict, List, Optional, Tuple

from .catalog import load_looks

DWELL_MIN_SECONDS = 10
DWELL_MAX_SECONDS = 600
WEIGHT_MIN = 0.1
WEIGHT_MAX = 10
MAX_SLOTS = 8
BUDGET_EPSILON = 0.001
#: ``looks=CATALOGUE_LOOKS``: check a layout's looks against the catalogue's
#: (the box's merged file, or this tree's)
CATALOGUE_LOOKS = object()
NIGHT_MODES = ("auto", "on", "off")


def _theme_faults(theme, looks):
    """The faults of a theme. ``looks``: catalogue entries; without them (None)
    only what is every layout's own is checked."""
    faults = []
    if theme.get("nightMode") not in (None, *NIGHT_MODES):
        faults.append(f"theme.nightMode must be one of {list(NIGHT_MODES)}, got {theme.get('nightMode')!r}")
    if looks is None:
        return faults
    known = {"nightMode", "look"}
    names = sorted(look["name"] for look in looks)
    if theme.get("look") is not None and theme.get("look") not in names:
        faults.append(f"theme.look: must be one of {names}, got {theme.get('look')!r}")
    for look in looks:
        name = look["name"]
        themes = sorted(look.get("themes") or [])
        known |= {name, f"{name}Until", *(f"{name}{key}" for key in look.get("settings") or {})}
        if theme.get(name) is not None and theme.get(name) not in themes:
            faults.append(f"theme.{name}: must be one of {themes}, got {theme.get(name)!r}")
        for key, allowed in (look.get("settings") or {}).items():
            value = theme.get(f"{name}{key}")
            if value is not None and value not in allowed:
                faults.append(f"theme.{name}{key}: must be one of {sorted(allowed)}, "
                              f"got {value!r}")
        until = theme.get(f"{name}Until")
        if until is not None and not _is_day(until):
            faults.append(f"theme.{name}Until: must be a day as YYYY-MM-DD, got {until!r}")
    # A misspelt one would change nothing, and nobody would hear of it
    faults.extend(f"theme.{key}: no such setting, there are {sorted(known)}"
                  for key in theme if key not in known)
    return faults


def _is_day(value) -> bool:
    """True for a real calendar day written YYYY-MM-DD."""
    if not isinstance(value, str) or len(value) != 10:
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _catalog_maps(catalog):
    """(sizes {name: (min,max)}, conflicts {name: set}) from catalog entries.

    Conflicts are closed symmetrically: a one-sided declaration counts for
    both panes.
    """
    if not catalog:
        return None, None
    sizes = {}
    conflicts = {}
    for pane in catalog:
        name = pane.get("name")
        if not name:
            continue
        size = pane.get("size") or {}
        sizes[name] = (size.get("min", 0.0), size.get("max", 1.0))
        conflicts.setdefault(name, set()).update(pane.get("conflictsWith") or [])
    for name, others in list(conflicts.items()):
        for other in others:
            conflicts.setdefault(other, set()).add(name)
    return sizes, conflicts


def validate_layout(doc, catalog: Optional[List[Dict]] = None,
                    feed_names: Optional[List[str]] = None,
                    looks=CATALOGUE_LOOKS) -> Tuple[bool, List[str]]:
    """Validate a layout/v2 document. Returns (ok, errors).

    catalog: pane catalog entries (name/size/conflictsWith); None skips
    pane-name, conflict and budget checks. feed_names: known feeds for
    `when` conditions; None skips that check. looks: the looks' catalogue
    entries; left out, the catalogue's own are read; None (also what a
    catalogue without looks gives) skips the check of look names, themes
    and settings.
    """
    if looks is CATALOGUE_LOOKS:
        looks = load_looks()
    errors: List[str] = []
    err = errors.append

    if not isinstance(doc, dict):
        return False, ["document is not a JSON object"]

    if doc.get("schema") != "layout/v2":
        err(f"schema must be 'layout/v2', got {doc.get('schema')!r}")

    for key in ("dashboard", "formFactor"):
        if not isinstance(doc.get(key), str) or not doc.get(key):
            err(f"'{key}' must be a non-empty string")

    theme = doc.get("theme")
    if theme is not None and not isinstance(theme, dict):
        err("'theme' must be an object")
    elif theme is not None:
        errors.extend(_theme_faults(theme, looks))
    screens = None if looks is None else sorted(look["name"] for look in looks)

    states = doc.get("states")
    if not isinstance(states, dict) or not states:
        err("'states' must be a non-empty object")
        return False, errors

    sizes, conflicts = _catalog_maps(catalog)

    unconditional = []
    for state_name, state in states.items():
        prefix = f"states.{state_name}"
        if not isinstance(state, dict):
            err(f"{prefix}: must be an object")
            continue

        display = state.get("display", 1)
        if isinstance(display, bool) or not isinstance(display, int) or display < 1:
            err(f"{prefix}.display: must be a whole number from 1, got {display!r}")

        screen = state.get("screen")
        if screen is not None and (not isinstance(screen, str) or not screen):
            err(f"{prefix}.screen: must be the name of a look, got {screen!r}")
        elif screen is not None and screens is not None and screen not in screens:
            err(f"{prefix}.screen: must be one of {screens}, got {screen!r}")

        when = state.get("when")
        if when is None:
            unconditional.append((state_name, state))
        else:
            _validate_when(when, prefix, feed_names, err)

        dwell = state.get("dwellSeconds")
        if dwell is not None:
            _validate_dwell(dwell, f"{prefix}.dwellSeconds", err)

        _validate_state_slots(state.get("slots"), prefix, sizes, conflicts, err)

    if not any(state.get("display", 1) == 1 for _, state in unconditional):
        err("at least one state without 'when' is required (the fallback)")
    elif len(unconditional) > 1:
        for state_name, state in unconditional:
            if state.get("dwellSeconds") is None:
                err(f"states.{state_name}: dwellSeconds required when multiple "
                    f"unconditional states form a rotation ring")

    return (len(errors) == 0), errors


# ---------------------------------------------------------------------------

def _validate_state_slots(slots, prefix, sizes, conflicts, err):
    if not isinstance(slots, list) or not slots:
        err(f"{prefix}.slots: must be a non-empty array")
        return
    if len(slots) > MAX_SLOTS:
        err(f"{prefix}.slots: at most {MAX_SLOTS} slots, got {len(slots)}")

    # Panes visible simultaneously in this state: each entry is
    # (pane, "slot i" context). Rotation members are NOT simultaneous with
    # each other, but a group's members are.
    visible: List[Tuple[str, str]] = []
    budget = 0.0

    for i, slot in enumerate(slots):
        sp = f"{prefix}.slots[{i}]"
        if not isinstance(slot, dict):
            err(f"{sp}: must be an object")
            continue

        weight = slot.get("weight")
        if weight is not None:
            if not isinstance(weight, (int, float)):
                err(f"{sp}.weight: must be a number")
            elif not (WEIGHT_MIN <= weight <= WEIGHT_MAX):
                err(f"{sp}.weight: must be between {WEIGHT_MIN} and "
                    f"{WEIGHT_MAX}, got {weight}")

        direction = slot.get("direction")
        if direction is not None and direction not in ("column", "row"):
            err(f"{sp}.direction: must be 'column' or 'row', got {direction!r}")

        kinds = [k for k in ("pane", "group", "rotation") if k in slot]
        if len(kinds) != 1:
            err(f"{sp}: exactly one of 'pane', 'group' or 'rotation' is "
                f"required, got {kinds or 'none'}")
            continue

        kind = kinds[0]
        if kind == "pane":
            cost = _validate_pane(slot["pane"], sp, sizes, err)
            budget += cost
            if isinstance(slot["pane"], str):
                visible.append((slot["pane"], sp))
        elif kind == "group":
            cost, members = _validate_group(slot["group"], sp, sizes, err)
            budget += cost
            visible.extend((m, sp) for m in members)
        else:
            cost, sim_members = _validate_rotation(slot["rotation"], sp, sizes,
                                                   conflicts, err)
            budget += cost
            # Rotation members take turns, so they don't conflict with each
            # other — but each must not conflict with panes in OTHER slots.
            # The ".rotation" context tag exempts same-rotation pairs in
            # _validate_conflicts.
            visible.extend((m, f"{sp}.rotation") for m in sim_members)

    if sizes is not None and budget > 1.0 + BUDGET_EPSILON:
        err(f"{prefix}: over budget — slot minimum sizes sum to "
            f"{budget:.2f} of the screen (must be <= 1.0)")

    _validate_conflicts(visible, prefix, conflicts, err)


def _validate_pane(pane, prefix, sizes, err) -> float:
    if not isinstance(pane, str) or not pane:
        err(f"{prefix}: pane name must be a non-empty string")
        return 0.0
    if sizes is not None and pane not in sizes:
        err(f"{prefix}: unknown pane {pane!r}")
        return 0.0
    return sizes[pane][0] if sizes else 0.0


def _validate_group(group, prefix, sizes, err):
    """Returns (min cost, member names).

    Members are pane names, or {"pane": name, "weight": n} for explicit
    space distribution inside the group.
    """
    if not isinstance(group, list) or len(group) < 2:
        err(f"{prefix}.group: must be an array of 2+ pane names")
        return 0.0, []
    cost = 0.0
    members = []
    for j, member in enumerate(group):
        mp = f"{prefix}.group[{j}]"
        if isinstance(member, dict):
            pane = member.get("pane")
            weight = member.get("weight")
            if weight is not None and (
                    not isinstance(weight, (int, float))
                    or not (WEIGHT_MIN <= weight <= WEIGHT_MAX)):
                err(f"{mp}.weight: must be a number between "
                    f"{WEIGHT_MIN} and {WEIGHT_MAX}")
        else:
            pane = member
        cost += _validate_pane(pane, mp, sizes, err)
        if isinstance(pane, str):
            members.append(pane)
    return cost, members


def _validate_rotation(rotation, prefix, sizes, conflicts, err):
    """Returns (min cost = max member cost, all member panes)."""
    if not isinstance(rotation, dict):
        err(f"{prefix}.rotation: must be an object")
        return 0.0, []
    _validate_dwell(rotation.get("dwellSeconds"),
                    f"{prefix}.rotation.dwellSeconds", err)
    members = rotation.get("members")
    if not isinstance(members, list) or len(members) < 2:
        err(f"{prefix}.rotation.members: must be an array of 2+ members "
            f"(each {{'pane': ...}} or {{'group': [...]}})")
        return 0.0, []

    max_cost = 0.0
    all_panes = []
    for j, member in enumerate(members):
        mp = f"{prefix}.rotation.members[{j}]"
        if not isinstance(member, dict):
            err(f"{mp}: must be an object with 'pane' or 'group'")
            continue
        kinds = [k for k in ("pane", "group") if k in member]
        if len(kinds) != 1:
            err(f"{mp}: exactly one of 'pane' or 'group' is required")
            continue
        if kinds[0] == "pane":
            cost = _validate_pane(member["pane"], mp, sizes, err)
            if isinstance(member["pane"], str):
                all_panes.append(member["pane"])
        else:
            cost, group_members = _validate_group(member["group"], mp, sizes, err)
            all_panes.extend(group_members)
            # Group members show together — conflicts apply within the group
            _validate_conflicts(
                [(m, f"{mp}:{k}") for k, m in enumerate(group_members)],
                mp, conflicts, err)
        max_cost = max(max_cost, cost)

    return max_cost, all_panes


def _validate_conflicts(visible, prefix, conflicts, err):
    """visible: [(pane, context)] — panes tagged with the same rotation-slot
    context are exempt from mutual conflicts (they take turns)."""
    if conflicts is None:
        return
    reported = set()
    for i in range(len(visible)):
        for j in range(i + 1, len(visible)):
            a, ctx_a = visible[i]
            b, ctx_b = visible[j]
            if a == b:
                continue
            # Same rotation slot: members alternate, no conflict...
            # unless they're in the same group (tagged with :k suffix, checked
            # separately in _validate_rotation).
            if ctx_a == ctx_b and ".rotation" not in ctx_a:
                pass  # same group/slot — simultaneous, check applies
            elif ctx_a == ctx_b:
                continue
            pair = tuple(sorted((a, b)))
            if pair in reported:
                continue
            if b in conflicts.get(a, ()):  # symmetric closure already applied
                reported.add(pair)
                err(f"{prefix}: {a!r} and {b!r} are visible simultaneously "
                    f"but conflict (one already shows the other's content)")


def _validate_when(when, prefix, feed_names, err):
    if not isinstance(when, dict):
        err(f"{prefix}.when: must be an object")
        return
    feed = when.get("feed")
    if not isinstance(feed, str) or not feed:
        err(f"{prefix}.when.feed: must be a non-empty string")
    elif feed_names is not None and feed not in feed_names:
        err(f"{prefix}.when.feed: unknown feed {feed!r}")
    if not isinstance(when.get("path"), str) or not when.get("path"):
        err(f"{prefix}.when.path: must be a non-empty string")
    if "equals" not in when:
        err(f"{prefix}.when.equals: required")


def _validate_dwell(dwell, prefix, err):
    if not isinstance(dwell, (int, float)):
        err(f"{prefix}: must be a number")
    elif not (DWELL_MIN_SECONDS <= dwell <= DWELL_MAX_SECONDS):
        err(f"{prefix}: must be between {DWELL_MIN_SECONDS} and "
            f"{DWELL_MAX_SECONDS} seconds, got {dwell}")
