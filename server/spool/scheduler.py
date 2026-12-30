"""
Spool scheduler — the background loop that keeps feeds fresh.

One daemon thread ticks every few seconds, checks each feed's RefreshPolicy
against its spool envelope, and dispatches due fetches to a small worker pool
(so a slow LLM sweep can't block victron polling). Feeds sharing a
serialize_group never run concurrently — the location sweep (activities,
photos, nearby-place) stays serialized exactly like the old
refresh_location_data lock.

Failure handling:
    - fetch raises or returns None  -> last-good envelope kept, retry after
                                       a short backoff (stale-on-error for free)
    - fetch raises NothingFound     -> the same, after the time that it names
    - network gate blocked          -> retry after a longer backoff (this
                                       replaces the old 300s retry loop);
                                       "internet"-gated feeds need general
                                       internet only, "llm"-gated feeds need
                                       the LLM endpoint
    - envelope spooled degraded     -> a sweep that ran without the LLM marks
                                       its envelope (source.degraded); once the
                                       LLM endpoint is reachable again the feed
                                       is re-fetched to backfill enrichment
    - the scheduler writes a heartbeat feed so a silently-dead scheduler is
      visible in the manifest
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

from .feeds import FeedContext, FeedSpec, NothingFound
from .store import SpoolStore

FAILURE_BACKOFF_SECONDS = 60
NETWORK_GATE_BACKOFF_SECONDS = 300
HEARTBEAT_INTERVAL_SECONDS = 60


class SpoolScheduler:
    def __init__(
        self,
        store: SpoolStore,
        feeds: List[FeedSpec],
        ctx: FeedContext,
        tick_seconds: float = 5.0,
        max_workers: int = 3,
    ):
        self._store = store
        self._feeds = {spec.name: spec for spec in feeds}
        self._ctx = ctx
        self._log = ctx.log
        self._tick = tick_seconds

        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="spool")
        self._lock = threading.Lock()
        self._inflight = set()            # feed names currently fetching
        self._groups_inflight = set()     # serialize_groups currently fetching
        self._not_before: Dict[str, float] = {}   # feed -> earliest next attempt
        self._forced = set()              # feeds with a pending forced trigger
        self._owed = set()                # forced, and the network was away then
        self._triggered = set()           # feeds with a pending plain trigger
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._last_heartbeat = 0.0

    # ------------------------------------------------------------------ public

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="spool-scheduler")
        self._thread.start()
        self._log(f"[spool] scheduler started "
                  f"({len(self._feeds)} feeds, tick {self._tick}s)")

    def stop(self):
        self._running = False

    def trigger(self, feed_name: str, force: bool = False) -> bool:
        """Request a fetch for a feed.

        force=True bypasses the refresh policy and any backoff (manual
        refresh, significant move). force=False just asks the policy to be
        evaluated now — rate limits still apply (motion stopped).
        """
        if feed_name not in self._feeds:
            return False
        with self._lock:
            if force:
                self._forced.add(feed_name)
                self._not_before.pop(feed_name, None)
            else:
                self._triggered.add(feed_name)
        return True

    def feed_names(self):
        return sorted(self._feeds.keys())

    # ------------------------------------------------------------------- loop

    def _loop(self):
        while self._running:
            try:
                self._check_all()
                self._heartbeat()
            except Exception as e:
                self._log(f"[spool] scheduler tick error: {type(e).__name__}: {e}")
            time.sleep(self._tick)

    def _check_all(self):
        now = time.time()
        for name, spec in self._feeds.items():
            with self._lock:
                if name in self._inflight:
                    continue
                if (spec.serialize_group
                        and spec.serialize_group in self._groups_inflight):
                    continue

                forced = name in self._forced
                triggered = name in self._triggered
                if not forced and now < self._not_before.get(name, 0):
                    continue
                forced = forced or name in self._owed

            if not forced:
                envelope = self._store.read(name)
                try:
                    due = spec.policy.needs_refresh(envelope)
                except Exception as e:
                    self._log(f"[spool] {name}: refresh policy failed, "
                              f"next try in {FAILURE_BACKOFF_SECONDS}s: {type(e).__name__}: {e}")
                    with self._lock:
                        self._not_before[name] = now + FAILURE_BACKOFF_SECONDS
                    continue
                if triggered:
                    with self._lock:
                        self._triggered.discard(name)
                if not due and self._degraded_upgrade_due(name, envelope):
                    due = True
                if not due:
                    continue

            with self._lock:
                self._forced.discard(name)
                self._owed.discard(name)
                self._triggered.discard(name)
                self._inflight.add(name)
                if spec.serialize_group:
                    self._groups_inflight.add(spec.serialize_group)

            self._executor.submit(self._run_fetch, spec, forced)

    def _degraded_upgrade_due(self, name: str, envelope) -> bool:
        """A feed spooled without the LLM (source.degraded) is due again as
        soon as the LLM endpoint answers, so enrichment backfills without
        waiting out the refresh policy. llm_ready() caches its probe, so this
        is cheap enough for the tick loop."""
        source = (envelope or {}).get("source") or {}
        if source.get("degraded") != "llm":
            return False
        if not self._ctx.llm_ready(timeout=3):
            return False
        self._log(f"[spool] {name}: LLM reachable again — "
                  f"re-fetching degraded envelope")
        return True

    def _gate_ready(self, spec: FeedSpec) -> bool:
        if spec.network_gate == "internet":
            return self._ctx.internet_ready()
        if spec.network_gate == "llm":
            return self._ctx.llm_ready()
        return True

    @staticmethod
    def _failure_backoff(spec) -> float:
        """Seconds to wait after a failed fetch (per-feed override or 60s)."""
        return getattr(spec, "failure_backoff", None) or FAILURE_BACKOFF_SECONDS

    def _run_fetch(self, spec: FeedSpec, forced: bool):
        name = spec.name
        try:
            if not self._gate_ready(spec):
                self._log(f"[spool] {name}: network gate blocked "
                          f"({spec.network_gate}), "
                          f"retry in {NETWORK_GATE_BACKOFF_SECONDS}s")
                with self._lock:
                    self._not_before[name] = (
                        time.time() + NETWORK_GATE_BACKOFF_SECONDS)
                    if forced:
                        self._owed.add(name)
                return

            result = spec.fetch()

            if result is None:
                # Failure or intentional skip: keep last-good envelope,
                # back off before retrying.
                with self._lock:
                    self._not_before[name] = (
                        time.time() + self._failure_backoff(spec))
                return

            if isinstance(result, tuple):
                data, source = result
            else:
                data, source = result, None
            if source is not None and not isinstance(source, dict):
                source = {"provider": str(source)}

            self._store.write(name, data, source=source, persist=spec.persist,
                              quiet=spec.quiet)

            if source and source.get("degraded"):
                # Don't hot-loop the upgrade path if the LLM probe flaps:
                # space out re-fetch attempts of a still-degraded envelope.
                with self._lock:
                    self._not_before[name] = (
                        time.time() + NETWORK_GATE_BACKOFF_SECONDS)

        except NothingFound as e:
            self._log(f"[spool] {name}: {e}, next try in {e.again_in}s")
            with self._lock:
                self._not_before[name] = time.time() + e.again_in
        except Exception as e:
            self._log(f"[spool] {name} fetch error: {type(e).__name__}: {e}")
            with self._lock:
                self._not_before[name] = time.time() + self._failure_backoff(spec)
        finally:
            with self._lock:
                self._inflight.discard(name)
                if spec.serialize_group:
                    self._groups_inflight.discard(spec.serialize_group)

    def _heartbeat(self):
        now = time.time()
        if now - self._last_heartbeat < HEARTBEAT_INTERVAL_SECONDS:
            return
        self._last_heartbeat = now
        with self._lock:
            inflight = sorted(self._inflight)
        self._store.write("scheduler", {
            "feeds": self.feed_names(),
            "inflight": inflight,
        }, source={"provider": "scheduler"}, persist=False)
