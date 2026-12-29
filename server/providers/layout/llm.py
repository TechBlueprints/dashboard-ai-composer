"""
LLM layout provider — the LLM makes editorial choices; geometry is not its job.

The prompt gives the model the pane catalog (topics, screen-budget costs,
shapes, conflicts), which feeds have live data, and the ACTIVE ALERTS with
their descriptive text, then asks it to choose panes, weights, groups and
rotations per state. A deterministic packer on the client turns those
choices into rectangles, so the model never emits grid geometry.

Output is schema-validated (conflicts, budget, structure) with ONE repair
round; a second failure returns None and the chain falls through to the
static provider.

Config:
    [layout]
    llms = openwebui(model: my-model)     # LLMProviderChain purpose="layout"
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional

from .base import LayoutProvider
from .schema import CATALOGUE_LOOKS, validate_layout

_SYSTEM_PROMPT = """You are the editor of a wall-mounted kiosk dashboard. You decide WHICH information panes are shown, how important each is, what groups together, and what takes turns. You do NOT do geometry — a layout engine sizes and places whatever you choose.

You produce a layout/v2 JSON document:
- Top-level: schema ("layout/v2"), dashboard, formFactor, optional theme {"nightMode": "auto"|"on"|"off"}, states.
- "states" is an object of named states. A state with "when" ({"feed", "path", "equals"}) shows while that condition matches live data (first match wins) — use this for a driving state when motion data exists. States WITHOUT "when" take turns as a slideshow, each showing for its "dwellSeconds" (10-600); at least one is required.
- Each state has "slots": 1-8 entries, each EXACTLY ONE of:
    {"pane": "<name>", "weight": 1}                       one pane
    {"group": ["<name>", ...], "weight": 1}               2+ panes shown together as a composed unit
    {"rotation": {"dwellSeconds": 30, "members": [{"pane": "..."}, {"group": [...]}]}}
                                                          members take turns in one slot
- "weight" (0.1-10, default 1) is relative importance: heavier slots get more of the screen.

Hard rules (validated — violations come back to you as errors):
- SCREEN BUDGET: every pane costs between its size.min and size.max (fraction of the screen). Per state, the minimum costs of your slots must sum to <= 1.0. A pane slot costs its size.min; a group costs the SUM of its members' mins; a rotation costs the LARGEST member cost.
- CONFLICTS: a pane's conflictsWith lists panes whose content it already includes. Conflicting panes must never be visible at the same time — not in different slots of one state, not together in one group. They MAY be different members of the same rotation (they take turns).
  Common mistake to avoid: a composite pane (e.g. victron-power, welcome) already CONTAINS its conflictsWith panes — never place any of them in the same state with it. A "systems" state uses EITHER victron-power alone OR a group of the small victron-* panes, never both.
- Use only pane names from the catalog. Prefer panes whose feeds have data; never use panes marked NO DATA.

Editorial principles:
- The display is glanceable from across a room: fewer, larger panes beat many tiny ones. 2-4 slots per state is usually right.
- Panes with an ACTIVE ALERT deserve visibility: critical alerts must be directly visible (their own slot or a group, not buried in a rotation); warning alerts should be visible or early in a rotation.
- Group panes by topic coherence (the catalog's topic field): power gauges together, travel content together.
- Rotations are for secondary content that doesn't merit permanent space — rotate grouping sets, e.g. a systems group taking turns with a photo pane.
- Panes marked preference "always" belong in every non-driving state.

Respond with ONLY the JSON document — no prose, no markdown fences."""


class LLMLayoutProvider(LayoutProvider):
    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": (
            "Which panes suit the moment is a judgement it asks a model for; the "
            "answer is then checked by rule."
        ),
    }
    def __init__(self, config=None, secrets=None, llm=None,
                 static_provider=None, log_func=None):
        self._log = log_func or (lambda msg: print(msg, flush=True))
        self._static = static_provider
        self._secrets = secrets
        if llm is not None:
            self._llm = llm
        elif config is not None:
            from ..llm.base import LLMProviderChain
            self._llm = LLMProviderChain(config, secrets, purpose="layout")
        else:
            self._llm = None

    @property
    def name(self) -> str:
        return "llm-layout"

    def get_layout(self, dashboard: str, form_factor: str,
                   context: Optional[Dict] = None) -> Optional[Dict]:
        if not self._llm:
            return None
        if not self._endpoint_reachable():
            self._log("[layout] LLM endpoint unreachable, skipping generation")
            return None

        context = context or {}
        catalog = context.get("pane_catalog") or None
        looks = context.get("looks", CATALOGUE_LOOKS)
        feed_names = context.get("available_feeds") or None
        prompt = self._build_prompt(dashboard, form_factor, context)

        doc = self._complete_json(prompt)
        if doc is None:
            self._log("[layout] LLM returned no parseable JSON")
            return None

        ok, errors = validate_layout(doc, catalog=catalog, feed_names=feed_names, looks=looks)
        if ok:
            self._log(f"[layout] LLM layout for {dashboard}.{form_factor} valid")
            return doc

        # Repair rounds: failures usually shrink to a single remaining error
        # per round (observed: one leftover conflict pair), so two rounds
        # rescue most generations at the cost of rare extra LLM calls.
        for attempt in (1, 2):
            self._log(f"[layout] LLM layout invalid ({len(errors)} errors), "
                      f"repair attempt {attempt}")
            repair_prompt = (
                f"{prompt}\n\n"
                f"Your previous attempt:\n{json.dumps(doc)}\n\n"
                f"It failed validation with these errors:\n"
                + "\n".join(f"- {e}" for e in errors)
                + "\n\nProduce a corrected layout/v2 JSON document. "
                  "Respond with ONLY the JSON."
            )
            doc = self._complete_json(repair_prompt)
            if doc is None:
                return None
            ok, errors = validate_layout(doc, catalog=catalog,
                                         feed_names=feed_names, looks=looks)
            if ok:
                self._log(f"[layout] repaired LLM layout for "
                          f"{dashboard}.{form_factor} valid (round {attempt})")
                return doc
        self._log(f"[layout] repair failed ({'; '.join(errors[:5])}) — falling back")
        return None

    # ------------------------------------------------------------------ internal

    def _complete_json(self, prompt: str) -> Optional[Dict]:
        try:
            return self._llm.complete_json(
                prompt, system=_SYSTEM_PROMPT, web_search=False, timeout=600)
        except Exception as e:
            self._log(f"[layout] LLM error: {type(e).__name__}: {e}")
            return None

    def _build_prompt(self, dashboard: str, form_factor: str, context: Dict) -> str:
        catalog = context.get("pane_catalog", [])
        available = set(context.get("available_feeds", []))
        alerts = context.get("alerts", {})
        viewport = context.get("viewport") or {}

        pane_lines = []
        for pane in catalog:
            name = pane["name"]
            feeds = pane.get("feeds", [])
            has_data = (not feeds) or any(f in available for f in feeds)
            size = pane.get("size", {})
            parts = [
                f"topic: {pane.get('topic', '?')}",
                f"cost: {size.get('min', '?')}-{size.get('max', '?')}",
                f"shape: {pane.get('aspect', 'any')}",
            ]
            if pane.get("preference"):
                parts.append(f"preference: {pane['preference']}")
            if pane.get("conflictsWith"):
                parts.append(f"conflictsWith: {', '.join(pane['conflictsWith'])}")
            if not has_data:
                parts.append("NO DATA — do not use")
            pane_alerts = alerts.get(name) or []
            for alert in pane_alerts:
                parts.append(f"ACTIVE {alert.get('severity', 'warning').upper()} "
                             f"ALERT: {alert.get('message', '')}")
            pane_lines.append(f"- {name} ({'; '.join(parts)}): "
                              f"{pane.get('description', '')}")

        alert_summary = "none"
        alert_items = [
            f"{name}: [{a.get('severity', 'warning')}] {a.get('message', '')}"
            for name, pane_alerts in sorted(alerts.items())
            for a in pane_alerts
        ]
        if alert_items:
            alert_summary = "\n".join(f"  - {item}" for item in alert_items)

        example = ""
        if self._static:
            try:
                doc = self._static.get_layout(dashboard, form_factor, context)
                if doc:
                    example = ("\nThe current hand-written layout, as an example "
                               "of a valid document (improve on it for the "
                               "current situation, don't just echo it):\n"
                               + json.dumps(doc))
            except Exception:
                pass

        viewport_desc = ""
        if viewport.get("width"):
            viewport_desc = (f" The display is {viewport['width']}x"
                             f"{viewport['height']} pixels.")

        feeds_desc = ", ".join(sorted(available)) or "none"

        return (
            f"Choose the pane layout for the '{dashboard}' dashboard in "
            f"{form_factor} orientation.{viewport_desc}\n\n"
            f"Pane catalog:\n" + "\n".join(pane_lines) + "\n\n"
            f"Feeds usable in 'when' conditions (these exact names): {feeds_desc}\n"
            f"Active alerts right now:\n{alert_summary}\n"
            f"{example}\n\n"
            f"Produce the layout/v2 JSON document."
        )

    def _endpoint_reachable(self, timeout: int = 5) -> bool:
        """Cheap reachability probe so an offline RV doesn't burn a 2-minute
        LLM timeout before falling back to the static layout."""
        if not self._secrets:
            return True
        endpoint = self._secrets.get("openwebui.endpoint")
        if not endpoint:
            return True  # no OpenWebUI server named: nothing to probe
        parsed = urllib.parse.urlparse(endpoint)
        probe = f"{parsed.scheme}://{parsed.netloc}/"
        try:
            urllib.request.urlopen(
                urllib.request.Request(probe, method="HEAD"), timeout=timeout)
            return True
        except urllib.error.HTTPError:
            return True
        except Exception:
            return False
