"""
Base classes and utilities for LLM providers.
"""

import json
import os
import re
from contextlib import closing
from typing import Optional, Dict, Iterator, List, Tuple

from ..interfaces import LLMProvider


# Levels of the ``reasoning_effort`` field that a backend behind OpenWebUI
# takes. Unknown values are dropped (with a warning) rather than sent. Some
# models always think: there is no "off", and leaving the field out gives the
# backend's own default.
REASONING_LEVELS = ("low", "medium", "high", "xhigh")


class LLMStreamError(Exception):
    """A model's answer that did not come, or not to its end; the text says why."""


class LLMEmptyAnswer(LLMStreamError):
    """The model finished and had said nothing."""


class AnswerOnly:
    """Takes the thinking (<think> ... </think>) out of an answer that comes in
    pieces cut anywhere, a tag's middle included."""

    _TAG = re.compile(r"<(/?)think(?:ing)?>", re.IGNORECASE)

    def __init__(self):
        self._held = ""  # what may be the beginning of a tag
        self._thinking = False

    def add(self, piece: str) -> str:
        """What of the answer is certain with this piece."""
        self._held += piece
        out = ""
        while tag := self._TAG.search(self._held):
            closes = bool(tag.group(1))
            if closes and not self._thinking:
                # What came before it was no answer, and may have been shown
                raise LLMStreamError("its thinking came unmarked, as its answer")
            if not self._thinking:
                out += self._held[:tag.start()]
            self._held = self._held[tag.end():]
            self._thinking = not closes
        at = self._held.rfind("<")
        begun = self._held[at:].lower() if at >= 0 else ""
        keep = len(begun) if begun and ("<thinking>".startswith(begun) or "</thinking>".startswith(begun)) else 0
        cut = len(self._held) - keep
        if not self._thinking:
            out += self._held[:cut]
        self._held = self._held[cut:]
        return out

    def rest(self) -> str:
        """What was held back and turned out to be no tag."""
        return "" if self._thinking else self._held


def normalize_reasoning(value, where: str = "llm"):
    """Return a valid reasoning level, or None (unset / explicitly off).

    ``off``/``none``/empty mean "don't send the field"; an unknown level is
    logged and treated the same way so a config typo degrades to the
    pre-option behaviour instead of a 400 on every call.
    """
    if value is None:
        return None
    level = str(value).strip().lower()
    if level in ("", "off", "none", "false"):
        return None
    if level not in REASONING_LEVELS:
        print(f"[{where}] ignoring unknown reasoning level {value!r} "
              f"(expected one of {', '.join(REASONING_LEVELS)})", flush=True)
        return None
    return level


class BaseLLMProvider(LLMProvider):
    """Base class with common functionality for LLM providers."""
    
    def __init__(self, model: Optional[str] = None):
        """Initialize with optional default model override."""
        self._model = model
        # Search results behind the most recent answer, when the backend
        # exposes them (OpenWebUI web search): [{"id", "url", "title"}, ...]
        # in citation-id order. Empty for providers that don't ground.
        self.last_sources: List[Dict] = []
    
    @property
    def default_model(self) -> Optional[str]:
        """Return configured model or class default."""
        return self._model

    def is_available(self) -> bool:
        """Is a call worth making right now?

        Providers with a circuit breaker (OpenWebUI) return False while it
        is open, so callers that retry a bad answer can skip the retry
        instead of getting an instant None back from the open breaker.
        """
        return True

    def _strip_reasoning(self, text: str) -> str:
        """Drop <think>/<thinking> blocks emitted by reasoning models.

        The trace would otherwise leak into displayed text, and its braces
        confuse _extract_json's prose fallback. An unclosed tag (truncated
        response) drops everything after it — the answer never arrived.
        """
        if not text or "<think" not in text.lower():
            return text
        text = re.sub(r"<think(?:ing)?>.*?</think(?:ing)?>", "", text,
                      flags=re.IGNORECASE | re.DOTALL)
        text = re.sub(r"<think(?:ing)?>.*", "", text,
                      flags=re.IGNORECASE | re.DOTALL)
        return text.strip()

    def _extract_json(self, text: str) -> Optional[Dict]:
        """Extract JSON from text, handling markdown code blocks and prose.

        Small models often wrap the JSON in explanation text ("Here are the
        results: [...] Hope this helps!") — fall back to slicing from the
        first bracket to the last matching one before giving up.
        """
        if not text:
            return None
        text = self._strip_reasoning(text)
        try:
            if "```json" in text:
                text = text.split("```json")[1].split("```")[0]
            elif "```" in text:
                text = text.split("```")[1].split("```")[0]
            return json.loads(text.strip())
        except (json.JSONDecodeError, IndexError):
            pass
        # Prose fallback: first [ ... last ] (array), then first { ... last }
        for open_c, close_c in (("[", "]"), ("{", "}")):
            start = text.find(open_c)
            end = text.rfind(close_c)
            if start != -1 and end > start:
                try:
                    return json.loads(text[start:end + 1])
                except json.JSONDecodeError:
                    continue
        return None
    
    def _clean_text(self, text: str) -> str:
        """Clean text output by removing markdown formatting."""
        if not text:
            return ""
        text = self._strip_reasoning(text).strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0]
        return text.strip().strip('"').strip("'")


#: What a model's command line is told of the server's environment. Its prompt
#: holds text from outside, so the rest stays here, the DASHBOARD_ secrets first.
_CLI_ENVIRONMENT = {
    "PATH", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TZ", "TMPDIR",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS",
}


def cli_environment(**own: str) -> Dict[str, str]:
    """The environment to run a model's command line in, with its ``own`` key."""
    kept = {name: value for name, value in os.environ.items()
            if name in _CLI_ENVIRONMENT or name.startswith(("LC_", "XDG_"))}
    return {**kept, "HOME": os.path.expanduser("~"), **own}


def llm_available(providers) -> bool:
    """True unless every given provider reports itself unavailable.

    Accepts a single provider or a list; anything without ``is_available``
    (test doubles, third-party providers) counts as available.
    """
    if providers is None:
        return True
    if not isinstance(providers, (list, tuple)):
        providers = [providers]
    if not providers:
        return True
    for p in providers:
        fn = getattr(p, "is_available", None)
        try:
            if not callable(fn) or fn():
                return True
        except Exception:
            return True
    return False


def _int_option(options: Dict, key: str) -> Optional[int]:
    """A positive int chain option (``max_tokens: 128000``), else None."""
    raw = options.get(key)
    if raw in (None, ""):
        return None
    try:
        value = int(str(raw).replace("_", "").strip())
    except ValueError:
        print(f"[llm-chain] ignoring non-numeric {key}: {raw!r}", flush=True)
        return None
    return value if value > 0 else None


def as_one_text(prompt: str, turns: List[Dict]) -> str:
    """A talk in one text, for a model that is asked with no memory of the last."""
    said = [prompt]
    for turn in turns:
        said.append(f"Your answer was:\n\n{turn['content']}" if turn["role"] == "assistant" else turn["content"])
    return "\n\n".join(said)


def _sources_of(provider) -> List[Dict]:
    """The provider's last_sources as a list, or [] if it has none."""
    sources = getattr(provider, "last_sources", None)
    return list(sources) if isinstance(sources, list) else []


class LLMProviderChain(LLMProvider):
    """LLM provider chain that implements LLMProvider interface.
    
    Reads config to determine which providers to use and in what order.
    Tries each provider until one succeeds (fallback pattern).
    
    Config:
        [poi-ai]
        llms = openwebui(model: mistral), gemini(model: gemini-2.5-flash)
        
        [description-expander]
        llms = openwebui(model: mistral)

    Per-provider options (inside the parentheses):
        model: <name>            model to request
        web_search: true         OpenWebUI server-side web search
        reasoning: low|medium|high|xhigh
                                 OpenWebUI reasoning effort (thinking budget);
                                 unset = field not sent (the backend's
                                 default), see REASONING_LEVELS
        max_tokens: <n>          OpenWebUI output-token cap (trace + answer);
                                 unset = provider default (12000)
        timeout: <seconds>       per-call timeout floor for this purpose; the
                                 caller's timeout applies when it is larger.
                                 Set it with a big max_tokens — generation
                                 runs ~35 tokens/s, so time, not context, is
                                 what bounds a long thinking call
        held: false              do not send an answer's JSON schema to this
                                 server (complete()'s ``schema``): for one that
                                 refuses it
    
    Usage:
        chain = LLMProviderChain(config, secrets, purpose="poi-ai")
        result = chain.complete_json(prompt)
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": (
            "It is the way to a model: it asks each configured one in turn."
        ),
    }
    
    def __init__(self, config, secrets, purpose: str = "default"):
        """Initialize the chain from config.
        
        Args:
            config: ConfigProvider for settings
            secrets: SecretsProvider for credentials
            purpose: The LLM purpose (poi-ai, description-expander, etc.)
        """
        from ..registry import instantiate_provider
        
        self._providers: List[Tuple[LLMProvider, Optional[str], Dict]] = []  # (provider, model, options)
        self._provider_names: List[str] = []
        # Mirrors the answering provider's last_sources after each call.
        self.last_sources: List[Dict] = []
        
        # Read sources from config based on purpose
        if purpose != "default":
            sources = config.get(f"{purpose}.llms")
        else:
            sources = None
        
        if not sources:
            sources = config.get("llm.providers", "gemini")
        
        for spec in self._split_providers(sources):
            spec = spec.strip()
            if not spec:
                continue

            # Parse provider(options) format
            name, options = self._parse_spec(spec)
            model = options.get("model")
            if "reasoning" in options:
                # Validate once at startup so a typo shows up in the log
                # immediately rather than as a 400 on the first call.
                options["reasoning"] = normalize_reasoning(
                    options["reasoning"], where=f"llm-chain:{purpose}")

            provider = instantiate_provider("llm", name, secrets, config)
            if provider:
                self._providers.append((provider, model, options))
                self._provider_names.append(name)

        # No implicit fallbacks — chains are exactly what the config says.
        # Add Gemini (or any other provider) explicitly in dashboard.conf if
        # you want it as a fallback for a given purpose.
    
    def _split_providers(self, sources: str) -> List[str]:
        """Split provider specs on commas, respecting parentheses.
        
        'openwebui(model: x, opt: y), gemini' -> ['openwebui(model: x, opt: y)', 'gemini']
        """
        result = []
        current = []
        depth = 0
        
        for char in sources:
            if char == '(':
                depth += 1
                current.append(char)
            elif char == ')':
                depth -= 1
                current.append(char)
            elif char == ',' and depth == 0:
                result.append(''.join(current))
                current = []
            else:
                current.append(char)
        
        if current:
            result.append(''.join(current))
        
        return result
    
    def _parse_spec(self, spec: str) -> Tuple[str, Dict]:
        """Parse provider(key: value, key: value) format."""
        spec = spec.strip()
        match = re.match(r'^([a-zA-Z0-9_-]+)\s*\((.+)\)$', spec)
        if match:
            name = match.group(1)
            options_str = match.group(2)
            options = {}
            for pair in options_str.split(','):
                if ':' in pair:
                    key, value = pair.split(':', 1)
                    options[key.strip()] = value.strip()
            return name, options
        return spec, {}
    
    @property
    def name(self) -> str:
        return f"chain({','.join(self._provider_names)})"
    
    @property
    def default_model(self) -> Optional[str]:
        """Return first provider's model."""
        if self._providers:
            return self._providers[0][1]
        return None

    def is_available(self) -> bool:
        """True if any provider in the chain would accept a call now."""
        return llm_available(self._providers and
                             [p for p, _m, _o in self._providers])
    
    @staticmethod
    def _call_kwargs(options: Dict, model: Optional[str],
                     provider_model: Optional[str], timeout: int,
                     system: Optional[str], web_search: Optional[bool],
                     reasoning: Optional[str]) -> Dict:
        """Build the per-call kwargs for one provider in the chain.

        Per-call overrides win; otherwise the provider's config options
        apply. Keys are only added when set, so providers that don't know
        an option never see it.
        """
        opt_timeout = _int_option(options, "timeout")
        if opt_timeout:
            timeout = max(timeout, opt_timeout)
        kwargs = {"model": model or provider_model, "timeout": timeout}
        opt_max_tokens = _int_option(options, "max_tokens")
        if opt_max_tokens:
            kwargs["max_tokens"] = opt_max_tokens
        if system is not None:
            kwargs["system"] = system
        if web_search is not None:
            kwargs["web_search"] = web_search
        elif options.get("web_search", "").lower() in ("true", "1", "yes"):
            kwargs["web_search"] = True
        if reasoning is not None:
            effort = normalize_reasoning(reasoning, where="llm-chain")
        else:
            effort = options.get("reasoning")
        if effort:
            kwargs["reasoning_effort"] = effort
        return kwargs

    def complete(self, prompt: str, model: Optional[str] = None,
                 timeout: int = 600, system: Optional[str] = None,
                 web_search: Optional[bool] = None,
                 reasoning: Optional[str] = None,
                 images: Optional[List[bytes]] = None,
                 turns: Optional[List[Dict]] = None,
                 schema: Optional[Dict] = None,
                 temperature: Optional[float] = None) -> Optional[str]:
        """Try each provider until one succeeds.

        Args:
            system: Optional system prompt override (see provider docs — with
                    web search on, the *user* prompt is the literal search query,
                    so long instructions belong here).
            web_search: Explicit per-call override. None → use the provider's
                        config option; True/False → force on/off for this call
                        (e.g. classification calls pass False so their long
                        prompts aren't sent to the search engine verbatim).
            reasoning: Explicit per-call reasoning effort (low|medium|high|xhigh,
                       or "off"). None → the provider's ``reasoning:`` config
                       option; without one the server picks (low).
            images: JPEG pictures to send with the prompt. Only a provider
                    with ``supports_images`` is asked (OpenWebUI, the
                    household's own server); the others are passed over, so a
                    photo never goes to an outside service through this chain.
            turns: What was said after the prompt, [{"role": "assistant" |
                    "user", "content"}, ...], the last one the user's.
            schema: The JSON Schema the answer is to have.
            temperature: How freely it answers; None = the provider's own.
                    These three go to a provider with ``supports_turns``; any
                    other gets the talk as one text, and the caller checks the
                    answer in any case.
        """
        self.last_sources = []
        for provider, provider_model, options in self._providers:
            if images and not getattr(provider, "supports_images", False):
                continue
            try:
                kwargs = self._call_kwargs(options, model, provider_model,
                                           timeout, system, web_search,
                                           reasoning)
                if images:
                    kwargs["images"] = images
                said = prompt
                if getattr(provider, "supports_turns", False):
                    held = options.get("held", "").lower() not in ("false", "0", "no")
                    more = {"turns": turns, "schema": schema if held else None, "temperature": temperature}
                    kwargs.update({key: value for key, value in more.items() if value is not None})
                elif turns:
                    said = as_one_text(prompt, turns)
                result = provider.complete(said, **kwargs)
                if result:
                    self.last_sources = _sources_of(provider)
                    return result
            except Exception as e:
                print(f"[llm-chain] {provider.name} complete failed: {e}", flush=True)
                continue
        return None
    
    @property
    def has_model(self) -> bool:
        """Whether any model is set up for this purpose."""
        return bool(self._providers)

    def stream(self, prompt: str, model: Optional[str] = None,
               timeout: int = 600, system: Optional[str] = None,
               web_search: Optional[bool] = None,
               reasoning: Optional[str] = None) -> Iterator[str]:
        """The answer in pieces, as the model writes it. An empty piece means that
        it is there and still thinking. Close the generator to stop the model.

        The next provider is asked only while nothing of an answer has come. One
        with no ``stream`` of its own gives its whole answer as one piece.
        Raises LLMStreamError where no answer comes, or it stops before its end.
        """
        failed = LLMStreamError("no model is set up")
        for provider, provider_model, options in self._providers:
            kwargs = self._call_kwargs(options, model, provider_model,
                                       timeout, system, web_search, reasoning)
            began = False
            try:
                if not hasattr(provider, "stream"):
                    text = provider.complete(prompt, **kwargs)
                    if not text:
                        raise LLMStreamError("it did not answer")
                    began = True
                    yield text
                    return
                with closing(provider.stream(prompt, **kwargs)) as pieces:
                    for piece in pieces:
                        began = began or bool(piece)
                        yield piece
                return
            except Exception as e:
                print(f"[llm-chain] {provider.name} stream failed: {e}", flush=True)
                failed = e if isinstance(e, LLMStreamError) else LLMStreamError(f"{type(e).__name__}: {e}")
                if began:
                    break
        raise failed

    # Default for ungrounded structured calls (family filter, description
    # expander). 60s lost ~3% of calls overnight 2026-10-17 to the backend's
    # slow tail (68 of 606 requests over 55s). Raised 120 -> 600 on
    # 2026-11-17 (user decision): a slow answer beats a lost one.
    DEFAULT_JSON_TIMEOUT = 600

    def complete_json(self, prompt: str, model: Optional[str] = None,
                      timeout: int = DEFAULT_JSON_TIMEOUT,
                      system: Optional[str] = None,
                      web_search: Optional[bool] = None,
                      reasoning: Optional[str] = None) -> Optional[Dict]:
        """Try each provider until one returns valid JSON.

        Args:
            system: Optional system prompt override (see complete()).
            web_search: Explicit per-call override; None → config option.
            reasoning: Explicit per-call reasoning effort; None → config option.
        """
        self.last_sources = []
        for provider, provider_model, options in self._providers:
            try:
                kwargs = self._call_kwargs(options, model, provider_model,
                                           timeout, system, web_search,
                                           reasoning)
                result = provider.complete_json(prompt, **kwargs)
                if result:
                    self.last_sources = _sources_of(provider)
                    return result
            except Exception as e:
                print(f"[llm-chain] {provider.name} complete_json failed: {e}", flush=True)
                continue
        return None
