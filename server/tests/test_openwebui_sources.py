"""OpenWebUI grounding sources ride along with the answer as ``last_sources``.

With web search on, the chat-completion JSON carries a top-level ``sources``
list (live probe 2026-10-17). ``extract_citation_sources`` turns it into the
``[n] -> url`` table the POI parser resolves ``Source: [n]`` against; the
provider stores it on ``last_sources`` and the chain mirrors whichever
provider answered.
"""

import io
import json
from contextlib import contextmanager
from unittest.mock import patch

from providers.llm.base import BaseLLMProvider, LLMProviderChain
from providers.llm.openwebui import OpenWebUIProvider, extract_citation_sources


def _probe_response(content="- **Unwind Coffee Larkfield** — Coffee. Source: [1]"):
    """Trimmed copy of the real response shape."""
    metas = [
        {"source": "https://exa.ai/library/places?q=1", "title": "Exa Places", "link": "https://exa.ai/library/places?q=1"},
        {"source": "https://coffeeguide.example/guides/larkfield-vt", "title": "12 Best Coffee Shops"},
        {"source": "https://coffeeguide.example/guides/larkfield-vt", "title": "dup of 2"},
        {"source": "", "title": "no url"},
        {"source": "https://larkfieldgarage.example/", "title": "Larkfield Garage"},
    ]
    return {
        "sources": [{
            "source": {"name": "best coffee shop in Larkfield Vermont", "type": "web_search",
                       "urls": [m["source"] for m in metas], "queries": ["q"]},
            "document": ["doc"] * len(metas),
            "metadata": metas,
        }],
        "id": "x", "object": "chat.completion", "model": "qwen3.8-27b",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


class TestExtractCitationSources:
    def test_metadata_order_dedup_and_ids(self):
        out = extract_citation_sources(_probe_response())
        assert [(s["id"], s["url"]) for s in out] == [
            (1, "https://exa.ai/library/places?q=1"),
            (2, "https://coffeeguide.example/guides/larkfield-vt"),
            (3, "https://larkfieldgarage.example/"),
        ]
        assert out[0]["title"] == "Exa Places"

    def test_snippet_kept_from_metadata_else_document(self):
        resp = _probe_response()
        metas = resp["sources"][0]["metadata"]
        metas[0]["snippet"] = "Exa's list: Larkfield Diner, Hank's Stop & Eat ..."
        resp["sources"][0]["document"] = ["page one text", "page two text", "dup", "", "garage text"]
        out = extract_citation_sources(resp)
        assert [s["snippet"] for s in out] == [
            "Exa's list: Larkfield Diner, Hank's Stop & Eat ...",  # metadata.snippet wins
            "page two text",                                  # parallel document[1]
            "garage text",                                    # document[4] — index follows metadata, not output
        ]
        assert [s["title"] for s in out] == ["Exa Places", "12 Best Coffee Shops", "Larkfield Garage"]
        assert set(out[0]) == {"id", "url", "title", "snippet"}

    def test_snippet_truncated_and_empty_when_absent(self):
        resp = _probe_response()
        resp["sources"][0]["document"] = ["x" * 5000] + [None] * 4
        out = extract_citation_sources(resp)
        assert len(out[0]["snippet"]) == 2000
        assert out[1]["snippet"] == ""
        del resp["sources"][0]["document"]
        out = extract_citation_sources(resp)
        assert all(s["snippet"] == "" for s in out)

    def test_falls_back_to_source_urls_without_metadata(self):
        resp = _probe_response()
        del resp["sources"][0]["metadata"]
        out = extract_citation_sources(resp)
        assert [s["url"] for s in out] == [
            "https://exa.ai/library/places?q=1",
            "https://coffeeguide.example/guides/larkfield-vt",
            "https://larkfieldgarage.example/",
        ]

    def test_multiple_searches_number_continuously(self):
        resp = _probe_response()
        second = {"source": {"name": "q2", "type": "web_search", "urls": []},
                  "document": ["d"],
                  "metadata": [{"source": "https://second.example/", "title": "2nd"}]}
        resp["sources"].append(second)
        out = extract_citation_sources(resp)
        assert out[-1] == {"id": 4, "url": "https://second.example/", "title": "2nd", "snippet": "d"}

    def test_missing_or_odd_shapes_are_empty(self):
        assert extract_citation_sources({"choices": []}) == []
        assert extract_citation_sources({"sources": None}) == []
        assert extract_citation_sources({"sources": ["not a dict", 3]}) == []
        assert extract_citation_sources(None) == []
        assert extract_citation_sources({"sources": [{"metadata": [{"source": "ftp://x"}]}]}) == []


@contextmanager
def _fake_urlopen(payload):
    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    with patch("providers.llm.openwebui.urllib.request.urlopen",
               return_value=Resp(json.dumps(payload).encode())) as m:
        yield m


class TestProviderLastSources:
    def _provider(self):
        return OpenWebUIProvider(endpoint="https://ai.example/api/chat/completions",
                                 token="t", model="house-model")

    def test_complete_stores_sources(self):
        p = self._provider()
        assert p.last_sources == []
        with _fake_urlopen(_probe_response()):
            text = p.complete("best coffee shop in Larkfield Vermont", web_search=True)
        assert text.startswith("- **Unwind Coffee Larkfield**")
        assert [s["id"] for s in p.last_sources] == [1, 2, 3]

    def test_complete_resets_sources_on_next_call(self):
        p = self._provider()
        with _fake_urlopen(_probe_response()):
            p.complete("q")
        assert p.last_sources
        resp = _probe_response("plain answer")
        del resp["sources"]
        with _fake_urlopen(resp):
            assert p.complete("q") == "plain answer"
        assert p.last_sources == []

    def test_complete_json_stores_sources(self):
        p = self._provider()
        with _fake_urlopen(_probe_response('{"ok": true}')):
            assert p.complete_json("q") == {"ok": True}
        assert len(p.last_sources) == 3


class _Fake(BaseLLMProvider):
    def __init__(self, answer, sources):
        super().__init__()
        self._answer, self._sources = answer, sources

    @property
    def name(self):
        return "fake"

    def complete(self, prompt, model=None, timeout=60, **kw):
        self.last_sources = list(self._sources)
        return self._answer

    def complete_json(self, prompt, model=None, timeout=60, **kw):
        self.last_sources = list(self._sources)
        return self._answer


def _chain(*providers):
    chain = LLMProviderChain.__new__(LLMProviderChain)
    chain._providers = [(p, None, {}) for p in providers]
    chain._provider_names = [p.name for p in providers]
    chain.last_sources = []
    return chain


class TestChainMirrorsSources:
    def test_sources_of_answering_provider(self):
        src = [{"id": 1, "url": "https://a.example", "title": ""}]
        chain = _chain(_Fake(None, []), _Fake("answer", src))
        assert chain.complete("q") == "answer"
        assert chain.last_sources == src

    def test_reset_when_nobody_answers(self):
        chain = _chain(_Fake("answer", [{"id": 1, "url": "https://a.example"}]))
        chain.complete("q")
        assert chain.last_sources
        chain._providers = [(_Fake(None, [{"id": 9, "url": "https://z.example"}]), None, {})]
        assert chain.complete("q") is None
        assert chain.last_sources == []

    def test_complete_json_mirrors_too(self):
        src = [{"id": 1, "url": "https://a.example"}]
        chain = _chain(_Fake({"k": 1}, src))
        assert chain.complete_json("q") == {"k": 1}
        assert chain.last_sources == src
