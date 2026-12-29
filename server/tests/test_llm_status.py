"""LLM path status: the model-offline layer a bare reachability probe misses,
the alert it raises, and the breaker tripping on Open WebUI's backend-down
error bodies."""

import io
import json
import urllib.error
from unittest.mock import patch

from providers.llm import OpenWebUIProvider
from spool.alerts import evaluate_alerts
from spool.feeds import FeedContext
from spool.store import SpoolStore


class _Conf(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)


class _Resp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _ctx(tmp_path):
    return FeedContext(
        providers=None,
        config=_Conf({"llm.providers": "openwebui(model: house-model)"}),
        secrets=_Conf({"openwebui.endpoint": "http://ai.test:3000/api/chat/completions",
                       "openwebui.token": "t"}),
        store=SpoolStore(str(tmp_path)), log=lambda m: None,
        get_gps=lambda: {}, get_motion=lambda: {}, get_anchor=lambda: {},
    )


def _urlopen(models=None, host_up=True):
    def fake(req, timeout=None, **kw):
        if not host_up:
            raise urllib.error.URLError("timed out")
        if req.full_url.endswith("/api/models"):
            return _Resp({"data": models})
        return _Resp({})
    return fake


ALIAS = {"id": "house-model", "info": {"base_model_id": "qwen3.8-27b"}}


class TestLLMStatus:
    def test_ok_when_base_model_served(self, tmp_path):
        ctx = _ctx(tmp_path)
        with patch("urllib.request.urlopen", _urlopen([ALIAS, {"id": "qwen3.8-27b"}])):
            assert ctx.llm_status()["state"] == "ok"
            assert ctx.llm_ready() is True

    def test_model_offline_when_base_model_missing(self, tmp_path):
        """Open WebUI up, backend down: the alias is listed, its base is not."""
        ctx = _ctx(tmp_path)
        with patch("urllib.request.urlopen", _urlopen([ALIAS])):
            assert ctx.llm_status()["state"] == "model-offline"
            assert ctx.llm_ready() is False

    def test_unreachable_when_host_down(self, tmp_path):
        ctx = _ctx(tmp_path)
        with patch("urllib.request.urlopen", _urlopen(host_up=False)):
            assert ctx.llm_status()["state"] == "unreachable"

    def test_unexpected_model_list_reads_as_ok(self, tmp_path):
        ctx = _ctx(tmp_path)
        with patch("urllib.request.urlopen", _urlopen([])):
            assert ctx.llm_status()["state"] == "ok"

    def test_alert_raised_on_network_pane(self, tmp_path):
        store = SpoolStore(str(tmp_path))
        store.write("llm-status", {"state": "model-offline",
                                   "detail": "AI model offline (qwen3.8-27b)"})
        alerts = evaluate_alerts(store)
        assert "AI model offline" in alerts["network-status"][0]["message"]
        store.write("llm-status", {"state": "ok", "detail": ""})
        assert "network-status" not in evaluate_alerts(store)


class TestBackendDownBreaker:
    def _err(self, body):
        return urllib.error.HTTPError(
            "http://ai.test", 400, "Bad Request", {}, io.BytesIO(body.encode()))

    @patch("urllib.request.urlopen")
    def test_server_connection_error_trips_breaker(self, mock_urlopen):
        mock_urlopen.side_effect = self._err(
            '{"detail":"Open WebUI: Server Connection Error"}')
        p = OpenWebUIProvider(endpoint="http://ai.test", token="t")
        assert p.complete_json("x") is None
        assert p.complete("x") is None
        assert mock_urlopen.call_count == 1

    @patch("urllib.request.urlopen")
    def test_other_400_does_not_trip(self, mock_urlopen):
        mock_urlopen.side_effect = lambda *a, **k: (_ for _ in ()).throw(
            self._err('{"detail":"bad request"}'))
        p = OpenWebUIProvider(endpoint="http://ai.test", token="t")
        assert p.complete_json("x") is None
        assert p.complete_json("x") is None
        assert mock_urlopen.call_count == 2
