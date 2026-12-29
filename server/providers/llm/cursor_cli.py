"""
Cursor Agent CLI LLM Provider.

Runs the locally-installed Cursor Agent CLI in headless mode
(`agent -p --trust`) with a Cursor API key from the dashboard Integrations
page. When web_search is enabled the agent may use its built-in web tools to
ground POI discovery in live results.

Configuration:
    secrets.conf:
        cursor.auth_token = ...   # the accessToken from `agent login`

    dashboard.conf:
        [poi-ai]
        llms = cursor-cli(model: composer-2.5, web_search: true), openwebui(...)

Each call spawns a short-lived `agent` process (~2-5s startup; grounded calls
often 20-60s). Use generous timeouts.
"""

import os
import subprocess
from typing import Optional, Dict

from .base import BaseLLMProvider, cli_environment


class CursorCliProvider(BaseLLMProvider):
    """LLM provider that shells out to the Cursor Agent CLI."""

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": (
            "It is the way to a model and has no other use."
        ),
    }

    DEFAULT_MODEL = "composer-2.5"
    BINARY_CANDIDATES = (
        "/home/dashboard/.local/bin/agent",
        "/home/dashboard/.local/bin/cursor-agent",
        "/root/.local/bin/agent",
        "/root/.local/bin/cursor-agent",
        "/usr/local/bin/agent",
    )

    def __init__(self, token: Optional[str] = None,
                 api_key: Optional[str] = None,
                 model: Optional[str] = None, binary: Optional[str] = None,
                 web_search: bool = False):
        super().__init__(model)
        self.auth_token = token
        self.api_key = api_key
        self._default_model = model or self.DEFAULT_MODEL
        self.web_search = web_search
        self.binary = binary or self._find_binary()

    @staticmethod
    def _find_binary() -> Optional[str]:
        import shutil
        for name in ("agent", "cursor-agent"):
            found = shutil.which(name)
            if found:
                return found
        for candidate in CursorCliProvider.BINARY_CANDIDATES:
            if os.path.exists(candidate):
                return candidate
        return None

    @property
    def name(self) -> str:
        return "cursor-cli"

    @property
    def default_model(self) -> str:
        return self._default_model

    def _run(self, prompt: str, model: Optional[str], timeout: int,
             system: Optional[str], web_search: Optional[bool]) -> Optional[str]:
        if not self.binary or not (self.auth_token or self.api_key):
            return None

        use_web_search = web_search if web_search is not None else self.web_search
        full_prompt = prompt
        if system:
            full_prompt = f"{system}\n\n{prompt}"

        cmd = [
            self.binary, "-p", "--trust", "--output-format", "text",
            "--model", model or self._default_model,
        ]
        if use_web_search:
            # Full agent mode with sandbox keeps web tools but blocks file writes.
            cmd += ["--sandbox", "enabled"]
        else:
            cmd += ["--mode", "ask"]
        cmd.append(full_prompt)

        env = cli_environment(**({"CURSOR_API_KEY": self.api_key} if self.api_key
                                 else {"CURSOR_AUTH_TOKEN": self.auth_token}))
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout,
                env=env, cwd=env["HOME"],
            )
        except subprocess.TimeoutExpired:
            print(f"[CursorCLI] timed out after {timeout}s")
            return None

        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()[:300]
            print(f"[CursorCLI] exited {proc.returncode}: {err}")
            return None
        return proc.stdout.strip() or None

    def complete(self, prompt: str, model: Optional[str] = None,
                 timeout: int = 120, web_search: Optional[bool] = None,
                 system: Optional[str] = None) -> Optional[str]:
        """Generate a text completion via `agent -p`."""
        text = self._run(prompt, model, timeout, system, web_search)
        return self._clean_text(text) if text else None

    def complete_json(self, prompt: str, model: Optional[str] = None,
                      timeout: int = 180, web_search: Optional[bool] = None,
                      system: Optional[str] = None) -> Optional[Dict]:
        """Generate a JSON completion via `agent -p`."""
        json_system = system or "Return only valid JSON, no markdown."
        text = self._run(prompt, model, timeout, json_system, web_search)
        return self._extract_json(text) if text else None
