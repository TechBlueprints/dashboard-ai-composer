#!/usr/bin/env python3
"""
Trial the Google Photos personal-library photo provider.

Prereqs (run on a Python 3.10+ host):
    pip install -r requirements-google-photos.txt

Auth: export a Netscape cookies.txt from a browser logged into Google Photos
(extension "Get cookies.txt LOCALLY"). One file can hold several accounts via
Google's account switcher — select each with its index (the N in
photos.google.com/u/N/).

Examples (run from the server/ directory):
    # End-to-end via the provider (geo-filtered around a POI):
    PYTHONPATH=. python3 scripts/trial_google_photos.py \
        --cookies ~/gp.cookies --accounts 0,1 \
        --query "Yellowstone" --lat 44.428 --lon -110.588 --radius 25

    # Raw dump of the first page to calibrate coordinate ordering / fields:
    PYTHONPATH=. python3 scripts/trial_google_photos.py \
        --cookies ~/gp.cookies --query "lake" --raw
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from providers.photo.google_photos.provider import (  # noqa: E402
    GooglePhotosProvider,
    _normalize_latlon,
)


def _check_backend() -> None:
    from providers.photo.google_photos import provider as gp

    if gp._GpwcClient is None:
        print("gpwc backend unavailable — cannot run a live trial.")
        print(f"  reason: {gp._GPWC_IMPORT_ERROR}")
        print(f"  python: {sys.version.split()[0]} (need 3.10+)")
        print("  install: pip install -r requirements-google-photos.txt")
        sys.exit(1)


def _raw_dump(cookies: str, account_index: int, query: str, limit: int) -> None:
    """Dump parsed search items straight from gpwc to inspect real fields."""
    from gpwc import Client, payloads

    client = Client(os.path.expanduser(cookies), log_level="ERROR", account_index=account_index)
    resp = payloads.GetSearchPage(query=query).execute(client)
    items = getattr(getattr(resp, "data", None), "items", None) or []
    print(f"Raw items for {query!r} on account {account_index}: {len(items)}")
    for i, it in enumerate(items[:limit], 1):
        geo = getattr(it, "geo_location", None)
        coords = getattr(geo, "coordinates", None) if geo else None
        norm = _normalize_latlon(coords)
        print(f"\n[{i}] media_key={getattr(it, 'media_key', None)}")
        print(f"    thumbnail_url={getattr(it, 'thumbnail_url', None)}")
        print(f"    res={getattr(it, 'res_width', '?')}x{getattr(it, 'res_height', '?')} "
              f"archived={getattr(it, 'is_archived', None)} "
              f"video={getattr(it, 'video_duration', None)}")
        print(f"    raw coords={coords}  place={getattr(geo, 'name', None) if geo else None}")
        print(f"    normalized (lat,lon)={norm}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Trial the Google Photos photo provider")
    parser.add_argument("--cookies", required=True, help="Path to Netscape cookies.txt")
    parser.add_argument("--accounts", default="0",
                        help="Comma-separated account indices in the cookies file (e.g. 0,1,2)")
    parser.add_argument("--query", default="landscape")
    parser.add_argument("--lat", type=float, default=None)
    parser.add_argument("--lon", type=float, default=None)
    parser.add_argument("--radius", type=float, default=25.0, help="Max km from --lat/--lon")
    parser.add_argument("--max-edge", type=int, default=1600)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--no-require-geo", action="store_true",
                        help="Keep results without GPS when lat/lon given")
    parser.add_argument("--raw", action="store_true",
                        help="Dump raw gpwc items (first account only) instead of provider output")
    args = parser.parse_args()

    _check_backend()

    if args.raw:
        first = int((args.accounts.split(",")[0] or "0").strip() or 0)
        _raw_dump(args.cookies, first, args.query, args.limit)
        return

    provider = GooglePhotosProvider(
        cookies_file=args.cookies,
        accounts=args.accounts,
        max_radius_km=args.radius,
        max_edge=args.max_edge,
        require_geo=not args.no_require_geo,
    )

    print(f"available={provider.available} configured={provider.configured} "
          f"specs={provider._specs}")
    if not provider.configured:
        print("Provider not configured — check the cookies path exists.")
        sys.exit(1)

    print(f"Query: {args.query!r}  near=({args.lat}, {args.lon})  radius={args.radius}km\n")

    urls = provider.search_multiple(args.query, lat=args.lat, lon=args.lon, limit=args.limit)
    if not urls:
        print("No results. Try --raw to inspect what search returns, a wider "
              "--radius, or --no-require-geo.")
        return
    for i, url in enumerate(urls, 1):
        print(f"[{i}] {url}")
    print(f"\nProvider.search() -> {provider.search(args.query, lat=args.lat, lon=args.lon)}")


if __name__ == "__main__":
    main()
