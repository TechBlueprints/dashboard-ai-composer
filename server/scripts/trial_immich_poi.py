#!/usr/bin/env python3
"""
Trial the Immich personal-photo POI provider.

Reads immich.endpoint / immich.token from the deployment's
config/common/secrets.conf (the folder DASHBOARD_DEPLOYMENT names, as for
deploy.sh; else deployment/ beside this repository's files), or pass
--endpoint/--token. It runs the people + landscape searches around a location, and
prints the resulting memory POIs with coordinates, distance, and the proxy
photo_url the dashboard would render.

Run from the server directory:
    PYTHONPATH=. python3 scripts/trial_immich_poi.py --lat 44.46 --lon -110.83   # Old Faithful
    PYTHONPATH=. python3 scripts/trial_immich_poi.py --lat .. --lon .. --radius 25 --limit 10
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from providers.poi.immich import ImmichPOIProvider  # noqa: E402
from providers.secrets import (  # noqa: E402
    ChainedSecretsProvider, ConfFileSecretsProvider, EnvSecretsProvider,
)

_DEPLOYMENT = os.environ.get("DASHBOARD_DEPLOYMENT") or os.path.join(
    os.path.dirname(__file__), "..", "..", "deployment")
LOCAL_SECRETS = os.path.abspath(os.path.join(_DEPLOYMENT, "config", "common", "secrets.conf"))


def _secrets():
    chain = [EnvSecretsProvider()]
    if os.path.isfile(LOCAL_SECRETS):
        chain.append(ConfFileSecretsProvider(LOCAL_SECRETS))
    return ChainedSecretsProvider(chain)


def main() -> None:
    ap = argparse.ArgumentParser(description="Trial the Immich POI provider")
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--radius", type=float, default=40.0, help="Max km from lat/lon")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--state", default=None,
                    help="Scope search to this state (Immich's value, e.g. 'Vermont')")
    ap.add_argument("--endpoint", default=None)
    ap.add_argument("--token", default=None)
    args = ap.parse_args()

    secrets = _secrets()
    endpoint = args.endpoint or secrets.get("immich.endpoint")
    token = args.token or secrets.get("immich.token")

    provider = ImmichPOIProvider(endpoint=endpoint, api_key=token, max_radius_km=args.radius)
    print(f"endpoint={provider.endpoint!r} configured={provider.configured}")
    if not provider.configured:
        print("Set immich.endpoint + immich.token in secrets.conf or pass --endpoint/--token.")
        sys.exit(1)

    pois = provider.search(args.lat, args.lon, "memory",
                           radius_meters=int(args.radius * 1609.34),
                           limit=args.limit, state=args.state)
    print(f"Found {len(pois)} memory POIs within {args.radius} km of "
          f"({args.lat}, {args.lon}):\n")
    for i, p in enumerate(pois, 1):
        print(f"[{i}] {p['name']}")
        print(f"    ({p['lat']:.5f}, {p['lon']:.5f})  {p['distance_miles']:.1f} mi")
        print(f"    photo_url={p['photo_url']}")


if __name__ == "__main__":
    main()
