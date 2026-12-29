"""
OpenAI LLM Provider.

Uses the OpenAI API for text generation.
"""

import json
import ssl
import urllib.request
import urllib.error
from typing import Optional, Dict

from .base import BaseLLMProvider
from ..failures import say


class OpenAIProvider(BaseLLMProvider):
    """OpenAI LLM provider.
    
    Uses the api.openai.com API for GPT models.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": (
            "It is the way to a model and has no other use."
        ),
    }
    
    DEFAULT_MODEL = "gpt-4o"
    API_URL = "https://api.openai.com/v1/chat/completions"
    
    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        """Initialize OpenAI provider.
        
        Args:
            api_key: OpenAI API key. If not provided, provider will be disabled.
            model: Default model to use (default: gpt-4o)
        """
        super().__init__(model)
        self.api_key = api_key
        self._default_model = model or self.DEFAULT_MODEL
    
    @property
    def name(self) -> str:
        return "openai"
    
    @property
    def default_model(self) -> str:
        return self._default_model
    
    def complete(self, prompt: str, model: Optional[str] = None,
                 timeout: int = 60, system: Optional[str] = None, **kwargs) -> Optional[str]:
        """Generate text completion using OpenAI."""
        if not self.api_key:
            return None

        model = model or self._default_model

        try:
            data = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system or "You are a helpful assistant. Return only plain text, no formatting."},
                    {"role": "user", "content": prompt}
                ],
                "temperature": 0.7,
                "max_tokens": 2048
            }
            
            req = urllib.request.Request(
                self.API_URL,
                data=json.dumps(data).encode(),
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json"
                },
                method="POST"
            )
            
            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                result = json.loads(resp.read().decode())
            
            if result and "choices" in result and result["choices"]:
                text = result["choices"][0]["message"]["content"]
                return self._clean_text(text)
                    
        except Exception as e:
            say("llm: openai", e, "no answer from it")
        
        return None
    
    def complete_json(self, prompt: str, model: Optional[str] = None,
                      timeout: int = 60, system: Optional[str] = None, **kwargs) -> Optional[Dict]:
        """Generate JSON completion using OpenAI.

        Uses JSON mode for supported models.
        """
        if not self.api_key:
            return None

        model = model or self._default_model

        try:
            data = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system or "You are a helpful assistant. Return only valid JSON, no markdown."},
                    {"role": "user", "content": prompt}
                ],
                "temperature": 0.7,
                "max_tokens": 4096,
                "response_format": {"type": "json_object"}
            }
            
            req = urllib.request.Request(
                self.API_URL,
                data=json.dumps(data).encode(),
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json"
                },
                method="POST"
            )
            
            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                result = json.loads(resp.read().decode())
            
            if result and "choices" in result and result["choices"]:
                text = result["choices"][0]["message"]["content"]
                return self._extract_json(text)
                    
        except Exception as e:
            say("llm: openai", e, "no answer from it")
        
        # Fall back to base implementation
        return self._extract_json(self.complete(prompt, model, timeout, system=system) or "")
