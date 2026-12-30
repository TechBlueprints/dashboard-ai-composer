#!/usr/bin/env python3
"""Write frontend/src/lcars/sample-cards.json: the cards that go with the page's
sample feeds (frontend/src/lcars/sample.ts), as the server sends them.

tests/test_feed_cards.py fails when the file is out of date:

    cd server && python scripts/sample_cards.py
"""

import json
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))

from providers.cards import Cards                    # noqa: E402

OUTPUT = SERVER.parent / "frontend/src/lcars/sample-cards.json"

#: The sample's weather is a station's
SAMPLES = {"victron": {}, "weather": {"source": "tempest-station"}}


def render():
    cards = Cards()
    return json.dumps({feed: cards.sent(feed, data) for feed, data in SAMPLES.items()},
                      ensure_ascii=False, indent=1) + "\n"


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
