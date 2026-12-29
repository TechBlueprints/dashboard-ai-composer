"""
Google Gemini LLM Provider.

Uses the Gemini API for text generation.
"""

import json
import ssl
import urllib.request
import urllib.error
from typing import Optional, Dict

from .base import BaseLLMProvider


class GeminiProvider(BaseLLMProvider):
    """Google Gemini LLM provider.
    
    Uses the generativelanguage.googleapis.com API.
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "required",
        "why": (
            "It is the way to a model and has no other use."
        ),
    }
    
    DEFAULT_MODEL = "gemini-2.5-flash"
    API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
    
    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        """Initialize Gemini provider.
        
        Args:
            api_key: Gemini API key. If not provided, provider will be disabled.
            model: Default model to use (default: gemini-2.5-flash)
        """
        super().__init__(model)
        self.api_key = api_key
        self._default_model = model or self.DEFAULT_MODEL
    
    @property
    def name(self) -> str:
        return "gemini"
    
    @property
    def default_model(self) -> str:
        return self._default_model
    
    def complete(self, prompt: str, model: Optional[str] = None,
                 timeout: int = 60, system: Optional[str] = None,
                 **kwargs) -> Optional[str]:
        """Generate text completion using Gemini.

        Accepts (and ignores) extra kwargs like web_search so chain-level
        options meant for other providers don't break this one. A system
        prompt is folded into the request via systemInstruction.
        """
        if not self.api_key:
            return None

        model = model or self._default_model

        try:
            url = f"{self.API_BASE}/{model}:generateContent"

            data = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.7,
                    "maxOutputTokens": 2048
                }
            }
            if system:
                data["systemInstruction"] = {"parts": [{"text": system}]}

            req = urllib.request.Request(
                url,
                data=json.dumps(data).encode(),
                headers={"Content-Type": "application/json",
                         "x-goog-api-key": self.api_key},
                method="POST"
            )
            
            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                result = json.loads(resp.read().decode())
            
            if result and "candidates" in result and result["candidates"]:
                parts = result["candidates"][0].get("content", {}).get("parts", [])
                if parts and "text" in parts[0]:
                    return self._clean_text(parts[0]["text"])
                    
        except Exception as e:
            print(f"[Gemini] complete error ({model}): {e}")

        return None
    
    def complete_json(self, prompt: str, model: Optional[str] = None,
                      timeout: int = 60, system: Optional[str] = None,
                      **kwargs) -> Optional[Dict]:
        """Generate JSON completion using Gemini.

        Gemini 1.5+ supports JSON mode natively. Accepts (and ignores) extra
        kwargs like web_search; a system prompt maps to systemInstruction.
        """
        if not self.api_key:
            return None

        model = model or self._default_model

        try:
            url = f"{self.API_BASE}/{model}:generateContent"

            data = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.7,
                    "maxOutputTokens": 4096,
                    "responseMimeType": "application/json"
                }
            }
            if system:
                data["systemInstruction"] = {"parts": [{"text": system}]}

            req = urllib.request.Request(
                url,
                data=json.dumps(data).encode(),
                headers={"Content-Type": "application/json",
                         "x-goog-api-key": self.api_key},
                method="POST"
            )
            
            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                result = json.loads(resp.read().decode())
            
            if result and "candidates" in result and result["candidates"]:
                parts = result["candidates"][0].get("content", {}).get("parts", [])
                if parts and "text" in parts[0]:
                    text = parts[0]["text"]
                    return self._extract_json(text)
                    
        except Exception as e:
            print(f"[Gemini] complete_json error ({model}): {e}")

        # Fall back to base implementation
        return self._extract_json(self.complete(prompt, model, timeout, system=system) or "")
