"""Tests for the spool scheduler."""

import threading
import time

import pytest

from spool.feeds import FeedContext, FeedSpec, NothingFound
from spool.policy import RefreshPolicy
from spool.scheduler import SpoolScheduler
from spool.store import SpoolStore


def _ctx(store, internet_ready=True, llm_ready=True):
    ctx = FeedContext(
        providers=None, config=None, secrets=None, store=store,
        log=lambda msg: None,
        get_gps=lambda: {}, get_motion=lambda: {}, get_anchor=lambda: {},
    )
    ctx.internet_ready = lambda timeout=5: internet_ready
    ctx.llm_ready = lambda timeout=5: llm_ready
    return ctx


def _wait_for(condition, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def store(tmp_path):
    return SpoolStore(str(tmp_path))


class TestScheduler:
    def test_due_feed_is_fetched_and_spooled(self, store):
        spec = FeedSpec("f", lambda: {"n": 1}, RefreshPolicy("time=1h"))
        scheduler = SpoolScheduler(store, [spec], _ctx(store), tick_seconds=0.05)
        scheduler.start()
        try:
            assert _wait_for(lambda: store.data("f") == {"n": 1})
        finally:
            scheduler.stop()

    def test_fresh_feed_is_not_refetched(self, store):
        calls = []
        spec = FeedSpec("f", lambda: calls.append(1) or {"n": 1},
                        RefreshPolicy("time=1h"))
        scheduler = SpoolScheduler(store, [spec], _ctx(store), tick_seconds=0.05)
        scheduler.start()
        try:
            assert _wait_for(lambda: len(calls) == 1)
            time.sleep(0.3)
            assert len(calls) == 1
        finally:
            scheduler.stop()

    def test_forced_trigger_bypasses_policy(self, store):
        calls = []
        spec = FeedSpec("f", lambda: calls.append(1) or {"n": len(calls)},
                        RefreshPolicy("time=1h"))
        scheduler = SpoolScheduler(store, [spec], _ctx(store), tick_seconds=0.05)
        scheduler.start()
        try:
            assert _wait_for(lambda: len(calls) == 1)
            scheduler.trigger("f", force=True)
            assert _wait_for(lambda: len(calls) == 2)
        finally:
            scheduler.stop()

    def test_plain_trigger_honors_policy(self, store):
        calls = []
        spec = FeedSpec("f", lambda: calls.append(1) or {"n": 1},
                        RefreshPolicy("time=1h"))
        scheduler = SpoolScheduler(store, [spec], _ctx(store), tick_seconds=0.05)
        scheduler.start()
        try:
            assert _wait_for(lambda: len(calls) == 1)
            scheduler.trigger("f", force=False)  # fresh: policy says no
            time.sleep(0.3)
            assert len(calls) == 1
        finally:
            scheduler.stop()

    def test_unknown_feed_trigger_returns_false(self, store):
        scheduler = SpoolScheduler(store, [], _ctx(store))
        assert scheduler.trigger("nope") is False

    def test_failed_fetch_keeps_last_envelope_and_backs_off(self, store):
        store.write("f", {"good": True})
        calls = []

        def failing():
            calls.append(1)
            return None

        # Policy says always stale -> would hot-loop without backoff
        spec = FeedSpec("f", failing, RefreshPolicy("time=1s"))
        scheduler = SpoolScheduler(store, [spec], _ctx(store), tick_seconds=0.05)
        scheduler.start()
        try:
            time.sleep(1.5)
            assert store.data("f") == {"good": True}  # stale-on-error
            assert len(calls) == 1  # backoff prevented a hot loop
        finally:
            scheduler.stop()

    def test_raising_fetch_is_contained(self, store):
        def boom():
            raise RuntimeError("provider exploded")

        good_calls = []
        specs = [
            FeedSpec("bad", boom, RefreshPolicy("time=1h")),
            FeedSpec("good", lambda: good_calls.append(1) or {"ok": 1},
                     RefreshPolicy("time=1h")),
        ]
        scheduler = SpoolScheduler(store, specs, _ctx(store), tick_seconds=0.05)
        scheduler.start()
        try:
            assert _wait_for(lambda: store.data("good") == {"ok": 1})
        finally:
            scheduler.stop()

    def test_a_failing_policy_does_not_stop_the_feeds_after_it(self, store):
        class Broken(RefreshPolicy):
            def needs_refresh(self, envelope):
                raise TypeError("odd envelope")
        specs = [FeedSpec("bad", dict, Broken("")), FeedSpec("good", lambda: {"ok": 1}, RefreshPolicy("time=1h"))]
        scheduler = SpoolScheduler(store, specs, _ctx(store), tick_seconds=0.05)
        scheduler.start()
        try:
            assert _wait_for(lambda: store.data("good") == {"ok": 1})
        finally:
            scheduler.stop()

    def test_a_source_given_as_text_is_kept_as_the_provider(self, store):
        """A feed of a deployment's own may say (data, "my-source")."""
        spec = FeedSpec("f", lambda: ({"n": 1}, "my-source"),
                        RefreshPolicy("time=1h, distance=1mi", get_location=lambda: (10.5, -20.5)))
        scheduler = SpoolScheduler(store, [spec], _ctx(store))
        scheduler._run_fetch(spec, forced=False)
        assert store.read("f")["source"] == {"provider": "my-source"}
        scheduler._check_all()

    def test_a_search_that_found_nothing_waits_as_long_as_it_says(self, store):
        store.write("f", {"last": "time"})

        def search():
            raise NothingFound("no places found", again_in=900)
        spec = FeedSpec("f", search, RefreshPolicy("always"))
        scheduler = SpoolScheduler(store, [spec], _ctx(store))
        scheduler._run_fetch(spec, forced=False)
        assert 890 < scheduler._not_before["f"] - time.time() <= 900
        assert store.data("f") == {"last": "time"}
        scheduler.trigger("f", force=True)
        assert "f" not in scheduler._not_before   # by hand: at once

    def test_internet_gated_feed_blocked_when_offline(self, store):
        calls = []
        spec = FeedSpec("f", lambda: calls.append(1) or {"n": 1},
                        RefreshPolicy("time=1h"), network_gate="internet")
        scheduler = SpoolScheduler(store, [spec], _ctx(store, internet_ready=False),
                                   tick_seconds=0.05)
        scheduler.start()
        try:
            time.sleep(0.5)
            assert calls == []
            assert store.read("f") is None
        finally:
            scheduler.stop()

    def test_a_refresh_by_hand_is_owed_while_the_internet_is_away(self, store):
        """It was forgotten: the policy found the data new enough once the internet was back."""
        calls, looks, online = [], [], [False]
        store.write("f", {"n": 0})
        spec = FeedSpec("f", lambda: calls.append(1) or {"n": 1},
                        RefreshPolicy("time=1h"), network_gate="internet")
        scheduler = SpoolScheduler(store, [spec], _ctx(store))
        scheduler._ctx.internet_ready = lambda: looks.append(1) or online[0]
        def tick():
            scheduler._check_all()
            assert _wait_for(lambda: "f" not in scheduler._inflight)
        scheduler.trigger("f", force=True)
        tick()
        tick()
        assert (len(looks), calls) == (1, [])   # it waits before it looks again
        online[0] = True
        scheduler._not_before["f"] = 0
        tick()
        tick()
        assert calls == [1] and store.data("f") == {"n": 1}   # and once is enough

    def test_internet_gated_feed_runs_without_llm(self, store):
        """The location sweep must not stay blocked just because the home
        LLM box is unreachable — internet is enough."""
        spec = FeedSpec("f", lambda: {"n": 1},
                        RefreshPolicy("time=1h"), network_gate="internet")
        scheduler = SpoolScheduler(
            store, [spec], _ctx(store, internet_ready=True, llm_ready=False),
            tick_seconds=0.05)
        scheduler.start()
        try:
            assert _wait_for(lambda: store.data("f") == {"n": 1})
        finally:
            scheduler.stop()

    def test_llm_gated_feed_blocked_when_llm_down(self, store):
        calls = []
        spec = FeedSpec("f", lambda: calls.append(1) or {"n": 1},
                        RefreshPolicy("time=1h"), network_gate="llm")
        scheduler = SpoolScheduler(
            store, [spec], _ctx(store, internet_ready=True, llm_ready=False),
            tick_seconds=0.05)
        scheduler.start()
        try:
            time.sleep(0.5)
            assert calls == []
            assert store.read("f") is None
        finally:
            scheduler.stop()

    def test_degraded_envelope_refetched_when_llm_returns(self, store):
        """A sweep spooled without the LLM re-runs as soon as the LLM
        endpoint answers, without waiting out the refresh policy."""
        calls = []

        def fetch():
            calls.append(1)
            return ({"n": len(calls)}, {"provider": "poi", "degraded": "llm"})

        spec = FeedSpec("f", fetch, RefreshPolicy("time=1h"),
                        network_gate="internet")
        ctx = _ctx(store, internet_ready=True, llm_ready=False)
        scheduler = SpoolScheduler(store, [spec], ctx, tick_seconds=0.05)
        scheduler.start()
        try:
            assert _wait_for(lambda: len(calls) == 1)   # degraded first pass
            time.sleep(0.3)
            assert len(calls) == 1                       # LLM down: no churn
            ctx.llm_ready = lambda timeout=5: True       # LLM comes back
            scheduler._not_before.clear()                # skip the anti-flap wait
            assert _wait_for(lambda: len(calls) == 2)    # upgrade re-fetch
        finally:
            scheduler.stop()

    def test_degraded_refetch_backs_off_between_attempts(self, store):
        """If the LLM probe passes but the sweep still comes out degraded,
        re-fetches are spaced out instead of hot-looping."""
        calls = []

        def fetch():
            calls.append(1)
            return ({"n": len(calls)}, {"provider": "poi", "degraded": "llm"})

        spec = FeedSpec("f", fetch, RefreshPolicy("time=1h"),
                        network_gate="internet")
        scheduler = SpoolScheduler(
            store, [spec], _ctx(store, internet_ready=True, llm_ready=True),
            tick_seconds=0.05)
        scheduler.start()
        try:
            assert _wait_for(lambda: len(calls) == 1)
            time.sleep(0.5)
            assert len(calls) == 1   # anti-flap backoff holds
        finally:
            scheduler.stop()

    def test_serialize_group_never_runs_concurrently(self, store):
        active = []
        overlap = []
        lock = threading.Lock()

        def make_fetch(name):
            def fetch():
                with lock:
                    if active:
                        overlap.append((name, list(active)))
                    active.append(name)
                time.sleep(0.2)
                with lock:
                    active.remove(name)
                return {"name": name}
            return fetch

        specs = [
            FeedSpec("a", make_fetch("a"), RefreshPolicy("time=1h"),
                     serialize_group="location"),
            FeedSpec("b", make_fetch("b"), RefreshPolicy("time=1h"),
                     serialize_group="location"),
        ]
        scheduler = SpoolScheduler(store, specs, _ctx(store),
                                   tick_seconds=0.02, max_workers=4)
        scheduler.start()
        try:
            assert _wait_for(
                lambda: store.read("a") is not None and store.read("b") is not None,
                timeout=5)
            assert overlap == []
        finally:
            scheduler.stop()

    def test_heartbeat_feed_written(self, store):
        scheduler = SpoolScheduler(store, [], _ctx(store), tick_seconds=0.05)
        scheduler.start()
        try:
            assert _wait_for(lambda: store.read("scheduler") is not None)
        finally:
            scheduler.stop()

    def test_tuple_result_carries_source(self, store):
        spec = FeedSpec(
            "f", lambda: ({"n": 1}, {"provider": "test", "lat": 43.3, "lon": -72.0}),
            RefreshPolicy("time=1h"))
        scheduler = SpoolScheduler(store, [spec], _ctx(store), tick_seconds=0.05)
        scheduler.start()
        try:
            assert _wait_for(lambda: store.read("f") is not None)
            assert store.read("f")["source"]["lat"] == 43.3
        finally:
            scheduler.stop()
