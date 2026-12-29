"""Tests for the spool store."""

import json
import os
import threading
from datetime import datetime

import pytest

from spool.store import SpoolStore, content_version


@pytest.fixture
def store(tmp_path):
    return SpoolStore(str(tmp_path))


class TestContentVersion:
    def test_stable_across_key_order(self):
        assert content_version({"a": 1, "b": 2}) == content_version({"b": 2, "a": 1})

    def test_differs_for_different_data(self):
        assert content_version({"a": 1}) != content_version({"a": 2})


class TestWriteRead:
    def test_write_then_read(self, store):
        changed = store.write("weather", {"temp": 72}, source={"provider": "test"})
        assert changed is True

        envelope = store.read("weather")
        assert envelope["feed"] == "weather"
        assert envelope["data"] == {"temp": 72}
        assert envelope["source"] == {"provider": "test"}
        assert envelope["version"] == content_version({"temp": 72})
        assert envelope["updated"]

    def test_identical_write_does_not_change_version(self, store):
        assert store.write("weather", {"temp": 72}) is True
        assert store.write("weather", {"temp": 72}) is False
        assert store.write("weather", {"temp": 73}) is True

    def test_data_accessor(self, store):
        assert store.data("missing") is None
        assert store.data("missing", {}) == {}
        store.write("f", {"x": 1})
        assert store.data("f") == {"x": 1}

    def test_persists_to_disk_atomically(self, store, tmp_path):
        store.write("activities", {"activities": [1, 2]})
        path = tmp_path / "activities.json"
        assert path.exists()
        assert not (tmp_path / "activities.json.tmp").exists()
        on_disk = json.loads(path.read_text())
        assert on_disk["data"] == {"activities": [1, 2]}

    def test_volatile_feed_skips_disk(self, store, tmp_path):
        store.write("gps", {"latitude": 43.3}, persist=False)
        assert store.read("gps") is not None
        assert not (tmp_path / "gps.json").exists()
        # ...but still appears in the manifest
        assert "gps" in store.manifest()

    @pytest.mark.parametrize("persist", [True, False])
    @pytest.mark.parametrize("data, source", [
        ({"next": datetime(2030, 6, 1)}, None), ({"kinds": {"high", "low"}}, None),
        ({"gust": float("nan")}, None), ({"gust": 5}, {"read": datetime(2030, 6, 1)})])
    def test_what_no_page_could_read_is_refused_and_the_feed_stays(self, store, tmp_path, data, source, persist):
        store.write("wind", {"gust": 7}, persist=persist)
        with pytest.raises((TypeError, ValueError)):
            store.write("wind", data, source=source, persist=persist)
        with pytest.raises((TypeError, ValueError)):
            store.write("tides", data, source=source, persist=persist)
        assert store.data("wind") == {"gust": 7} and list(store.manifest()) == ["wind"]
        json.dumps(store.manifest())
        assert [f.name for f in tmp_path.iterdir()] == (["wind.json"] if persist else [])

    def test_dot_namespaced_feed_names(self, store, tmp_path):
        store.write("layout.landscape", {"slots": []})
        assert (tmp_path / "layout.landscape.json").exists()
        assert store.read("layout.landscape")["data"] == {"slots": []}


class TestRestart:
    def test_persisted_feeds_survive_restart(self, store, tmp_path):
        store.write("weather", {"temp": 72})
        store.write("gps", {"latitude": 43.3}, persist=False)

        reopened = SpoolStore(str(tmp_path))
        assert reopened.data("weather") == {"temp": 72}
        assert reopened.read("gps") is None  # volatile: gone after restart

    def test_version_stable_across_restart(self, store, tmp_path):
        store.write("weather", {"temp": 72})
        v1 = store.read("weather")["version"]

        reopened = SpoolStore(str(tmp_path))
        assert reopened.read("weather")["version"] == v1
        # Re-writing identical data after restart is not a change
        assert reopened.write("weather", {"temp": 72}) is False

    def test_ignores_corrupt_files(self, tmp_path):
        (tmp_path / "broken.json").write_text("{not json")
        (tmp_path / "partial.json.tmp").write_text("{}")
        store = SpoolStore(str(tmp_path))
        assert store.feeds() == []

    @pytest.mark.parametrize("held", [b"[]", b"null", b"7", b"\xff\xfe\x00", b'{"version": 1}',
                                      b'{"version": 1, "data": {}, "source": "text"}'])
    def test_an_odd_file_does_not_keep_the_server_from_starting(self, tmp_path, held):
        """After a power cut a file may hold anything."""
        SpoolStore(str(tmp_path)).write("weather", {"temp": 72})
        (tmp_path / "odd.json").write_bytes(held)
        store = SpoolStore(str(tmp_path))
        assert store.feeds() == ["weather"] and store.data("weather") == {"temp": 72}


class TestTime:
    def test_a_time_says_which_zone_it_is_in(self, store):
        """Without one, the hour the clocks go back is there twice, and a page
        in another zone is hours wrong."""
        store.write("a", {"x": 1})
        assert datetime.fromisoformat(store.read("a")["updated"]).utcoffset() is not None
        store.touch("a")
        assert datetime.fromisoformat(store.read("a")["updated"]).utcoffset() is not None


class TestManifest:
    def test_manifest_shape(self, store):
        store.write("a", {"x": 1})
        store.write("b", {"y": 2}, persist=False)
        manifest = store.manifest()
        assert set(manifest.keys()) == {"a", "b"}
        assert set(manifest["a"].keys()) == {"version", "updated"}

    def test_etag_changes_only_with_versions(self, store):
        store.write("a", {"x": 1})
        etag1 = store.manifest_etag()

        # Identical rewrite: updated bumps, ETag must not change
        store.write("a", {"x": 1})
        assert store.manifest_etag() == etag1

        store.write("a", {"x": 2})
        assert store.manifest_etag() != etag1

    def test_touch_refreshes_updated_not_version(self, store):
        store.write("a", {"x": 1})
        before = store.read("a")
        store.touch("a")
        after = store.read("a")
        assert after["version"] == before["version"]
        assert after["updated"] >= before["updated"]


class TestConcurrency:
    def test_concurrent_writes_do_not_corrupt(self, store, tmp_path):
        def writer(n):
            for i in range(50):
                store.write(f"feed{n}", {"i": i, "n": n})

        threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        for n in range(4):
            envelope = store.read(f"feed{n}")
            assert envelope["data"] == {"i": 49, "n": n}
            on_disk = json.loads((tmp_path / f"feed{n}.json").read_text())
            assert on_disk["data"]["n"] == n
