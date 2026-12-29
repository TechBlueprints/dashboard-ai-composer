"""
Tests for the Immich Airstream-banner photo provider.

Provider HTTP is mocked (no network) by replacing ``_smart_search``, except one
HTTP-level test that patches ``urllib.request.urlopen`` to verify the payload.
``search_multiple`` returns {"url", "source"} dicts (wikimedia-style); ``search``
returns a plain URL string.
"""

import io
import json

import pytest

from providers.photo.immich import (
    DEFAULT_QUERY,
    ImmichPhotoProvider,
)


def _asset(aid):
    return {"id": aid}


def _provider(**kw):
    kw.setdefault("endpoint", "http://nas:2283")
    kw.setdefault("api_key", "k")
    p = ImmichPhotoProvider(**kw)
    p._owners = {}  # no /users/me network in unit tests
    return p


def _mock(provider, per_key, calls=None):
    """`per_key` maps api_key → asset list; `calls` records (query, size, key)."""
    def fake(query, size, api_key=None):
        if calls is not None:
            calls.append((query, size, api_key))
        return list(per_key.get(api_key, []))
    provider._smart_search = fake


def test_unconfigured_returns_empty():
    p = ImmichPhotoProvider(endpoint="", api_key="")
    assert p.configured is False
    assert p.search_multiple("Airstream trailer") == []
    assert p.search("Airstream trailer") is None


def test_queries_every_key_and_dedups():
    p = _provider(api_key="k1, k2, k3")
    calls = []
    # "shared" is visible to two accounts; must appear once.
    _mock(p, {"k1": [_asset("a"), _asset("shared")],
              "k2": [_asset("shared"), _asset("b")],
              "k3": [_asset("c")]}, calls)
    res = p.search_multiple("Airstream trailer", limit=20)
    assert {c[2] for c in calls} == {"k1", "k2", "k3"}
    assert len(calls) == 3
    assert sorted(p["url"] for p in res) == sorted([
        "/api/immich-photo?id=a",
        "/api/immich-photo?id=b",
        "/api/immich-photo?id=c",
        "/api/immich-photo?id=shared",
    ])


def test_returns_proxy_url_photo_objects():
    # wikimedia-style {"url", "source"} dicts — the banner frontend reads
    # `url` and shows `source` as the attribution chip.
    p = _provider()
    _mock(p, {"k": [_asset("abc-123")]})
    res = p.search_multiple("whatever", limit=5)
    assert res == [{"url": "/api/immich-photo?id=abc-123", "source": "immich"}]


def test_provider_query_wins_over_callers():
    # The chain hands every provider a generic keyword query; the provider must
    # use its own CLIP-tuned query instead.
    p = _provider()
    calls = []
    _mock(p, {"k": [_asset("a")]}, calls)
    p.search_multiple("Airstream trailer", limit=5)
    assert calls[0][0] == DEFAULT_QUERY

    p2 = _provider(query="my custom query")
    calls2 = []
    _mock(p2, {"k": [_asset("a")]}, calls2)
    p2.search_multiple("Airstream trailer", limit=5)
    assert calls2[0][0] == "my custom query"


def test_limit_truncates_and_per_key_size():
    p = _provider(api_key="k1, k2")
    calls = []
    _mock(p, {"k1": [_asset(f"a{i}") for i in range(20)],
              "k2": [_asset(f"b{i}") for i in range(20)]}, calls)
    res = p.search_multiple("q", limit=5)
    assert len(res) == 5
    # smart search returns exactly `size` per key, so ask for at least `limit`
    assert all(c[1] >= 5 for c in calls)


def test_size_config_string_coerces():
    p = _provider(size="7")
    assert p.size == 7
    p = _provider(size="garbage")
    assert p.size == 20  # falls back to default


def test_interleaves_across_keys():
    # Round-robin so one account's top hits don't fill the whole limit.
    p = _provider(api_key="k1, k2")
    _mock(p, {"k1": [_asset("a"), _asset("b")],
              "k2": [_asset("c"), _asset("d")]})
    res = p.search_multiple("q", limit=10)
    assert [r["url"] for r in res] == [
        "/api/immich-photo?id=a",
        "/api/immich-photo?id=c",
        "/api/immich-photo?id=b",
        "/api/immich-photo?id=d",
    ]


@pytest.mark.parametrize("taken_after", ["2031-03-14T00:00:00.000Z", None])
def test_taken_after_in_payload(monkeypatch, taken_after):
    # HTTP-level: verify the actual request Immich receives.
    captured = {}

    class FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data.decode())
        captured["key"] = req.get_header("X-api-key")
        return FakeResp(json.dumps(
            {"assets": {"items": [_asset("a")]}}).encode())

    monkeypatch.setattr("providers.photo.immich.urllib.request.urlopen", fake_urlopen)
    p = _provider(api_key="secret-key", taken_after=taken_after)
    res = p.search_multiple("q", limit=5)
    assert [r["url"] for r in res] == ["/api/immich-photo?id=a"]
    assert captured["url"] == "http://nas:2283/api/search/smart"
    assert captured["body"].get("takenAfter") == taken_after
    # No type filter — videos and live photos must surface alongside stills.
    assert "type" not in captured["body"]
    assert captured["body"]["query"] == DEFAULT_QUERY
    assert captured["key"] == "secret-key"


def test_http_error_returns_empty_list(monkeypatch):
    def boom(req, timeout=None):
        raise OSError("connection refused")
    monkeypatch.setattr("providers.photo.immich.urllib.request.urlopen", boom)
    p = _provider()
    assert p.search_multiple("q", limit=5) == []
    assert p.search("q") is None


def test_search_returns_first():
    p = _provider()
    _mock(p, {"k": [_asset("first"), _asset("second")]})
    assert p.search("q") == "/api/immich-photo?id=first"


def test_source_is_owner_name():
    # The attribution chip shows whose library the photo came from.
    p = _provider()
    p._owners = {"o1": "Alex"}
    _mock(p, {"k": [{"id": "a", "ownerId": "o1"}, {"id": "b", "ownerId": "o9"}]})
    res = p.search_multiple("q", limit=5)
    assert res[0]["source"] == "Alex"
    assert res[1]["source"] == "immich"  # unknown owner falls back


def test_live_photo_gets_video_url():
    p = _provider()
    live = {"id": "a", "type": "IMAGE", "livePhotoVideoId": "clip-1"}
    _mock(p, {"k": [live, _asset("b")]})
    res = p.search_multiple("q", limit=5)
    assert res[0] == {"url": "/api/immich-photo?id=a",
                      "video_url": "/api/immich-video?id=clip-1",
                      "source": "immich"}
    assert "video_url" not in res[1]


def test_short_video_included_long_video_dropped():
    p = _provider()  # default cap 60s
    short = {"id": "s", "type": "VIDEO", "duration": 21235}       # 21s (ms)
    longv = {"id": "l", "type": "VIDEO", "duration": 105312}      # 105s (ms)
    nodur = {"id": "n", "type": "VIDEO", "duration": None}
    _mock(p, {"k": [longv, short, nodur, _asset("still")]})
    res = p.search_multiple("q", limit=5)
    urls = [r["url"] for r in res]
    assert urls == ["/api/immich-photo?id=s", "/api/immich-photo?id=still"]
    assert res[0]["video_url"] == "/api/immich-video?id=s"


def test_video_duration_string_format():
    # Some Immich responses carry duration as "H:MM:SS.mmm" strings.
    p = _provider(max_video_seconds=30)
    ok = {"id": "a", "type": "VIDEO", "duration": "0:00:21.500"}
    too_long = {"id": "b", "type": "VIDEO", "duration": "0:01:45.000"}
    _mock(p, {"k": [ok, too_long]})
    res = p.search_multiple("q", limit=5)
    assert [r["url"] for r in res] == ["/api/immich-photo?id=a"]
