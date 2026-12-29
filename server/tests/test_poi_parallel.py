"""The POI sweep runs categories / LLM batches / family screening on bounded
thread pools. These tests pin the contract: concurrency actually happens,
result order and 'unique' exclusions are preserved, a failing category
doesn't kill the sweep, and parallel_categories=1 stays sequential."""

import threading
import time

from providers.poi.configurable import ConfigurablePOIProvider
from providers.poi.family_friendly import FamilyFriendlyPOIProvider


CATS = {"restaurant": {}, "outdoor": {}, "museum": {}, "unique": {}}


class _Tracker:
    """Records peak concurrency and call order across threads."""
    def __init__(self):
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.calls = []

    def __call__(self, label, hold=0.05):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.calls.append(label)
        time.sleep(hold)
        with self.lock:
            self.active -= 1


def _provider(parallel=4):
    p = ConfigurablePOIProvider(config=None, categories=dict(CATS))
    p._parallel_categories = parallel
    p._parallel_llm_batches = parallel
    return p


class TestParallelCategories:
    def test_categories_run_concurrently_and_keep_order(self):
        p = _provider(4)
        t = _Tracker()
        seen_by_unique = {}

        def fake_search(lat, lon, category, radius_meters, limit, exclude_names=None):
            t(category)
            if category == "unique":
                seen_by_unique["exclude"] = set(exclude_names or ())
            return [{"name": f"{category} place"}]

        p.search = fake_search
        results = p.search_all_categories(43.3, -72.0)

        assert list(results) == ["restaurant", "outdoor", "museum", "unique"]
        assert t.peak >= 2, "non-unique categories should overlap"
        # unique ran last and saw every earlier find
        assert t.calls[-1] == "unique"
        assert seen_by_unique["exclude"] == {p._normalize_name(f"{c} place") for c in ("restaurant", "outdoor", "museum")}

    def test_failing_category_does_not_kill_sweep(self):
        p = _provider(4)

        def fake_search(lat, lon, category, *a, **kw):
            if category == "outdoor":
                raise RuntimeError("overpass exploded")
            return [{"name": f"{category} place"}]

        p.search = fake_search
        results = p.search_all_categories(43.3, -72.0)
        assert results["outdoor"] == []
        assert results["restaurant"] == [{"name": "restaurant place"}]

    def test_parallel_one_is_sequential_with_exclusions(self):
        p = _provider(1)
        t = _Tracker()
        excludes = {}

        def fake_search(lat, lon, category, radius_meters, limit, exclude_names=None):
            t(category)
            excludes[category] = set(exclude_names or ())
            return [{"name": f"{category} place"}]

        p.search = fake_search
        p.search_all_categories(43.3, -72.0)
        assert t.peak == 1
        # sequential mode passes accumulated names to every later category
        assert excludes["outdoor"] == {p._normalize_name("restaurant place")}


class TestParallelDescriptionBatches:
    def test_batches_overlap(self):
        p = _provider(4)
        t = _Tracker()
        p._expand_batch_with_llm = lambda batch: t(len(batch))
        pois = [{"name": str(i)} for i in range(20)]  # 3 batches of 8/8/4
        p._expand_descriptions_with_llm(pois)
        assert sorted(t.calls) == [4, 8, 8]
        assert t.peak >= 2


class TestParallelFamilyScreening:
    def test_screens_categories_concurrently_in_order(self):
        inner = _provider(4)
        inner.search_all_categories = lambda *a, **k: {
            "restaurant": [{"name": "A"}], "outdoor": [{"name": "B"}], "museum": [{"name": "C"}]}
        ff = FamilyFriendlyPOIProvider(inner, llm_provider=object())
        t = _Tracker()

        def fake_llm_filter(pois):
            t(pois[0]["name"])
            return pois

        ff._filter_with_llm = fake_llm_filter
        out = ff.search_all_categories(43.3, -72.0)
        assert list(out) == ["restaurant", "outdoor", "museum"]
        assert out["museum"] == [{"name": "C"}]
        assert t.peak >= 2
