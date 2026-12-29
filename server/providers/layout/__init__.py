"""
Layout providers — decide which panes appear on a dashboard and how they're
arranged, per form factor.

A layout is a `layout/v1` JSON document (see schema.py) rendered by the
frontend's LayoutEngine. Providers:

    static  — loads hand-written layouts from the layouts dir; always valid
              (validated at startup). The deterministic offline fallback.
    llm     — asks the configured LLM to design a layout given the pane
              catalog, live feed availability, and viewport; output is
              schema-validated with one repair round.
    layout-chain — standard fallback chain (usually: llm, static).

Config:

    [layout]
    provider = layout-chain
    sources = llm, static
    form_factors = landscape, portrait
    llms = openwebui(model: my-model)
"""

from .base import LayoutProvider
from .schema import validate_layout
from .static import StaticLayoutProvider
from .llm import LLMLayoutProvider
from .chain import LayoutProviderChain

__all__ = [
    "LayoutProvider",
    "validate_layout",
    "StaticLayoutProvider",
    "LLMLayoutProvider",
    "LayoutProviderChain",
]
