"""
Tests for LLM Providers (Gemini, OpenAI, OpenWebUI).

Run with: pytest tests/test_llm_providers.py -v
"""

import pytest
import json
from unittest.mock import patch, MagicMock

from providers.llm import GeminiProvider, OpenAIProvider, OpenWebUIProvider
from providers.llm.base import LLMProviderChain


class TestGeminiProvider:
    """Test Google Gemini LLM provider."""
    
    def test_no_api_key_returns_none(self):
        """Provider without API key should return None."""
        provider = GeminiProvider(api_key=None)
        
        result = provider.complete("Hello")
        
        assert result is None
    
    @patch('urllib.request.urlopen')
    def test_complete_success(self, mock_urlopen, mock_response, sample_gemini_response):
        """Successful completion should return text."""
        mock_urlopen.return_value = mock_response(sample_gemini_response)
        
        provider = GeminiProvider(api_key="test-key")
        result = provider.complete("Hello")
        
        assert result == "Here is my response to your prompt."
    
    @patch('urllib.request.urlopen')
    def test_complete_json_extracts_from_markdown(self, mock_urlopen, mock_response):
        """complete_json should extract JSON from markdown blocks."""
        response = {
            "candidates": [{"content": {"parts": [
                {"text": "```json\n{\"name\": \"test\", \"value\": 42}\n```"}
            ]}}]
        }
        mock_urlopen.return_value = mock_response(response)
        
        provider = GeminiProvider(api_key="test-key")
        result = provider.complete_json("Return JSON")
        
        assert result == {"name": "test", "value": 42}
    
    @patch('urllib.request.urlopen')
    def test_complete_json_handles_raw_json(self, mock_urlopen, mock_response):
        """complete_json should handle raw JSON response."""
        response = {
            "candidates": [{"content": {"parts": [
                {"text": '{"items": [1, 2, 3]}'}
            ]}}]
        }
        mock_urlopen.return_value = mock_response(response)
        
        provider = GeminiProvider(api_key="test-key")
        result = provider.complete_json("Return JSON")
        
        assert result == {"items": [1, 2, 3]}
    
    @patch('urllib.request.urlopen')
    def test_api_error_returns_none(self, mock_urlopen):
        """API errors should return None gracefully."""
        mock_urlopen.side_effect = Exception("API Error")
        
        provider = GeminiProvider(api_key="test-key")
        result = provider.complete("Hello")
        
        assert result is None
    
    def test_default_model(self):
        """Provider should have default model."""
        provider = GeminiProvider(api_key="test-key")
        
        assert provider.default_model is not None
    
    def test_name_property(self):
        """Provider name should be 'gemini'."""
        provider = GeminiProvider(api_key="test-key")
        assert provider.name == "gemini"


@pytest.mark.parametrize("provider", [GeminiProvider, OpenAIProvider])
def test_the_second_try_keeps_what_the_caller_said_about_itself(provider, monkeypatch):
    """The first answer was no JSON: the plain question after it had lost the system prompt."""
    asked = []

    def answer(request, **how):
        asked.append(request)
        raise OSError("no answer")
    monkeypatch.setattr("urllib.request.urlopen", answer)
    provider(api_key="test-key").complete_json("Return JSON", system="You pick layouts.")
    assert len(asked) == 2
    assert all(b"You pick layouts." in request.data for request in asked)


@patch('urllib.request.urlopen')
def test_the_key_for_gemini_goes_in_a_header(mock_urlopen, mock_response, sample_gemini_response):
    """In the address it stands in every log and error on the way."""
    mock_urlopen.return_value = mock_response(sample_gemini_response)
    provider = GeminiProvider(api_key="test-key")
    provider.complete("Hello")
    provider.complete_json("Return JSON")
    for call in mock_urlopen.call_args_list:
        request = call.args[0]
        assert "test-key" not in request.full_url
        assert request.get_header("X-goog-api-key") == "test-key"


class TestOpenAIProvider:
    """Test OpenAI LLM provider."""
    
    def test_no_api_key_returns_none(self):
        """Provider without API key should return None."""
        provider = OpenAIProvider(api_key=None)
        
        result = provider.complete("Hello")
        
        assert result is None
    
    @patch('urllib.request.urlopen')
    def test_complete_success(self, mock_urlopen, mock_response, sample_openai_response):
        """Successful completion should return text."""
        mock_urlopen.return_value = mock_response(sample_openai_response)
        
        provider = OpenAIProvider(api_key="test-key")
        result = provider.complete("Hello")
        
        assert result == "Here is my response to your prompt."
    
    @patch('urllib.request.urlopen')
    def test_custom_model_used(self, mock_urlopen, mock_response, sample_openai_response):
        """Custom model should be used in request."""
        mock_urlopen.return_value = mock_response(sample_openai_response)
        
        provider = OpenAIProvider(api_key="test-key")
        provider.complete("Hello", model="gpt-4")
        
        # Verify the request was made
        mock_urlopen.assert_called_once()
    
    @patch('urllib.request.urlopen')
    def test_complete_json(self, mock_urlopen, mock_response):
        """complete_json should parse JSON responses."""
        response = {
            "choices": [{"message": {"content": '{"status": "ok"}'}}]
        }
        mock_urlopen.return_value = mock_response(response)
        
        provider = OpenAIProvider(api_key="test-key")
        result = provider.complete_json("Return JSON")
        
        assert result == {"status": "ok"}
    
    def test_name_property(self):
        """Provider name should be 'openai'."""
        provider = OpenAIProvider(api_key="test-key")
        assert provider.name == "openai"


class TestOpenWebUIProvider:
    """Test Open WebUI / OpenAI-compatible LLM provider."""
    
    def test_no_endpoint_returns_none(self):
        """Provider without endpoint should return None."""
        provider = OpenWebUIProvider(endpoint=None, token="test")
        
        result = provider.complete("Hello")
        
        assert result is None
    
    def test_no_token_returns_none(self):
        """Provider without token should return None."""
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token=None)
        
        result = provider.complete("Hello")
        
        assert result is None
    
    @patch('urllib.request.urlopen')
    def test_complete_success(self, mock_urlopen, mock_response):
        """Successful completion should return text."""
        response = {
            "choices": [{"message": {"content": "Hello from OpenWebUI!"}}]
        }
        mock_urlopen.return_value = mock_response(response)
        
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="test-key")
        result = provider.complete("Hello")
        
        assert result == "Hello from OpenWebUI!"
    
    def test_name_property(self):
        """Provider name should be 'openwebui'."""
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="test-key")
        assert provider.name == "openwebui"
    
    def test_default_model(self):
        """Should have sensible default model."""
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="test-key")
        assert provider.default_model is not None
    
    def test_custom_model(self):
        """Should accept custom model."""
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="test-key", model="llama3:70b")
        assert provider.default_model == "llama3:70b"

    @patch('urllib.request.urlopen')
    def test_connection_error_trips_breaker(self, mock_urlopen):
        """A connection-level failure should short-circuit subsequent calls
        instead of burning a full timeout on each one."""
        import urllib.error
        mock_urlopen.side_effect = urllib.error.URLError("connection timed out")

        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="test-key")
        assert provider.complete("Hello") is None
        assert mock_urlopen.call_count == 1

        # Breaker open: no network attempt on the next calls.
        assert provider.complete("Hello again") is None
        assert provider.complete_json("Hello json") is None
        assert mock_urlopen.call_count == 1

    @patch('urllib.request.urlopen')
    def test_http_error_does_not_trip_breaker(self, mock_urlopen):
        """An HTTP status error means the server is reachable — later calls
        should still go out."""
        import urllib.error
        mock_urlopen.side_effect = urllib.error.HTTPError(
            "https://api.test.com", 500, "boom", {}, None)

        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="test-key")
        assert provider.complete("Hello") is None
        assert provider.complete("Hello again") is None
        assert mock_urlopen.call_count == 2

    @patch('urllib.request.urlopen')
    def test_read_timeout_does_not_trip_breaker(self, mock_urlopen):
        """The backend accepted the request but answered too slowly: a
        per-call failure, not an outage — the next call must still go out."""
        import socket
        mock_urlopen.side_effect = socket.timeout("The read operation timed out")

        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="test-key")
        assert provider.complete_json("slow") is None
        assert provider.is_available()
        assert provider.complete("slow again") is None
        assert provider.complete_json("and again") is None
        assert mock_urlopen.call_count == 3

    @patch('urllib.request.urlopen')
    def test_builtin_timeouterror_does_not_trip_breaker(self, mock_urlopen):
        """http.client raises the builtin TimeoutError on 3.10+."""
        mock_urlopen.side_effect = TimeoutError("timed out")

        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="test-key")
        assert provider.complete_json("slow") is None
        assert provider.complete_json("slow") is None
        assert mock_urlopen.call_count == 2
        assert provider.is_available()

    @patch('urllib.request.urlopen')
    def test_connect_timeout_still_trips_breaker(self, mock_urlopen):
        """A timeout during connect arrives wrapped in URLError — the host
        never answered, which is the outage the breaker exists for."""
        import socket
        import urllib.error
        mock_urlopen.side_effect = urllib.error.URLError(socket.timeout("timed out"))

        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="test-key")
        assert provider.complete_json("x") is None
        assert not provider.is_available()
        assert provider.complete_json("y") is None
        assert mock_urlopen.call_count == 1

    @patch('urllib.request.urlopen')
    def test_breaker_closes_after_cooldown(self, mock_urlopen, mock_response):
        """After the cooldown the breaker resets and calls go out again."""
        import urllib.error
        mock_urlopen.side_effect = urllib.error.URLError("connection refused")

        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="test-key")
        assert provider.complete("Hello") is None

        provider._down_until = 0  # simulate cooldown expiry
        response = {"choices": [{"message": {"content": "back!"}}]}
        mock_urlopen.side_effect = None
        mock_urlopen.return_value = mock_response(response)
        assert provider.complete("Hello") == "back!"


class TestLLMIntegration:
    """Integration tests for LLM providers."""
    
    @pytest.mark.integration
    def test_gemini_real_api(self, real_secrets):
        """Test Gemini with real API key."""
        api_key = real_secrets.get("gemini.key")
        
        if not api_key:
            pytest.skip("Gemini API key not configured")
        
        provider = GeminiProvider(api_key=api_key)
        result = provider.complete("Say 'test successful' and nothing else.")
        
        assert result is not None
        assert "test" in result.lower() or "successful" in result.lower()
    
    @pytest.mark.integration
    def test_openai_real_api(self, openai_api_key):
        """Test OpenAI with real API key."""
        provider = OpenAIProvider(api_key=openai_api_key)
        result = provider.complete("Say 'test successful' and nothing else.")
        
        assert result is not None


class TestCursorCliProvider:
    """Test Cursor Agent CLI LLM provider."""

    def test_no_api_key_returns_none(self):
        from providers.llm.cursor_cli import CursorCliProvider
        provider = CursorCliProvider(token=None, api_key=None, binary="/usr/bin/false")
        assert provider.complete("Hello") is None

    @patch("providers.llm.cursor_cli.subprocess.run")
    def test_complete_success(self, mock_run):
        from providers.llm.cursor_cli import CursorCliProvider
        mock_run.return_value = MagicMock(returncode=0, stdout="Hello world", stderr="")
        provider = CursorCliProvider(token="oauth_test", binary="/usr/bin/agent")
        result = provider.complete("Hi")
        assert result == "Hello world"
        args = mock_run.call_args[0][0]
        env = mock_run.call_args[1]["env"]
        assert "-p" in args
        assert "composer-2.5" in args
        assert env["CURSOR_AUTH_TOKEN"] == "oauth_test"

    @patch("providers.llm.cursor_cli.subprocess.run")
    def test_web_search_uses_sandbox(self, mock_run):
        from providers.llm.cursor_cli import CursorCliProvider
        mock_run.return_value = MagicMock(returncode=0, stdout='{"ok": true}', stderr="")
        provider = CursorCliProvider(token="oauth_test", binary="/usr/bin/agent", web_search=True)
        provider.complete_json("Find POIs")
        args = mock_run.call_args[0][0]
        assert "--sandbox" in args
        assert "enabled" in args


# =============================================================================
# Reasoning effort (OpenWebUI `reasoning_effort` / chain `reasoning:` option)
# =============================================================================

def _request_body(mock_urlopen):
    """JSON body of the last urllib request handed to urlopen."""
    req = mock_urlopen.call_args[0][0]
    return json.loads(req.data.decode())


class TestOpenWebUIReasoningEffort:
    """The provider sends `reasoning_effort` only when asked, and only with a
    level the backend accepts (an unknown level would be an HTTP 400)."""

    OK = {"choices": [{"message": {"content": "27"}}],
          "usage": {"reasoning_tokens": 91}}

    @patch('urllib.request.urlopen')
    def test_default_sends_no_reasoning_field(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        provider.complete("Hello")
        assert "reasoning_effort" not in _request_body(mock_urlopen)

    @patch('urllib.request.urlopen')
    def test_call_kwarg_sets_field(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        assert provider.complete("Hello", reasoning_effort="xhigh") == "27"
        assert _request_body(mock_urlopen)["reasoning_effort"] == "xhigh"

    @patch('urllib.request.urlopen')
    def test_complete_json_sets_field(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(
            {"choices": [{"message": {"content": '{"n": 27}'}}]})
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        assert provider.complete_json("Hello", reasoning_effort="low") == {"n": 27}
        assert _request_body(mock_urlopen)["reasoning_effort"] == "low"

    @patch('urllib.request.urlopen')
    def test_constructor_default_applies(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t",
                                     reasoning_effort="medium")
        provider.complete("Hello")
        assert _request_body(mock_urlopen)["reasoning_effort"] == "medium"

    @patch('urllib.request.urlopen')
    def test_call_kwarg_overrides_constructor(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t",
                                     reasoning_effort="medium")
        provider.complete("Hello", reasoning_effort="off")
        assert "reasoning_effort" not in _request_body(mock_urlopen)

    @patch('urllib.request.urlopen')
    def test_high_is_sent(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        provider.complete("Hello", reasoning_effort="high")
        body = _request_body(mock_urlopen)
        assert body["reasoning_effort"] == "high"
        assert body["max_tokens"] == 12000

    @patch('urllib.request.urlopen')
    def test_unknown_level_is_dropped(self, mock_urlopen, mock_response):
        """There is no level `max` — drop it rather than guess."""
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        provider.complete("Hello", reasoning_effort="max")
        assert "reasoning_effort" not in _request_body(mock_urlopen)

    @patch('urllib.request.urlopen')
    def test_level_is_case_insensitive(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        provider.complete("Hello", reasoning_effort=" XHigh ")
        assert _request_body(mock_urlopen)["reasoning_effort"] == "xhigh"


class TestLLMProviderChainReasoning:
    """`reasoning:` in the chain spec reaches the provider as
    `reasoning_effort`; per-call `reasoning=` overrides it."""

    def _chain(self, llms, purpose="poi-ai"):
        from providers.llm.base import LLMProviderChain
        config = MagicMock()
        config.get.side_effect = (
            lambda key, default=None: llms if key == f"{purpose}.llms" else default)
        provider = MagicMock()
        provider.name = "openwebui"
        provider.complete.return_value = "text"
        provider.complete_json.return_value = {"ok": True}
        with patch("providers.registry.instantiate_provider", return_value=provider):
            chain = LLMProviderChain(config, MagicMock(), purpose=purpose)
        return chain, provider

    def test_parse_spec_reads_reasoning_option(self):
        chain, _ = self._chain("openwebui(model: house-model)")
        name, options = chain._parse_spec(
            "openwebui(model: house-model, web_search: true, reasoning: xhigh)")
        assert name == "openwebui"
        assert options == {"model": "house-model", "web_search": "true",
                           "reasoning": "xhigh"}

    def test_config_option_passed_to_provider(self):
        chain, provider = self._chain(
            "openwebui(model: house-model, web_search: true, reasoning: xhigh)")
        assert chain.complete("hi") == "text"
        kwargs = provider.complete.call_args.kwargs
        assert kwargs["model"] == "house-model"
        assert kwargs["web_search"] is True
        assert kwargs["reasoning_effort"] == "xhigh"

    def test_config_option_passed_for_json(self):
        chain, provider = self._chain("openwebui(model: house-model, reasoning: low)")
        assert chain.complete_json("hi") == {"ok": True}
        assert provider.complete_json.call_args.kwargs["reasoning_effort"] == "low"

    def test_unset_leaves_kwarg_out(self):
        """Default behaviour is unchanged: no reasoning kwarg at all, so
        providers that don't know the option never see it."""
        chain, provider = self._chain("openwebui(model: house-model)")
        chain.complete("hi")
        chain.complete_json("hi")
        assert "reasoning_effort" not in provider.complete.call_args.kwargs
        assert "reasoning_effort" not in provider.complete_json.call_args.kwargs

    def test_config_typo_dropped_at_startup(self, capsys):
        chain, provider = self._chain("openwebui(model: house-model, reasoning: max)")
        assert "ignoring unknown reasoning level 'max'" in capsys.readouterr().out
        chain.complete("hi")
        assert "reasoning_effort" not in provider.complete.call_args.kwargs

    def test_config_off_sends_nothing(self):
        chain, provider = self._chain("openwebui(model: house-model, reasoning: off)")
        chain.complete("hi")
        assert "reasoning_effort" not in provider.complete.call_args.kwargs

    def test_per_call_override_wins(self):
        chain, provider = self._chain("openwebui(model: house-model, reasoning: xhigh)")
        chain.complete("hi", reasoning="low")
        assert provider.complete.call_args.kwargs["reasoning_effort"] == "low"
        chain.complete_json("hi", reasoning="off")
        assert "reasoning_effort" not in provider.complete_json.call_args.kwargs

    def test_per_call_override_sets_when_config_unset(self):
        chain, provider = self._chain("openwebui(model: house-model)")
        chain.complete("hi", reasoning="medium")
        assert provider.complete.call_args.kwargs["reasoning_effort"] == "medium"

    def test_option_is_per_provider_in_chain(self):
        """Only the spec that carries `reasoning:` gets the kwarg."""
        from providers.llm.base import LLMProviderChain
        config = MagicMock()
        llms = "openwebui(model: a, reasoning: xhigh), gemini(model: b)"
        config.get.side_effect = (
            lambda key, default=None: llms if key == "poi-ai.llms" else default)
        first, second = MagicMock(), MagicMock()
        first.name, second.name = "openwebui", "gemini"
        first.complete.return_value = None   # fall through to gemini
        second.complete.return_value = "from gemini"
        with patch("providers.registry.instantiate_provider", side_effect=[first, second]):
            chain = LLMProviderChain(config, MagicMock(), purpose="poi-ai")
        assert chain.complete("hi") == "from gemini"
        assert first.complete.call_args.kwargs["reasoning_effort"] == "xhigh"
        assert "reasoning_effort" not in second.complete.call_args.kwargs


class TestOpenWebUIRequestShape:
    """OpenWebUI 0.13 answers any "local:" chat_id without a live websocket
    session with HTTP 404 "Temporary chat expired or unavailable" — every
    dashboard call failed from 2026-11-04 until the field was dropped."""

    OK = {"choices": [{"message": {"content": '{"a": 1}'}}]}

    @patch('urllib.request.urlopen')
    def test_complete_sends_no_chat_id(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        provider.complete("Hello")
        body = _request_body(mock_urlopen)
        assert "chat_id" not in body
        assert "parent_id" not in body   # parent_id: null = persist a new chat

    @patch('urllib.request.urlopen')
    def test_complete_json_sends_no_chat_id(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        assert provider.complete_json("Hello") == {"a": 1}
        body = _request_body(mock_urlopen)
        assert "chat_id" not in body
        assert "parent_id" not in body


class TestOpenWebUIEmptyContent:
    """A thinking model that runs out of budget mid-thought returns an empty
    (or null) ``content`` with the trace in ``reasoning_content``. That is a
    failed call, never an answer — and never the trace itself."""

    @staticmethod
    def _resp(content, reasoning="Let me think about the quests... {\"x\": 1}"):
        return {"choices": [{"message": {"content": content,
                                         "reasoning_content": reasoning},
                             "finish_reason": "length"}],
                "usage": {"completion_tokens_details": {"reasoning_tokens": 3999}}}

    @pytest.mark.parametrize("content", ["", None, "   ", "<think>still going"])
    @patch('urllib.request.urlopen')
    def test_complete_empty_content_is_none(self, mock_urlopen, content, mock_response):
        mock_urlopen.return_value = mock_response(self._resp(content))
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        assert provider.complete("Hello") is None
        assert provider.is_available()      # a per-call failure, not an outage

    @pytest.mark.parametrize("content", ["", None, "  \n"])
    @patch('urllib.request.urlopen')
    def test_complete_json_empty_content_is_none(self, mock_urlopen, content, mock_response):
        mock_urlopen.return_value = mock_response(self._resp(content))
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        # The trace contains parseable JSON; it must not be mistaken for the answer.
        assert provider.complete_json("Hello") is None
        assert provider.is_available()

    @patch('urllib.request.urlopen')
    def test_answer_read_from_content_not_reasoning(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self._resp('{"message": "Go!"}'))
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        assert provider.complete_json("Hello") == {"message": "Go!"}

    @patch('urllib.request.urlopen')
    def test_chain_falls_through_on_empty_content(self, mock_urlopen, mock_response):
        """An empty answer from the first chain entry tries the next one."""
        mock_urlopen.side_effect = [
            mock_response(self._resp("")),
            mock_response({"choices": [{"message": {"content": '{"ok": true}'}}]}),
        ]
        chain = LLMProviderChain.__new__(LLMProviderChain)
        p = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        chain._providers = [(p, "thinker", {}), (p, "fast", {})]
        chain._provider_names = ["openwebui", "openwebui"]
        chain.last_sources = []
        assert chain.complete_json("Hello") == {"ok": True}
        assert mock_urlopen.call_count == 2


class TestOpenWebUIBudgetOptions:
    """max_tokens:/timeout: are per-purpose chain options, like reasoning:.
    Only the purpose that sets them changes; everything else keeps 4000."""

    OK = {"choices": [{"message": {"content": '{"a": 1}'}}]}

    @patch('urllib.request.urlopen')
    def test_default_max_tokens(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        provider.complete("Hello")
        assert _request_body(mock_urlopen)["max_tokens"] == 12000
        provider.complete_json("Hello")
        assert _request_body(mock_urlopen)["max_tokens"] == 12000

    @patch('urllib.request.urlopen')
    def test_max_tokens_kwarg_sent(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        provider.complete_json("Hello", max_tokens=128000)
        assert _request_body(mock_urlopen)["max_tokens"] == 128000

    def _chain(self, spec, purpose="dungeon-master"):
        config = MagicMock()
        config.get.side_effect = lambda k, d=None: spec if k == f"{purpose}.llms" else d
        fake = MagicMock()
        fake.name = "openwebui"
        fake.complete.return_value = "ok"
        fake.complete_json.return_value = {"ok": True}
        with patch("providers.registry.instantiate_provider", return_value=fake):
            chain = LLMProviderChain(config, MagicMock(), purpose=purpose)
        return chain, fake

    def test_chain_passes_max_tokens_and_timeout_floor(self):
        chain, fake = self._chain(
            "openwebui(model: big-model, reasoning: medium, "
            "max_tokens: 128000, timeout: 1200)")
        chain.complete_json("hi", timeout=180)
        kw = fake.complete_json.call_args.kwargs
        assert kw["max_tokens"] == 128000
        assert kw["timeout"] == 1200          # option raises the caller's 180
        assert kw["reasoning_effort"] == "medium"

    def test_caller_timeout_wins_when_larger(self):
        chain, fake = self._chain("openwebui(model: m, timeout: 30)")
        chain.complete("hi", timeout=180)
        assert fake.complete.call_args.kwargs["timeout"] == 180

    def test_unset_options_not_passed(self):
        chain, fake = self._chain("openwebui(model: house-model)", purpose="layout")
        chain.complete("hi", timeout=60)
        kw = fake.complete.call_args.kwargs
        assert "max_tokens" not in kw
        assert kw["timeout"] == 60

    def test_bad_number_ignored(self):
        chain, fake = self._chain("openwebui(model: m, max_tokens: lots)")
        chain.complete("hi")
        assert "max_tokens" not in fake.complete.call_args.kwargs


class TestATalkAndAForm:
    """complete()'s turns, schema and temperature: a provider that takes them
    gets them, any other gets the talk as one text."""

    OK = {"choices": [{"message": {"content": '{"a": 1}'}}]}
    TURNS = [{"role": "assistant", "content": '{"a": 0}'}, {"role": "user", "content": "a must be 1"}]

    @patch('urllib.request.urlopen')
    def test_openwebui_sends_them(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        provider = OpenWebUIProvider(endpoint="https://api.test.com", token="t")
        assert provider.complete("Count", system="s", turns=self.TURNS,
                                 schema={"type": "object"}, temperature=0.2) == '{"a": 1}'
        body = _request_body(mock_urlopen)
        assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "user"]
        assert body["messages"][2:] == self.TURNS
        assert body["temperature"] == 0.2
        assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}

    @patch('urllib.request.urlopen')
    def test_openwebui_without_them_is_as_before(self, mock_urlopen, mock_response):
        mock_urlopen.return_value = mock_response(self.OK)
        OpenWebUIProvider(endpoint="https://api.test.com", token="t").complete("Count")
        body = _request_body(mock_urlopen)
        assert body["temperature"] == 0.7 and len(body["messages"]) == 2 and "response_format" not in body

    @staticmethod
    def _chain(spec, takes_turns):
        config = MagicMock()
        config.get.side_effect = lambda k, d=None: spec if k == "p.llms" else d
        fake = MagicMock(supports_turns=takes_turns)
        fake.name = "fake"
        fake.complete.return_value = "ok"
        with patch("providers.registry.instantiate_provider", return_value=fake):
            chain = LLMProviderChain(config, MagicMock(), purpose="p")
        chain.complete("Count", turns=TestATalkAndAForm.TURNS, schema={"type": "object"}, temperature=0.2)
        return fake.complete.call_args

    def test_a_provider_that_takes_them(self):
        call = self._chain("openwebui(model: m)", True)
        assert call.args == ("Count",)
        assert call.kwargs["turns"] == self.TURNS and call.kwargs["schema"] == {"type": "object"}
        assert call.kwargs["temperature"] == 0.2

    def test_held_false_leaves_the_schema_out(self):
        call = self._chain("openwebui(model: m, held: false)", True)
        assert "schema" not in call.kwargs and call.kwargs["turns"] == self.TURNS

    def test_any_other_gets_one_text(self):
        call = self._chain("gemini", False)
        assert call.args[0] == 'Count\n\nYour answer was:\n\n{"a": 0}\n\na must be 1'
        assert not {"turns", "schema", "temperature"} & set(call.kwargs)
