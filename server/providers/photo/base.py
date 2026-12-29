"""
Base classes and utilities for Photo providers.
"""

import json
import urllib.parse
import urllib.request
from typing import Optional, Dict, List, Any

from ..failures import say
from ..interfaces import PhotoProvider


class BasePhotoProvider(PhotoProvider):
    """Base class with common functionality for Photo providers."""
    
    def _is_valid_url(self, url: Optional[str]) -> bool:
        """Check if URL is valid and accessible."""
        if not url:
            return False
        return url.startswith("http://") or url.startswith("https://")
    
    def _fetch_json(self, url: str, timeout: int = 10) -> Optional[Dict[str, Any]]:
        """Fetch JSON from a URL.
        
        Args:
            url: URL to fetch
            timeout: Request timeout in seconds
            
        Returns:
            Parsed JSON dict or None on error
        """
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except Exception as e:
            say(f"photo: {urllib.parse.urlsplit(url).hostname}", e, "no picture from it")
            return None


class PhotoProviderChain(PhotoProvider):
    """Photo provider chain that implements PhotoProvider interface.
    
    Reads config to determine which providers to use and in what order.
    Tries each provider until one returns a valid photo (fallback pattern).
    
    Config:
        [photo]
        sources = flickr, google-places, wikimedia, unsplash
    
    Usage:
        chain = PhotoProviderChain(config, secrets)
        url = chain.search("Yellowstone", lat=44.4, lon=-110.5)
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It asks its photo sources in order. A source may need a model: see its "
            "own label."
        ),
    }
    
    def __init__(self, config, secrets, config_key: str = None):
        """Initialize the chain from config.
        
        Args:
            config: ConfigProvider for settings
            secrets: SecretsProvider for credentials
            config_key: Optional config key suffix for alternate source lists
        """
        from ..registry import instantiate_provider, split_sources
        
        self._providers: List[PhotoProvider] = []
        self._provider_names: List[str] = []
        
        # Read sources from config
        if config_key:
            sources = config.get(f"photo.{config_key}", "wikimedia")
        else:
            sources = config.get("photo.sources", "wikimedia")
        
        for source in split_sources(sources):
            provider = instantiate_provider("photo", source, secrets, config)
            if provider:
                self._providers.append(provider)
                self._provider_names.append(source)
    
    @property
    def name(self) -> str:
        return f"chain({','.join(self._provider_names)})"
    
    def search(self, query: str, lat: Optional[float] = None,
               lon: Optional[float] = None, 
               category: Optional[str] = None) -> Optional[str]:
        """Try each provider until one returns a valid photo."""
        for provider in self._providers:
            try:
                result = provider.search(query, lat, lon, category)
                if result:
                    return result
            except Exception as e:
                say(f"photo-chain: {provider.name}", e)
                continue
        return None
    
    def search_multiple(self, query: str, lat: Optional[float] = None,
                        lon: Optional[float] = None, limit: int = 10) -> List[str]:
        """Aggregate photos from multiple providers."""
        results = []
        for provider in self._providers:
            if len(results) >= limit:
                break
            try:
                photos = provider.search_multiple(query, lat, lon, limit - len(results))
                results.extend(photos)
            except Exception as e:
                say(f"photo-chain: {provider.name}", e)
                continue
        return results[:limit]
    
    def search_with_source(self, query: str, lat: Optional[float] = None,
                           lon: Optional[float] = None,
                           category: Optional[str] = None) -> Optional[Dict]:
        """Search and return photo URL with source info."""
        for provider in self._providers:
            try:
                result = provider.search(query, lat, lon, category)
                if result:
                    return {"url": result, "source": provider.name}
            except Exception as e:
                say(f"photo-chain: {provider.name}", e)
                continue
        return None
