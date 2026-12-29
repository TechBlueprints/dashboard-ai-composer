"""Language models. The factory builds a chain for each purpose from the section
of that name in dashboard.conf, and asks its models in order until one answers:

    [poi-ai]
    llms = openwebui(model: my-model, web_search: true), gemini(model: gemini-2.5-flash)

    providers.llm("poi-ai").complete("...")
"""

from .base import BaseLLMProvider, LLMProviderChain
from .gemini import GeminiProvider
from .openai import OpenAIProvider
from .openwebui import OpenWebUIProvider

__all__ = [
    "BaseLLMProvider",
    "LLMProviderChain",
    "GeminiProvider",
    "OpenAIProvider",
    "OpenWebUIProvider",
]
