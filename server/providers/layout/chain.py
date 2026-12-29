"""
Layout provider chain — same fallback pattern as weather-chain/llm-chain.

Config:
    [layout]
    provider = layout-chain
    sources = llm, static          # "static" alone is the LLM kill-switch
"""

from typing import Dict, Optional

from .base import LayoutProvider
from .llm import LLMLayoutProvider
from .static import StaticLayoutProvider


class LayoutProviderChain(LayoutProvider):
    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "recommended",
        "why": (
            "A hand-written layout shows as written. With a model as a source, the "
            "panes are chosen from the catalogue for what is happening now."
        ),
    }
    def __init__(self, config=None, secrets=None, log_func=None, providers=None):
        self._log = log_func or (lambda msg: print(msg, flush=True))

        if providers is not None:  # tests
            self._providers = providers
            return

        static = StaticLayoutProvider(config=config, log_func=self._log)
        sources = (config.get("layout.sources", "llm, static")
                   if config else "static")

        self._providers = []
        for source in (s.strip() for s in sources.split(",")):
            if source == "static":
                self._providers.append(static)
            elif source == "llm":
                self._providers.append(LLMLayoutProvider(
                    config=config, secrets=secrets,
                    static_provider=static, log_func=self._log))
            elif source:
                self._log(f"[layout] unknown layout source {source!r}, skipping")

    @property
    def name(self) -> str:
        return f"chain({','.join(p.name for p in self._providers)})"

    @property
    def providers(self):
        return list(self._providers)

    def get_layout(self, dashboard: str, form_factor: str,
                   context: Optional[Dict] = None) -> Optional[Dict]:
        for provider in self._providers:
            try:
                doc = provider.get_layout(dashboard, form_factor, context)
            except Exception as e:
                self._log(f"[layout] {provider.name} failed: "
                          f"{type(e).__name__}: {e}")
                continue
            if doc:
                # Record which backend produced it — the layout feed uses this
                # to retry the LLM later when only the fallback succeeded.
                doc.setdefault("_meta", {})["provider"] = provider.name
                return doc
        return None
