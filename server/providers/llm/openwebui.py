"""
Open WebUI LLM Provider.

Uses any OpenAI-compatible API endpoint, such as:
- Open WebUI (https://github.com/open-webui/open-webui)
- Ollama with OpenAI compatibility layer
- vLLM
- LM Studio
- LocalAI
- Any other OpenAI-compatible server
"""

import base64
import http.client
import json
import socket
import ssl
import time
import urllib.request
import urllib.error
from typing import Optional, Dict, Iterator, List

from .base import AnswerOnly, BaseLLMProvider, LLMEmptyAnswer, LLMStreamError, normalize_reasoning


def _log(msg: str) -> None:
    print(f"[openwebui] {msg}", flush=True)


# A grounding result's full page text can run to tens of KB; the excerpt we
# keep for name matching only needs the first part.
_SNIPPET_MAX = 2000


def extract_citation_sources(result) -> List[Dict]:
    """Map OpenWebUI's RAG citation ids to the search results behind them.

    With web search on, OpenWebUI wraps each retrieved page in
    ``<source id="n">`` inside the prompt and tells the model to cite
    ``[n]``. The chat-completion response carries the same pages under a
    top-level ``sources`` list (one entry per search; each has parallel
    ``document`` / ``metadata`` lists, and ``source.urls``). Ids are
    1-based positions over the flattened documents, numbered per distinct
    page in order — the same order the lists come back in (verified
    live 2026-10-17: ``Source: [1]`` pointed at ``metadata[0]``).

    Returns ``[{"id": 1, "url": ..., "title": ..., "snippet": ...}, ...]``
    in id order; empty when the response has no usable sources. ``snippet``
    is the search engine's excerpt for the page (``metadata[i].snippet``,
    else the parallel ``document[i]`` text) — the POI parser matches a
    place name against title and snippet when a bullet cites several
    results at once ("[1] [2] [3] [4]"), so the source is the page that
    actually mentions the place rather than whichever id came first.
    """
    out: List[Dict] = []
    seen = set()
    if not isinstance(result, dict):
        return out
    for entry in result.get("sources") or []:
        if not isinstance(entry, dict):
            continue
        metas = entry.get("metadata")
        docs = entry.get("document")
        docs = docs if isinstance(docs, list) else []
        urls: List[tuple] = []
        if isinstance(metas, list) and metas:
            for i, m in enumerate(metas):
                if not isinstance(m, dict):
                    continue
                url = m.get("source") or m.get("link") or m.get("url") or ""
                snippet = m.get("snippet") or (docs[i] if i < len(docs) else "") or ""
                urls.append((str(url).strip(), str(m.get("title") or "").strip(),
                             str(snippet).strip()[:_SNIPPET_MAX]))
        else:
            src = entry.get("source") if isinstance(entry.get("source"), dict) else {}
            for i, url in enumerate(src.get("urls") or []):
                snippet = docs[i] if i < len(docs) else ""
                urls.append((str(url).strip(), "", str(snippet or "").strip()[:_SNIPPET_MAX]))
        for url, title, snippet in urls:
            if not url.startswith(("http://", "https://")) or url in seen:
                continue
            seen.add(url)
            out.append({"id": len(out) + 1, "url": url, "title": title, "snippet": snippet})
    return out


class OpenWebUIProvider(BaseLLMProvider):
    """Open WebUI / OpenAI-compatible LLM provider.
    
    Works with any server that implements the OpenAI chat completions API.
    Commonly used with Open WebUI, which provides a unified interface to
    multiple LLM backends (Ollama, OpenAI, Anthropic, etc.).
    
    Configuration:
        [llm]
        openwebui_endpoint = https://your-openwebui.example.com/api/chat/completions
        openwebui_token = your-api-key-or-bearer-token
        openwebui_model = mistral:latest
    
    Usage:
        provider = OpenWebUIProvider(
            endpoint="https://your-openwebui.example.com/api/chat/completions",
            token="your-token",
            model="mistral:latest"
        )
        response = provider.complete("Hello, world!")
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": (
            "It is the way to a model and has no other use."
        ),
    }
    
    DEFAULT_MODEL = "mistral:latest"

    # After a connection-level failure (endpoint unreachable — not an HTTP
    # error status), skip further calls for this long instead of burning the
    # full timeout on each one. A degraded location sweep makes dozens of LLM
    # calls; without this a dead VPN link turns it into hours of timeouts.
    #
    # A *read* timeout does NOT trip it: the server accepted the request and
    # is generating (the SGLang backend takes 55s+ on ~10% of requests), so
    # the next call usually succeeds. Measured 2026-10-17/18: one slow
    # answer tripped the breaker and the family filter + expander retries
    # that followed within the minute were all instant Nones.
    BREAKER_COOLDOWN_SECONDS = 60

    def __init__(self, endpoint: Optional[str] = None, token: Optional[str] = None,
                 model: Optional[str] = None, web_search: bool = False,
                 reasoning_effort: Optional[str] = None):
        """Initialize Open WebUI provider.
        
        Args:
            endpoint: API endpoint URL (e.g., https://ai.example.com/api/chat/completions)
            token: Bearer token or API key for authentication
            model: Default model to use (default: mistral:latest)
            web_search: Enable web search for queries (default: False)
            reasoning_effort: Default thinking budget (low|medium|high|xhigh).
                    None = field not sent = no thinking. Usually left unset
                    here and chosen per purpose via the chain's
                    ``reasoning:`` option instead.
        """
        super().__init__(model)
        self.endpoint = endpoint
        self.token = token
        self._default_model = model or self.DEFAULT_MODEL
        self.web_search = web_search
        self.reasoning_effort = normalize_reasoning(reasoning_effort, "openwebui")
        self._down_until = 0.0

    def _effort(self, reasoning_effort: Optional[str]) -> Optional[str]:
        """Resolve the per-call reasoning effort (call arg beats default)."""
        if reasoning_effort is not None:
            return normalize_reasoning(reasoning_effort, "openwebui")
        return self.reasoning_effort

    @staticmethod
    def _reasoning_tokens(result: Dict) -> Optional[int]:
        """Reasoning-token count from the response's usage block, if any."""
        usage = result.get("usage") or {}
        tokens = usage.get("reasoning_tokens")
        if tokens is None:
            tokens = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
        return tokens

    @staticmethod
    def _answer(result: Dict):
        """(content, finish_reason, reasoning_chars) of the first choice.

        The answer is ``message.content`` only. A thinking backend returns
        its trace separately in ``reasoning_content``; when the token budget
        runs out mid-thought, ``content`` comes back empty or null while
        ``reasoning_content`` is full — that is a failed call, not an answer.
        """
        choice = (result.get("choices") or [{}])[0] or {}
        message = choice.get("message") or {}
        content = message.get("content") or ""
        reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
        return (content if isinstance(content, str) else str(content),
                choice.get("finish_reason"), len(str(reasoning)))

    def _log_empty(self, what: str, elapsed: float, result: Dict,
                   finish, reasoning_chars: int) -> None:
        _log(f"{what} EMPTY content in {elapsed:.1f}s (finish={finish}, "
             f"{self._reasoning_tokens(result) or 0} reasoning tokens, "
             f"{reasoning_chars}c reasoning_content) — treating as failure")

    def is_available(self) -> bool:
        """False while the breaker is open (endpoint recently unreachable)."""
        return time.time() >= self._down_until

    def _breaker_open(self, what: str) -> bool:
        remaining = self._down_until - time.time()
        if remaining > 0:
            _log(f"{what} skipped — endpoint marked down for another "
                 f"{remaining:.0f}s")
            return True
        return False

    @staticmethod
    def _is_read_timeout(e: Exception) -> bool:
        """True for a timeout raised while waiting for the answer.

        urllib wraps errors from the connect/send phase in URLError (so a
        connect timeout arrives as ``URLError(timeout(...))`` — the host did
        not answer at all). A bare ``socket.timeout``/``TimeoutError`` comes
        from ``getresponse()``/``read()``: the request was accepted and the
        backend is just slow. Only the latter is a per-call failure.
        """
        return (isinstance(e, (socket.timeout, TimeoutError))
                and not isinstance(e, urllib.error.URLError))

    @staticmethod
    def _backend_down(detail: str) -> bool:
        """Open WebUI answered, but the backend serving the model is gone:
        every call will fail the same way until it returns, so it is an
        outage like an unreachable host, not a per-call error."""
        return ("Server Connection Error" in detail
                or "Model not found" in detail)

    def _trip_breaker(self, what: str, elapsed: float, e: Exception) -> None:
        self._down_until = time.time() + self.BREAKER_COOLDOWN_SECONDS
        _log(f"{what} FAILED in {elapsed:.1f}s — {type(e).__name__}: {e}; "
             f"skipping LLM calls for {self.BREAKER_COOLDOWN_SECONDS}s")

    @property
    def name(self) -> str:
        return "openwebui"
    
    @property
    def default_model(self) -> str:
        return self._default_model
    
    # Output-token cap per call (reasoning trace + answer) unless the chain
    # spec sets max_tokens:. A thinking call can use all of it on the trace
    # and return an empty answer — see _answer(). 4000 was enough for a model
    # that does not think before every answer; 12000 is for one that does.
    DEFAULT_MAX_TOKENS = 12000

    # complete() takes ``images``. The chain sends a photo only to a provider
    # that says so, so family photos never reach a provider outside the house.
    supports_images = True
    # It also takes ``turns``, ``schema`` and ``temperature``
    supports_turns = True

    @staticmethod
    def _user_content(prompt: str, images: Optional[List[bytes]]):
        """The user turn: the prompt, or the prompt and pictures as parts."""
        if not images:
            return prompt
        parts: List[Dict] = [{"type": "text", "text": prompt}]
        for image in images:
            parts.append({"type": "image_url", "image_url": {
                "url": "data:image/jpeg;base64," + base64.b64encode(image).decode()}})
        return parts

    def complete(self, prompt: str, model: Optional[str] = None,
                 timeout: int = 600, web_search: Optional[bool] = None,
                 system: Optional[str] = None,
                 reasoning_effort: Optional[str] = None,
                 max_tokens: Optional[int] = None,
                 images: Optional[List[bytes]] = None,
                 turns: Optional[List[Dict]] = None,
                 schema: Optional[Dict] = None,
                 temperature: Optional[float] = None) -> Optional[str]:
        """Generate text completion using OpenAI-compatible API.

        Args:
            prompt: The prompt to complete
            model: Model to use (overrides default)
            timeout: Request timeout in seconds
            web_search: Enable web search (overrides instance default)
            system: Override the system prompt. When web search is enabled and
                    query generation is off, OpenWebUI uses the *user* message as
                    the literal search query — so keep long rules/format
                    instructions in ``system`` and pass a short, search-friendly
                    ``prompt`` as the user turn.
            reasoning_effort: Thinking budget (low|medium|high|xhigh) sent as the
                    OpenAI-style ``reasoning_effort`` field; OpenWebUI forwards
                    it to the backend, which returns the trace in a separate
                    ``reasoning_content`` field (not in ``content``). Unset =
                    the backend's default.
            max_tokens: Output-token cap (trace + answer); None =
                    DEFAULT_MAX_TOKENS.
            images: JPEG pictures to send with the prompt (the user turn
                    becomes text plus one ``image_url`` part per picture).
                    The model behind the alias must take images.
            turns: What was said after the prompt: [{"role", "content"}, ...].
            schema: The JSON Schema a server that can do it holds the answer to.
            temperature: None = 0.7.
        """
        if not self.endpoint or not self.token:
            _log(f"complete skipped — endpoint or token unset")
            return None
        if self._breaker_open("complete"):
            return None

        model = model or self._default_model
        use_web_search = web_search if web_search is not None else self.web_search
        effort = self._effort(reasoning_effort)
        prompt_len = len(prompt)
        self.last_sources = []

        t0 = time.time()
        try:
            data = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system or "You are a helpful assistant. Return only plain text, no formatting."},
                    {"role": "user", "content": self._user_content(prompt, images)},
                    *(turns or []),
                ],
                "temperature": 0.7 if temperature is None else temperature,
                # Same cap as complete_json: POI discovery now takes the raw
                # text (a markdown list, 1-6k chars) through this path.
                "max_tokens": max_tokens or self.DEFAULT_MAX_TOKENS,
                # No chat_id. It used to be "local:dashboard" (a "local:"
                # id = temporary chat, so API calls weren't saved to the
                # API user's history). OpenWebUI 0.13 (auto-upgraded
                # 2026-11-04) requires a live websocket session for those
                # and answers HTTP 404 "Temporary chat expired or
                # unavailable" without one. With no chat_id and no
                # parent_id, 0.13 neither saves the call nor rejects it
                # (checked against webui.db 2026-11-10).
            }

            # Enable OpenWebUI web search if requested
            if use_web_search:
                data["features"] = {"web_search": True}
            if effort:
                data["reasoning_effort"] = effort
            if schema:
                data["response_format"] = {"type": "json_schema",
                                           "json_schema": {"name": "answer", "schema": schema}}

            req = urllib.request.Request(
                self.endpoint,
                data=json.dumps(data).encode(),
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Content-Type": "application/json"
                },
                method="POST"
            )

            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                result = json.loads(resp.read().decode())
            elapsed = time.time() - t0

            if result and "choices" in result and result["choices"]:
                raw, finish, reasoning_chars = self._answer(result)
                text = self._clean_text(raw)
                if not text:
                    self._log_empty(f"complete({model}, reasoning={effort or 'server default'}, "
                                    f"prompt={prompt_len}c)", elapsed, result,
                                    finish, reasoning_chars)
                    return None
                # Keep the search results the answer may cite as [n] so the
                # caller can turn citation ids back into URLs.
                self.last_sources = extract_citation_sources(result)
                _log(f"complete({model}, web={use_web_search}, "
                     f"reasoning={effort or 'server default'}, prompt={prompt_len}c): "
                     f"OK in {elapsed:.1f}s ({len(text)}c response, "
                     f"{self._reasoning_tokens(result) or 0} reasoning tokens, "
                     f"{len(self.last_sources)} sources)")
                return text
            else:
                _log(f"complete({model}): unexpected response in {elapsed:.1f}s: {result}")

        except urllib.error.HTTPError as e:
            # Server answered with a status — reachable, so no breaker, unless
            # the body says the backend behind it is gone.
            elapsed = time.time() - t0
            try:
                detail = e.read().decode(errors="replace")[:300]
            except Exception:
                detail = "<unreadable>"
            _log(f"complete({model}) FAILED in {elapsed:.1f}s — "
                 f"{type(e).__name__}: {e}; body: {detail}")
            if self._backend_down(detail):
                self._trip_breaker(f"complete({model})", elapsed, e)
        except (urllib.error.URLError, OSError) as e:
            if self._is_read_timeout(e):
                # Backend accepted the request but didn't answer in time —
                # a per-call failure, the endpoint is up. Don't trip.
                _log(f"complete({model}, web={use_web_search}, "
                     f"prompt={prompt_len}c) TIMEOUT after "
                     f"{time.time() - t0:.1f}s (limit {timeout}s) — "
                     f"endpoint still considered up")
            else:
                self._trip_breaker(f"complete({model})", time.time() - t0, e)
        except Exception as e:
            elapsed = time.time() - t0
            _log(f"complete({model}) FAILED in {elapsed:.1f}s — {type(e).__name__}: {e}")

        return None

    def stream(self, prompt: str, model: Optional[str] = None,
               timeout: int = 600, web_search: Optional[bool] = None,
               system: Optional[str] = None,
               reasoning_effort: Optional[str] = None,
               max_tokens: Optional[int] = None) -> Iterator[str]:
        """The answer in pieces, as the model writes it; arguments as for complete().

        An empty piece says that the model is thinking: its trace is never
        passed on, whether it comes in a field of its own or between <think>
        tags. Closing the generator hangs up, which stops the model.

        Raises LLMStreamError where complete() returns None, and also when the
        answer stops before its end: an answer is whole only when the server
        says so (a finish_reason, or its last line, [DONE]).
        """
        if not self.endpoint or not self.token:
            raise LLMStreamError("endpoint or token unset")
        if self._breaker_open("stream"):
            raise LLMStreamError("its server did not answer a moment ago")

        model = model or self._default_model
        effort = self._effort(reasoning_effort)
        data = {
            "model": model,
            "messages": [
                {"role": "system", "content": system or "You are a helpful assistant. Return only plain text, no formatting."},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.7,
            "max_tokens": max_tokens or self.DEFAULT_MAX_TOKENS,
            "stream": True,  # and no chat_id: see complete()
        }
        if web_search if web_search is not None else self.web_search:
            data["features"] = {"web_search": True}
        if effort:
            data["reasoning_effort"] = effort
        req = urllib.request.Request(
            self.endpoint, data=json.dumps(data).encode(), method="POST",
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})

        answer, length, finish, done = AnswerOnly(), 0, None, False
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
                for chunk in self._chunks(resp):
                    if chunk is None:
                        done = True
                        break
                    if chunk.get("error") or chunk.get("detail"):
                        raise LLMStreamError(f"it says {str(chunk.get('error') or chunk['detail'])[:200]}")
                    choice = (chunk.get("choices") or [None])[0]
                    if not choice:
                        continue  # what it searched, or its count of tokens
                    said = (choice.get("delta") or choice.get("message") or {}).get("content")
                    finish = choice.get("finish_reason") or finish
                    piece = answer.add(said) if isinstance(said, str) else ""
                    length += len(piece)
                    yield piece
        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode(errors="replace")[:300]
            except Exception:
                detail = "<unreadable>"
            _log(f"stream({model}) FAILED in {time.time() - t0:.1f}s: {e}; body: {detail}")
            if self._backend_down(detail):
                self._trip_breaker(f"stream({model})", time.time() - t0, e)
            raise LLMStreamError(f"its server answered {e.code}")
        except (OSError, http.client.HTTPException) as e:
            # Before the answer began, a server that cannot be reached; after it, a lost line
            if isinstance(e, urllib.error.URLError):
                self._trip_breaker(f"stream({model})", time.time() - t0, e)
            raise LLMStreamError("it went quiet" if self._is_read_timeout(e) else f"the line was lost ({type(e).__name__})")

        if rest := answer.rest():
            length += len(rest)
            yield rest
        if finish == "length":
            raise (LLMStreamError if length else LLMEmptyAnswer)("it came to its limit of tokens")
        if not finish and not done:
            raise LLMStreamError("the line ended in the middle")
        if not length:
            raise LLMEmptyAnswer("it finished and said nothing")
        _log(f"stream({model}, reasoning={effort or 'server default'}, prompt={len(prompt)}c): "
             f"OK in {time.time() - t0:.1f}s ({length}c response)")

    @staticmethod
    def _chunks(resp) -> Iterator[Optional[Dict]]:
        """The objects of a streamed answer; None for its last line. A server
        that does not stream answers with one object, the whole of it."""
        if "event-stream" not in (resp.headers.get("Content-Type") or ""):
            try:
                whole = json.loads(resp.read())
            except ValueError:
                raise LLMStreamError("its server's answer is no JSON")
            yield whole if isinstance(whole, dict) else {}
            yield None
            return
        for line in resp:
            field, _, value = line.decode(errors="replace").strip().partition(":")
            if field != "data":
                continue  # a comment that keeps the line open, or an event's name
            value = value.strip()
            if value == "[DONE]":
                yield None
                return
            try:
                chunk = json.loads(value)
            except ValueError:
                continue
            if isinstance(chunk, dict):
                yield chunk

    def complete_json(self, prompt: str, model: Optional[str] = None,
                      timeout: int = 600, web_search: Optional[bool] = None,
                      system: Optional[str] = None,
                      reasoning_effort: Optional[str] = None,
                      max_tokens: Optional[int] = None) -> Optional[Dict]:
        """Generate JSON completion using OpenAI-compatible API.

        Uses longer timeout for JSON generation as local models may be slower.

        Args:
            prompt: The prompt to complete
            model: Model to use (overrides default)
            timeout: Request timeout in seconds
            web_search: Enable web search (overrides instance default)
            system: Override the system prompt. With web search on and query
                    generation off, OpenWebUI searches the *user* message
                    verbatim — put rules/JSON-format instructions here and pass a
                    short, search-friendly ``prompt``.
            reasoning_effort: Thinking budget (low|medium|high|xhigh); see complete().
            max_tokens: Output-token cap; None = DEFAULT_MAX_TOKENS.
        """
        if not self.endpoint or not self.token:
            _log(f"complete_json skipped — endpoint or token unset")
            return None
        if self._breaker_open("complete_json"):
            return None

        model = model or self._default_model
        use_web_search = web_search if web_search is not None else self.web_search
        effort = self._effort(reasoning_effort)
        prompt_len = len(prompt)
        self.last_sources = []

        t0 = time.time()
        try:
            data = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system or "You are a helpful assistant. Return only valid JSON, no markdown."},
                    {"role": "user", "content": prompt}
                ],
                "temperature": 0.8,
                "max_tokens": max_tokens or self.DEFAULT_MAX_TOKENS,
                # No chat_id. It used to be "local:dashboard" (a "local:"
                # id = temporary chat, so API calls weren't saved to the
                # API user's history). OpenWebUI 0.13 (auto-upgraded
                # 2026-11-04) requires a live websocket session for those
                # and answers HTTP 404 "Temporary chat expired or
                # unavailable" without one. With no chat_id and no
                # parent_id, 0.13 neither saves the call nor rejects it
                # (checked against webui.db 2026-11-10).
            }

            # Enable OpenWebUI web search if requested
            if use_web_search:
                data["features"] = {"web_search": True}
            if effort:
                data["reasoning_effort"] = effort

            req = urllib.request.Request(
                self.endpoint,
                data=json.dumps(data).encode(),
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Content-Type": "application/json"
                },
                method="POST"
            )

            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                result = json.loads(resp.read().decode())
            elapsed = time.time() - t0

            if result and "choices" in result and result["choices"]:
                text, finish, reasoning_chars = self._answer(result)
                if not self._strip_reasoning(text).strip():
                    self._log_empty(f"complete_json({model}, reasoning={effort or 'server default'}, "
                                    f"prompt={prompt_len}c)", elapsed, result,
                                    finish, reasoning_chars)
                    return None
                self.last_sources = extract_citation_sources(result)
                parsed = self._extract_json(text)
                _log(f"complete_json({model}, web={use_web_search}, "
                     f"reasoning={effort or 'server default'}, prompt={prompt_len}c): "
                     f"OK in {elapsed:.1f}s "
                     f"({len(text)}c → {type(parsed).__name__ if parsed is not None else 'None'}, "
                     f"{self._reasoning_tokens(result) or 0} reasoning tokens)")
                return parsed
            else:
                _log(f"complete_json({model}): unexpected response in {elapsed:.1f}s: {result}")

        except urllib.error.HTTPError as e:
            # Server answered with a status — reachable, so no breaker, unless
            # the body says the backend behind it is gone.
            elapsed = time.time() - t0
            try:
                detail = e.read().decode(errors="replace")[:300]
            except Exception:
                detail = "<unreadable>"
            _log(f"complete_json({model}, web={use_web_search}, "
                 f"prompt={prompt_len}c) FAILED in {elapsed:.1f}s — "
                 f"{type(e).__name__}: {e}; body: {detail}")
            if self._backend_down(detail):
                self._trip_breaker(f"complete_json({model})", elapsed, e)
        except (urllib.error.URLError, OSError) as e:
            if self._is_read_timeout(e):
                _log(f"complete_json({model}, web={use_web_search}, "
                     f"prompt={prompt_len}c) TIMEOUT after "
                     f"{time.time() - t0:.1f}s (limit {timeout}s) — "
                     f"endpoint still considered up")
            else:
                self._trip_breaker(f"complete_json({model})", time.time() - t0, e)
        except Exception as e:
            elapsed = time.time() - t0
            _log(f"complete_json({model}) FAILED in {elapsed:.1f}s — "
                 f"{type(e).__name__}: {e}")

        return None
