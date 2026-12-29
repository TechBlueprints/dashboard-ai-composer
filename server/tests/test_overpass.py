"""Tests for the shared Overpass client (multi-mirror failover + backoff)."""

import io
import urllib.error
from unittest.mock import patch, MagicMock

import pytest

from providers import overpass
from providers.overpass import query, OVERPASS_ENDPOINTS


def _http_error(code: int, headers=None):
    body = io.BytesIO(b"error")
    return urllib.error.HTTPError(
        "https://overpass-api.de/api/interpreter",
        code,
        "error",
        headers or {},
        body,
    )


def _ok(payload=b'{"elements": [{"id": 1}]}'):
    resp = MagicMock()
    resp.read.return_value = payload
    resp.__enter__ = MagicMock(return_value=resp)
    resp.__exit__ = MagicMock(return_value=False)
    return resp


@pytest.fixture(autouse=True)
def _no_disk_cache(monkeypatch):
    """Failover tests exercise the mirrors; the cache tests opt back in."""
    monkeypatch.setattr(overpass, "CACHE_DIR", None)
    # Module-level mirror cooldowns persist across tests: a real timeout in an
    # earlier file (network-hitting integration tests) would bench a mirror and
    # shrink the failover list these tests count on.
    monkeypatch.setattr(overpass, "_mirror_down_until", {})


class TestOverpassCache:
    Q = "[out:json];node(around:500,44.0,-72.8)[amenity=cafe];out;"

    @pytest.fixture
    def cache(self, monkeypatch, tmp_path):
        monkeypatch.setattr(overpass, "CACHE_DIR", str(tmp_path / "overpass"))
        return tmp_path / "overpass"

    def test_second_identical_query_is_served_from_cache(self, cache):
        with patch.object(overpass, "_query_mirrors",
                          return_value={"elements": [{"id": 1}]}) as live:
            assert query(self.Q) == {"elements": [{"id": 1}]}
            # surrounding whitespace doesn't defeat the key
            assert query("\n  " + self.Q + "  \n") == {"elements": [{"id": 1}]}
        assert live.call_count == 1

    def test_expired_entry_queries_live_again(self, cache):
        with patch.object(overpass, "_query_mirrors",
                          return_value={"elements": []}) as live:
            query(self.Q)
            query(self.Q, cache_ttl=0)
        assert live.call_count == 2

    def test_stale_entry_served_when_all_mirrors_fail(self, cache):
        import os, time
        with patch.object(overpass, "_query_mirrors", return_value={"elements": [{"id": 7}]}):
            query(self.Q)
        entry = next(cache.iterdir())
        old = time.time() - overpass.CACHE_TTL - 3600
        os.utime(entry, (old, old))
        with patch.object(overpass, "_query_mirrors", return_value=None) as live:
            assert query(self.Q) == {"elements": [{"id": 7}]}
        assert live.call_count == 1

    def test_truncated_answer_is_not_cached(self, cache):
        partial = {"elements": [{"id": 1}], "remark": "runtime error: Query timed out"}
        with patch.object(overpass, "_query_mirrors", return_value=partial) as live:
            query(self.Q)
            query(self.Q)
        assert live.call_count == 2

    def test_failure_with_no_cache_returns_none(self, cache):
        with patch.object(overpass, "_query_mirrors", return_value=None):
            assert query(self.Q) is None

    def test_unwritable_cache_dir_still_answers(self, monkeypatch):
        monkeypatch.setattr(overpass, "CACHE_DIR", "/proc/nope/overpass")
        with patch.object(overpass, "_query_mirrors", return_value={"elements": []}):
            assert query(self.Q) == {"elements": []}


class TestWhichServers:
    """[overpass] servers: each one asked is told the position."""

    @pytest.fixture(autouse=True)
    def as_it_was(self, monkeypatch):
        monkeypatch.setattr(overpass, "OVERPASS_ENDPOINTS", OVERPASS_ENDPOINTS)

    @pytest.mark.parametrize("setting", ["", None, " , "])
    def test_with_none_named_the_public_ones_stay(self, setting):
        overpass.use_servers(setting)
        assert overpass.OVERPASS_ENDPOINTS == OVERPASS_ENDPOINTS

    @patch("providers.overpass.time.sleep")
    @patch("urllib.request.urlopen")
    def test_only_the_named_ones_are_asked(self, mock_urlopen, _sleep):
        from providers.geocoding import lodging
        mock_urlopen.side_effect = lambda request, timeout: (_ for _ in ()).throw(_http_error(504))
        overpass.use_servers("https://one.example/api, https://two.example/api")
        assert query("[out:json]; node(1); out;") is None
        lodging._fetch_candidates(10.5, -20.5)
        asked = {call.args[0].full_url for call in mock_urlopen.call_args_list}
        assert asked == {"https://one.example/api", "https://two.example/api"}


class TestOverpassFailover:
    @patch("providers.overpass.time.sleep")
    @patch("providers.overpass._rate_limit_wait")
    @patch("urllib.request.urlopen")
    def test_first_mirror_429_fails_over_to_second(self, mock_urlopen, _rl, mock_sleep):
        # Mirror 1 rate-limits, mirror 2 succeeds — no backoff sleep needed.
        mock_urlopen.side_effect = [_http_error(429), _ok()]
        result = query("[out:json]; node(1); out;", log_prefix="test")
        assert result == {"elements": [{"id": 1}]}
        assert mock_urlopen.call_count == 2
        mock_sleep.assert_not_called()

    @patch("providers.overpass.time.sleep")
    @patch("providers.overpass._rate_limit_wait")
    @patch("urllib.request.urlopen")
    def test_all_mirrors_fail_then_backoff_and_succeed(self, mock_urlopen, _rl, mock_sleep):
        n = len(OVERPASS_ENDPOINTS)
        # Round 1: every mirror 429s. Round 2: first mirror succeeds.
        mock_urlopen.side_effect = [_http_error(429)] * n + [_ok()]
        result = query("[out:json]; node(1); out;", log_prefix="test")
        assert result == {"elements": [{"id": 1}]}
        assert mock_urlopen.call_count == n + 1
        mock_sleep.assert_called_once()  # one backoff between the two rounds

    @patch("providers.overpass.time.sleep")
    @patch("providers.overpass._rate_limit_wait")
    @patch("urllib.request.urlopen")
    def test_respects_retry_after_on_round_backoff(self, mock_urlopen, _rl, mock_sleep):
        n = len(OVERPASS_ENDPOINTS)
        mock_urlopen.side_effect = (
            [_http_error(429, {"Retry-After": "15"})] * n + [_ok()]
        )
        query("[out:json]; node(1); out;", log_prefix="test")
        mock_sleep.assert_called_once_with(15.0)

    @patch("providers.overpass.time.sleep")
    @patch("providers.overpass._rate_limit_wait")
    @patch("urllib.request.urlopen")
    def test_gives_up_after_all_rounds(self, mock_urlopen, _rl, mock_sleep):
        mock_urlopen.side_effect = _http_error(504)
        result = query("[out:json]; node(1); out;", log_prefix="test")
        assert result is None
        # rounds * endpoints attempts
        assert mock_urlopen.call_count == overpass._MAX_ROUNDS * len(OVERPASS_ENDPOINTS)

    @patch("providers.overpass.time.sleep")
    @patch("providers.overpass._rate_limit_wait")
    @patch("urllib.request.urlopen")
    def test_non_retryable_stops_after_one_round(self, mock_urlopen, _rl, mock_sleep):
        # A 400 (bad query) is non-retryable: try every mirror once, then stop
        # (no backoff round, since nothing was retryable).
        mock_urlopen.side_effect = _http_error(400)
        result = query("[out:json]; node(1); out;", log_prefix="test")
        assert result is None
        assert mock_urlopen.call_count == len(OVERPASS_ENDPOINTS)
        mock_sleep.assert_not_called()

    @patch("providers.overpass.time.sleep")
    @patch("providers.overpass._rate_limit_wait")
    @patch("urllib.request.urlopen")
    def test_error_page_with_status_200_does_not_end_the_retries(self, mock_urlopen, _rl, mock_sleep):
        # A mirror with a broken database answers 200 and an HTML page. That
        # counted as a bad query, so one such mirror cancelled every retry.
        n = len(OVERPASS_ENDPOINTS)
        page = b"<html><body>runtime error: open64: 2 No such file</body></html>"
        mock_urlopen.side_effect = [_http_error(504)] * (n - 1) + [_ok(page), _ok()]
        assert query("[out:json]; node(1); out;") == {"elements": [{"id": 1}]}
        mock_sleep.assert_called_once()
