"""
Claude Code CLI LLM Provider.

Runs the locally-installed `claude` CLI in headless mode (`claude -p`) with
the user's Claude subscription (long-lived OAuth token from
`claude setup-token`). When web_search is enabled the CLI's server-side
WebSearch tool grounds the completion in live Google-quality results — this
replaces the OpenWebUI/SearXNG round-trip for grounded POI discovery.

Configuration:
    secrets.conf:
        claude.oauth_token = sk-ant-oat01-...

    dashboard.conf:
        [poi-ai]
        llms = claude-cli(model: sonnet, web_search: true), openwebui(model: my-model, web_search: true)

Unlike the HTTP providers there is no endpoint: each call spawns a short-lived
`claude` process. Startup overhead is ~1-2s and a grounded call typically runs
15-40s, so keep timeouts generous.
"""

import os
import subprocess
from typing import Optional, Dict

from .base import BaseLLMProvider, cli_environment


class ClaudeCliProvider(BaseLLMProvider):
    """LLM provider that shells out to the Claude Code CLI."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": (
            "It is the way to a model and has no other use."
        ),
    }

    DEFAULT_MODEL = "sonnet"
    BINARY_CANDIDATES = (
        "/home/dashboard/.local/bin/claude",
        "/root/.local/bin/claude",
        "/usr/local/bin/claude",
    )

    def __init__(self, oauth_token: Optional[str] = None,
                 model: Optional[str] = None, binary: Optional[str] = None,
                 web_search: bool = False):
        super().__init__(model)
        self.oauth_token = oauth_token
        self._default_model = model or self.DEFAULT_MODEL
        self.web_search = web_search
        self.binary = binary or self._find_binary()

    @staticmethod
    def _find_binary() -> Optional[str]:
        import shutil
        found = shutil.which("claude")
        if found:
            return found
        for candidate in ClaudeCliProvider.BINARY_CANDIDATES:
            if os.path.exists(candidate):
                return candidate
        return None

    @property
    def name(self) -> str:
        return "claude-cli"

    @property
    def default_model(self) -> str:
        return self._default_model

    def _run(self, prompt: str, model: Optional[str], timeout: int,
             system: Optional[str], web_search: Optional[bool]) -> Optional[str]:
        if not self.binary or not self.oauth_token:
            return None

        use_web_search = web_search if web_search is not None else self.web_search

        cmd = [self.binary, "-p", prompt, "--model", model or self._default_model]
        if system:
            cmd += ["--append-system-prompt", system]
        if use_web_search:
            cmd += ["--allowedTools", "WebSearch"]

        env = cli_environment(CLAUDE_CODE_OAUTH_TOKEN=self.oauth_token)
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout,
                env=env, cwd=env["HOME"],
            )
        except subprocess.TimeoutExpired:
            print(f"[ClaudeCLI] timed out after {timeout}s")
            return None

        if proc.returncode != 0:
            print(f"[ClaudeCLI] exited {proc.returncode}: {proc.stderr.strip()[:300]}")
            return None
        return proc.stdout.strip() or None

    def complete(self, prompt: str, model: Optional[str] = None,
                 timeout: int = 120, web_search: Optional[bool] = None,
                 system: Optional[str] = None) -> Optional[str]:
        """Generate a text completion via `claude -p`."""
        text = self._run(prompt, model, timeout, system, web_search)
        return self._clean_text(text) if text else None

    def complete_json(self, prompt: str, model: Optional[str] = None,
                      timeout: int = 180, web_search: Optional[bool] = None,
                      system: Optional[str] = None) -> Optional[Dict]:
        """Generate a JSON completion via `claude -p`."""
        json_system = system or "Return only valid JSON, no markdown."
        text = self._run(prompt, model, timeout, json_system, web_search)
        return self._extract_json(text) if text else None
