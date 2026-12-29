"""
Tests for the Google Photos personal-library photo provider.

Covers the pure helpers (coordinate normalization, FIFE URL building, account
spec parsing, haversine) and the search/filter/rank pipeline with a mocked gpwc
backend — no network, no real cookies.
"""

from types import SimpleNamespace

import pytest

from providers.photo.google_photos import provider as gp

# Old Faithful, Yellowstone — reference POI for geo tests.
POI_LAT, POI_LON = 44.4605, -110.8281


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def test_normalize_latlon_plain():
    assert gp._normalize_latlon([44.4, -110.5]) == (44.4, -110.5)


def test_normalize_latlon_e7_fixed_point():
    lat, lon = gp._normalize_latlon([447654321, -1105881000])
    assert round(lat, 5) == 44.76543
    assert round(lon, 4) == -110.5881


def test_normalize_latlon_swapped_order():
    # First value can't be a latitude (>90) but the second can -> swap.
    assert gp._normalize_latlon([-110.5, 44.4]) == (44.4, -110.5)


@pytest.mark.parametrize("bad", [None, [], [44.4], ["x", "y"], [999, 999]])
def test_normalize_latlon_rejects_junk(bad):
    assert gp._normalize_latlon(bad) is None


def test_fife_url_strips_existing_directive():
    out = gp._fife_url("https://lh3.googleusercontent.com/AbC=w200-h200", 1600)
    assert out == "https://lh3.googleusercontent.com/AbC=w1600-h1600"


def test_fife_url_appends_when_bare():
    out = gp._fife_url("https://lh3.googleusercontent.com/AbC", 1200)
    assert out == "https://lh3.googleusercontent.com/AbC=w1200-h1200"


def test_fife_url_none():
    assert gp._fife_url(None, 1600) is None
    assert gp._fife_url("", 1600) is None


def test_haversine_zero_and_known():
    assert gp._haversine_km(POI_LAT, POI_LON, POI_LAT, POI_LON) == pytest.approx(0.0, abs=1e-6)
    # ~1 degree of latitude is ~111 km.
    assert gp._haversine_km(0, 0, 1, 0) == pytest.approx(111.19, abs=1.0)


@pytest.mark.parametrize("val,exp", [
    ("true", True), ("1", True), ("yes", True), ("on", True),
    ("false", False), ("0", False), ("no", False), ("", False),
    (True, True), (False, False), (None, True),  # None -> default
])
def test_as_bool(val, exp):
    assert gp._as_bool(val, default=True if val is None else False) is exp


# ---------------------------------------------------------------------------
# Account spec parsing (uses real temp files)
# ---------------------------------------------------------------------------

def _touch(path):
    path.write_text("# Netscape HTTP Cookie File\n")
    return str(path)


def test_specs_single_file_multi_account(tmp_path):
    f = _touch(tmp_path / "gp.cookies")
    specs = gp._parse_account_specs(f, "0,1,2")
    assert specs == [(f, 0), (f, 1), (f, 2)]


def test_specs_multiple_files(tmp_path):
    a = _touch(tmp_path / "a.cookies")
    b = _touch(tmp_path / "b.cookies")
    # `accounts` is ignored when multiple files are given.
    specs = gp._parse_account_specs(f"{a},{b}", "0,1,2")
    assert specs == [(a, 0), (b, 0)]


def test_specs_pinned_index(tmp_path):
    a = _touch(tmp_path / "a.cookies")
    specs = gp._parse_account_specs(f"{a}@3", "0,1")
    assert specs == [(a, 3)]


def test_specs_drops_missing_and_dedupes(tmp_path):
    a = _touch(tmp_path / "a.cookies")
    specs = gp._parse_account_specs(f"{a},{a},/does/not/exist.cookies", "0")
    assert specs == [(a, 0)]


def test_specs_empty():
    assert gp._parse_account_specs("", "0") == []
    assert gp._parse_account_specs(None, "0") == []


# ---------------------------------------------------------------------------
# Search / filter / rank pipeline with a mocked gpwc backend
# ---------------------------------------------------------------------------

def _item(media_key, coords=None, archived=False, video=None):
    return SimpleNamespace(
        media_key=media_key,
        thumbnail_url=f"https://lh3.googleusercontent.com/{media_key}",
        res_width=4000, res_height=3000,
        is_archived=archived, is_favorite=False,
        video_duration=video, description_short=None, live_photo_duration=None,
        is_owned=True,
        geo_location=SimpleNamespace(coordinates=coords, name=None),
    )


@pytest.fixture
def fake_gpwc(monkeypatch):
    """Install a fake gpwc backend; returns a dict account_index -> [items]."""
    pages = {}

    class FakeClient:
        def __init__(self, path, log_level="INFO", account_index=0):
            self.account_index = account_index

    class FakeGetSearchPage:
        def __init__(self, query, page_id=None, parse_response=True):
            self.query = query
            self.page_id = page_id

        def execute(self, client):
            items = pages.get(client.account_index, [])
            return SimpleNamespace(data=SimpleNamespace(items=list(items), next_page_id=None))

    monkeypatch.setattr(gp, "_GpwcClient", FakeClient)
    monkeypatch.setattr(gp, "_gpwc_payloads", SimpleNamespace(GetSearchPage=FakeGetSearchPage))
    monkeypatch.setattr(gp, "_GPWC_IMPORT_ERROR", None)
    return pages


@pytest.fixture
def cookie_file(tmp_path):
    return _touch(tmp_path / "gp.cookies")


def _provider(cookie_file, **kw):
    return gp.GooglePhotosProvider(cookies_file=cookie_file, accounts="0", **kw)


def test_geo_filter_and_distance_ranking(fake_gpwc, cookie_file):
    near = _item("near", [44.461, -110.828])       # ~0.1 km
    mid = _item("mid", [44.50, -110.80])            # ~5 km
    far = _item("far", [43.3, -120.0])              # far away
    fake_gpwc[0] = [far, mid, near]                 # deliberately unsorted

    p = _provider(cookie_file, max_radius_km=25)
    urls = p.search_multiple("yellowstone", lat=POI_LAT, lon=POI_LON, limit=10)
    # far excluded; near before mid (closest first).
    assert urls == [
        "https://lh3.googleusercontent.com/near=w1600-h1600",
        "https://lh3.googleusercontent.com/mid=w1600-h1600",
    ]
    assert p.search("yellowstone", lat=POI_LAT, lon=POI_LON).endswith("near=w1600-h1600")


def test_require_geo_drops_gps_less_items(fake_gpwc, cookie_file):
    near = _item("near", [44.461, -110.828])
    nogeo = _item("nogeo", None)                    # screenshot/scan: no GPS
    fake_gpwc[0] = [nogeo, near]

    p = _provider(cookie_file, max_radius_km=25)
    urls = p.search_multiple("yellowstone", lat=POI_LAT, lon=POI_LON, limit=10)
    assert urls == ["https://lh3.googleusercontent.com/near=w1600-h1600"]


def test_no_geo_fallback_when_require_geo_false(fake_gpwc, cookie_file):
    nogeo = _item("nogeo", None)
    fake_gpwc[0] = [nogeo]

    strict = _provider(cookie_file, max_radius_km=25, require_geo=True)
    assert strict.search_multiple("q", lat=POI_LAT, lon=POI_LON) == []

    loose = _provider(cookie_file, max_radius_km=25, require_geo=False)
    assert loose.search_multiple("q", lat=POI_LAT, lon=POI_LON) == [
        "https://lh3.googleusercontent.com/nogeo=w1600-h1600"
    ]


def test_excludes_videos_and_archived(fake_gpwc, cookie_file):
    photo = _item("photo", [44.461, -110.828])
    video = _item("video", [44.461, -110.828], video=5)
    arch = _item("arch", [44.461, -110.828], archived=True)
    fake_gpwc[0] = [video, arch, photo]

    p = _provider(cookie_file, max_radius_km=25)
    urls = p.search_multiple("q", lat=POI_LAT, lon=POI_LON, limit=10)
    assert urls == ["https://lh3.googleusercontent.com/photo=w1600-h1600"]


def test_multi_account_dedup(fake_gpwc, cookie_file):
    near = _item("dup", [44.461, -110.828])
    also = _item("dup", [44.461, -110.828])   # same media_key from account 1
    mid = _item("mid", [44.50, -110.80])
    fake_gpwc[0] = [near]
    fake_gpwc[1] = [also, mid]

    p = gp.GooglePhotosProvider(cookies_file=cookie_file, accounts="0,1", max_radius_km=25)
    urls = p.search_multiple("q", lat=POI_LAT, lon=POI_LON, limit=10)
    assert urls == [
        "https://lh3.googleusercontent.com/dup=w1600-h1600",
        "https://lh3.googleusercontent.com/mid=w1600-h1600",
    ]


def test_no_latlon_returns_google_order(fake_gpwc, cookie_file):
    a = _item("a", [1.0, 2.0])
    b = _item("b", None)
    fake_gpwc[0] = [a, b]

    p = _provider(cookie_file)
    # Without a POI location, keep Google's relevance order; no geo requirement.
    assert p.search("q") == "https://lh3.googleusercontent.com/a=w1600-h1600"
    assert p.search_multiple("q", limit=10) == [
        "https://lh3.googleusercontent.com/a=w1600-h1600",
        "https://lh3.googleusercontent.com/b=w1600-h1600",
    ]


def test_unconfigured_without_cookies_is_graceful():
    p = gp.GooglePhotosProvider(cookies_file=None)
    assert p.configured is False
    assert p.search("q", lat=POI_LAT, lon=POI_LON) is None
    assert p.search_multiple("q") == []
