"""Shared Overpass API client with multi-mirror failover, rate limiting, and
retry/backoff."""

import hashlib
import json
import os
import random
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

# Public Overpass mirrors, unless the deployment names its own ([overpass] servers,
# use_servers()): each one asked is told the position the places are searched
# around. When one rate-limits (429) or errors, we fail over
# to the next mirror immediately; only after a full sweep of all mirrors fails
# do we back off and try the whole set again. This rides out any single
# instance's throttling instead of giving up. Ordered by reliability.
OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)


def use_servers(servers) -> None:
    """Ask these from now on, in this order. None named: the public ones stay."""
    global OVERPASS_ENDPOINTS
    named = tuple(address.strip() for address in (servers or "").split(",") if address.strip())
    if named:
        OVERPASS_ENDPOINTS = named


_lock = threading.Lock()
_last_call = 0.0
_MIN_INTERVAL = 1.0  # min seconds between calls (across all mirrors)

_MAX_ROUNDS = 3          # full sweeps of the mirror list before giving up
_BASE_BACKOFF = 3.0
_MAX_BACKOFF = 120.0
_RETRYABLE_HTTP = frozenset({429, 502, 503, 504})

# A mirror that just timed out sits out for a while: every re-try of a
# wedged mirror costs a full `timeout` (60s) stall mid-sweep, and instances
# tend to stay wedged for minutes, not seconds.
_MIRROR_COOLDOWN = 300.0

# The public Overpass instances rate-limit per client IP: with two queries
# in flight overpass-api.de already answered HTTP 429 (first parallel sweep,
# 2026-09-10), which costs a 60s timeout on the slow mirror. The POI
# pipeline sweeps categories in parallel, so serialize the Overpass leg —
# each query is ~5-10s when healthy, and the categories still overlap their
# LLM/geocoding phases with each other's Overpass waits.
_MAX_INFLIGHT = 1
_inflight = threading.BoundedSemaphore(_MAX_INFLIGHT)
_mirror_down_until: Dict[str, float] = {}


def _round_wait(round_idx: int, http_error: Optional[urllib.error.HTTPError] = None) -> float:
    """Seconds to wait after a full mirror sweep fails."""
    if http_error is not None:
        retry_after = http_error.headers.get("Retry-After")
        if retry_after:
            try:
                return min(_MAX_BACKOFF, float(retry_after))
            except ValueError:
                pass
    base = min(_MAX_BACKOFF, _BASE_BACKOFF * (2 ** round_idx))
    return base + random.uniform(0, 0.5 * base)


def _rate_limit_wait():
    with _lock:
        elapsed = time.time() - _last_call
        if elapsed < _MIN_INTERVAL:
            time.sleep(_MIN_INTERVAL - elapsed)


def _mark_called():
    global _last_call
    with _lock:
        _last_call = time.time()


def _is_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, urllib.error.URLError):
        return isinstance(exc.reason, TimeoutError)
    return False


def _is_retryable_error(exc: Exception) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in _RETRYABLE_HTTP
    if isinstance(exc, ValueError):
        # HTTP 200 with an HTML error page instead of JSON: the instance is
        # too busy or its database is down. Says nothing about the query.
        return True
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        return isinstance(reason, (TimeoutError, OSError))
    return isinstance(exc, OSError)


def _try_endpoint(endpoint, overpass_ql, timeout, user_agent):
    """One POST to one mirror. Returns parsed JSON on success; raises on error."""
    req = urllib.request.Request(
        endpoint,
        data=overpass_ql.encode("utf-8"),
        method="POST",
    )
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("User-Agent", user_agent)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


# ── Response cache ───────────────────────────────────────────────────────────
# A parked trailer re-runs the POI sweep every hour or so with byte-identical
# queries (same anchor, same radii), and the public mirrors are routinely at
# capacity (502/504, 60s timeouts): on 2026-11-17 a sweep spent ~15 of its 23
# minutes waiting on ~14 Overpass queries. OSM data changes over weeks, so a
# fresh answer is reused for CACHE_TTL; when every mirror fails, a stale
# answer (up to CACHE_STALE_MAX) beats none. Moving the anchor changes the
# query text, so a new place always queries live.
CACHE_DIR: Optional[str] = os.environ.get(
    "DASHBOARD_OVERPASS_CACHE", "/var/cache/dashboard/overpass")
CACHE_TTL = 7 * 24 * 3600.0
CACHE_STALE_MAX = 60 * 24 * 3600.0


def _cache_path(overpass_ql: str) -> Optional[str]:
    if not CACHE_DIR:
        return None
    key = hashlib.sha256(" ".join(overpass_ql.split()).encode()).hexdigest()[:32]
    return os.path.join(CACHE_DIR, f"{key}.json")


def _cache_read(path: Optional[str], max_age: float):
    """(data, age_seconds) for an entry no older than max_age, else (None, None)."""
    if not path:
        return None, None
    try:
        age = time.time() - os.path.getmtime(path)
        if age > max_age:
            return None, None
        with open(path) as f:
            return json.load(f), age
    except (OSError, ValueError):
        return None, None


def _cache_write(path: Optional[str], data: Dict[str, Any]) -> None:
    """Store a complete answer. An Overpass "remark" means the server gave up
    part-way (runtime error / timeout) — never cache a truncated result."""
    if not path or not isinstance(data, dict) or "elements" not in data \
            or data.get("remark"):
        return
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, path)
        # Opportunistic prune of entries too old to serve even as stale.
        cutoff = time.time() - CACHE_STALE_MAX
        for name in os.listdir(CACHE_DIR):
            full = os.path.join(CACHE_DIR, name)
            try:
                if os.path.getmtime(full) < cutoff:
                    os.remove(full)
            except OSError:
                pass
    except OSError as e:
        print(f"[overpass] cache write skipped: {e}", flush=True)


def query(
    overpass_ql: str,
    *,
    timeout: int = 60,
    user_agent: str = "AirstreamDashboard/1.0",
    log_prefix: str = "overpass",
    cache_ttl: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Answer an Overpass QL query from the disk cache or the mirrors.

    A cached answer younger than ``cache_ttl`` (default CACHE_TTL; 0 forces a
    live query) returns at once. Otherwise the mirrors are queried and the
    answer cached; if they all fail, a stale cached answer is returned
    instead of None.
    """
    ttl = CACHE_TTL if cache_ttl is None else cache_ttl
    path = _cache_path(overpass_ql)
    if ttl > 0:
        data, age = _cache_read(path, ttl)
        if data is not None:
            print(f"[{log_prefix}] cache HIT (age {age / 3600:.1f}h)", flush=True)
            return data

    result = _query_mirrors(overpass_ql, timeout=timeout,
                            user_agent=user_agent, log_prefix=log_prefix)
    if result is not None:
        _cache_write(path, result)
        return result

    data, age = _cache_read(path, CACHE_STALE_MAX)
    if data is not None:
        print(f"[{log_prefix}] mirrors failed — serving STALE cache "
              f"(age {age / 3600:.1f}h)", flush=True)
    return data


def _query_mirrors(
    overpass_ql: str,
    *,
    timeout: int = 60,
    user_agent: str = "AirstreamDashboard/1.0",
    log_prefix: str = "overpass",
) -> Optional[Dict[str, Any]]:
    """POST an Overpass QL query, failing over across mirrors.

    Within a round, each mirror is tried once; the first success returns. If
    every mirror fails with a retryable error, back off and start another
    round. Non-retryable errors on a mirror just skip to the next mirror.
    Returns parsed JSON, or None once all rounds are exhausted.
    """
    last_http_err: Optional[urllib.error.HTTPError] = None

    for round_idx in range(_MAX_ROUNDS):
        round_all_retryable = True

        # Skip mirrors in timeout cooldown — unless that would leave none.
        now = time.time()
        endpoints = [ep for ep in OVERPASS_ENDPOINTS
                     if _mirror_down_until.get(ep, 0) <= now]
        if not endpoints:
            endpoints = list(OVERPASS_ENDPOINTS)

        for endpoint in endpoints:
            _rate_limit_wait()
            t0 = time.time()
            host = endpoint.split("//", 1)[-1].split("/", 1)[0]
            try:
                with _inflight:
                    t0 = time.time()  # not the wait behind other queries
                    result = _try_endpoint(endpoint, overpass_ql, timeout, user_agent)
                _mark_called()
                return result
            except Exception as e:
                _mark_called()
                elapsed = time.time() - t0
                retryable = _is_retryable_error(e)
                code = getattr(e, "code", None)
                detail = f"HTTP {code}" if code else type(e).__name__
                if isinstance(e, urllib.error.HTTPError):
                    last_http_err = e
                cooled = ""
                if _is_timeout_error(e):
                    _mirror_down_until[endpoint] = time.time() + _MIRROR_COOLDOWN
                    cooled = f", benched {_MIRROR_COOLDOWN:.0f}s"
                print(
                    f"[{log_prefix}] {host}: {detail} in {elapsed:.1f}s "
                    f"({'retryable' if retryable else 'fatal'}{cooled})",
                    flush=True,
                )
                round_all_retryable = round_all_retryable and retryable
                continue

        # Every mirror failed this round. If nothing was retryable, stop.
        if not round_all_retryable or round_idx + 1 >= _MAX_ROUNDS:
            break
        wait = _round_wait(round_idx, last_http_err)
        print(
            f"[{log_prefix}] all mirrors failed round {round_idx + 1}/"
            f"{_MAX_ROUNDS}, backing off {wait:.1f}s",
            flush=True,
        )
        time.sleep(wait)

    print(f"[{log_prefix}] FAILED — all mirrors exhausted", flush=True)
    return None
