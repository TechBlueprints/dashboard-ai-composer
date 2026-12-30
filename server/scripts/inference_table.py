#!/usr/bin/env python3
"""Write docs/inference.json: whether each provider, feed and pane needs a model.

The labels themselves are on the parts (providers/inference.py says where).
This gathers them into one file a program can read, as the LCARS kit does for
its widgets (guide/inference.json there). tests/test_inference_labels.py fails
when the file is stale:

    cd server && python scripts/inference_table.py
"""

import importlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from providers import inference                      # noqa: E402
from providers.layout import catalog                 # noqa: E402
from providers.registry import ProviderRegistry      # noqa: E402
from spool.feeds import FEED_INFERENCE               # noqa: E402

OUTPUT = os.path.abspath(os.path.join(HERE, "..", "..", "docs", "inference.json"))

#: Parts with a label that the registry does not load by name
OUTSIDE_THE_REGISTRY = {
    "layout/llm": "providers.layout.llm.LLMLayoutProvider",
    "hardware/tv-cast": "providers.hardware.cast.CastMirror",
    "hardware/tv-input": "providers.hardware.cec.TvInput",
    "motion/motion-manager": "providers.motion.motion_manager.MotionManager",
    "message/board": "providers.screen_message.MessageBoard",
    "message/writer": "providers.message_writer.MessageWriter",
    "message/asked-screen": "providers.asked_screen.AskedScreens",
    "layout/custom-store": "providers.layout.custom.CustomLayoutStore",
    "geocoding/lodging": "providers.geocoding.lodging",
    "poi/photo-caption": "providers.poi.photo_caption",
}


def _part(path):
    try:
        return importlib.import_module(path)
    except ImportError:
        module_path, name = path.rsplit(".", 1)
        return getattr(importlib.import_module(module_path), name)


def gather():
    registry = ProviderRegistry()
    registry.load_defaults()
    providers = {}
    for kind, names in registry._classes.items():
        for name, path in names.items():
            providers[f"{kind}/{name}"] = inference.of(_part(path))
    for key, path in OUTSIDE_THE_REGISTRY.items():
        providers[key] = inference.of(_part(path))
    panes, _ = catalog.load_repo()
    return {
        "about": ("Whether a program can drive each provider, feed and pane by itself, "
                  "gathered by server/scripts/inference_table.py from the labels on the "
                  "parts. Do not edit."),
        "levels": inference.LEVELS,
        "providers": dict(sorted(providers.items())),
        "feeds": dict(sorted(FEED_INFERENCE.items())),
        "panes": {pane["name"]: inference.of(pane) for pane in panes},
    }


def render():
    return json.dumps(gather(), indent=1, ensure_ascii=False) + "\n"


def main():
    with open(OUTPUT, "w") as f:
        f.write(render())
    table = gather()
    for group in ("providers", "feeds", "panes"):
        counts = {}
        for label in table[group].values():
            counts[label["level"] if label else "MISSING"] = counts.get(label["level"] if label else "MISSING", 0) + 1
        print(group, counts)


if __name__ == "__main__":
    main()
