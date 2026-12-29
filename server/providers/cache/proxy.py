"""
Caching Proxy for Providers

A dynamic proxy that wraps any provider and transparently caches method calls.
Similar to Java's dynamic proxy pattern.
"""

import time
from typing import Any, Callable, List, Optional, Set

from .predicates import CachePredicate, TimePredicate
from .store import CacheStore, MemoryCache


# Default methods to cache for common provider types
DEFAULT_CACHEABLE_METHODS = {
    # Weather
    "get_current", "get_forecast", "get_all",
    # POI
    "search", "search_nearby", "get_categories",
    # Photo
    "search", "search_multiple", "search_with_source",
    # Geocoding
    "geocode", "reverse_geocode",
    # Hardware
    "get_status", "get_wan_status", "get_client_count",
    # Education
    "get_courses", "get_assignments", "get_grades", "get_dashboard_data",
    # LLM (usually don't cache, but can)
    # "complete", "complete_json",
}


class CachingProxy:
    """Dynamic caching proxy for any provider.
    
    Intercepts method calls, checks cache, and returns cached data
    if valid or calls the underlying provider.
    
    Usage:
        # Wrap a weather provider with 15-minute cache
        weather = providers.weather()
        cached_weather = CachingProxy(
            provider=weather,
            cache=MemoryCache(),
            predicate=TimePredicate(seconds=900),
        )
        
        # Use normally - caching is transparent
        data = cached_weather.get_all(lat, lon)
    
    The proxy forwards all attribute access to the underlying provider,
    only intercepting specified cacheable methods.
    """
    
    def __init__(
        self,
        provider: Any,
        cache: Optional[CacheStore] = None,
        predicate: Optional[CachePredicate] = None,
        cacheable_methods: Optional[Set[str]] = None,
        log_func: Optional[Callable[[str], None]] = None,
    ):
        """Initialize caching proxy.
        
        Args:
            provider: The underlying provider to wrap
            cache: Cache store (defaults to MemoryCache)
            predicate: Cache expiration predicate (defaults to 15-minute TTL)
            cacheable_methods: Set of method names to cache (defaults to common methods)
            log_func: Optional logging function
        """
        self._provider = provider
        self._cache = cache or MemoryCache()
        self._predicate = predicate or TimePredicate(seconds=900)
        self._cacheable = cacheable_methods or DEFAULT_CACHEABLE_METHODS
        self._log = log_func or (lambda x: None)
        
        # Stats
        self._hits = 0
        self._misses = 0
    
    @property
    def name(self) -> str:
        """Return proxied provider name with cache indicator."""
        provider_name = getattr(self._provider, "name", type(self._provider).__name__)
        return f"cached({provider_name})"
    
    @property
    def wrapped_provider(self) -> Any:
        """Get the underlying provider."""
        return self._provider
    
    @property
    def cache_stats(self) -> dict:
        """Get cache hit/miss statistics."""
        total = self._hits + self._misses
        hit_rate = (self._hits / total * 100) if total > 0 else 0
        return {
            "hits": self._hits,
            "misses": self._misses,
            "total": total,
            "hit_rate": f"{hit_rate:.1f}%",
        }
    
    @property
    def predicate(self) -> CachePredicate:
        """Get the cache predicate."""
        return self._predicate
    
    def clear_cache(self) -> None:
        """Clear all cached data."""
        self._cache.clear()
        self._predicate.reset()
        self._hits = 0
        self._misses = 0
    
    def __getattr__(self, name: str) -> Any:
        """Forward attribute access to underlying provider.
        
        If the attribute is a cacheable method, wrap it with caching logic.
        """
        attr = getattr(self._provider, name)
        
        if callable(attr) and name in self._cacheable:
            return self._create_cached_method(name, attr)
        
        return attr
    
    def _create_cached_method(self, method_name: str, method: Callable) -> Callable:
        """Create a wrapper that caches method calls."""
        
        def cached_wrapper(*args, **kwargs):
            # Generate cache key
            cache_key = self._cache.make_key(method_name, args, kwargs)
            
            # Check cache
            cached_entry = self._cache.get(cache_key)
            if cached_entry and not self._predicate.is_expired(cached_entry):
                self._hits += 1
                self._predicate.on_hit(cached_entry)
                self._log(f"Cache HIT: {method_name} (key={cache_key[:8]}...)")
                return cached_entry.get("data")
            
            # Cache miss - call underlying method
            self._misses += 1
            self._log(f"Cache MISS: {method_name} (key={cache_key[:8]}...)")
            
            try:
                result = method(*args, **kwargs)
            except Exception as e:
                # On error, return stale cache if acceptable
                if cached_entry and self._predicate.is_stale_acceptable(cached_entry):
                    self._log(f"Provider error, returning stale cache: {e}")
                    return cached_entry.get("data")
                elif cached_entry:
                    self._log(f"Provider error, stale cache too old: {e}")
                raise
            
            # Never cache a None result. None usually means the provider had
            # nothing THIS TIME (transient outage, rate limit, network blip) —
            # storing it pins the failure for the full TTL (30 days for the
            # geocoding chain) and would even overwrite a previously-good
            # entry. Real "no such place" answers just get re-asked next time.
            if result is None:
                self._log(f"Cache SKIP (None result): {method_name} (key={cache_key[:8]}...)")
                return result

            # Store in cache
            entry = {
                "data": result,
                "timestamp": time.time(),
                "method": method_name,
                "metadata": {},
            }

            # Let predicate add metadata (e.g., location)
            entry = self._predicate.on_store(entry)

            self._cache.set(cache_key, entry)

            return result
        
        # Preserve method metadata
        cached_wrapper.__name__ = method_name
        cached_wrapper.__doc__ = getattr(method, "__doc__", None)
        
        return cached_wrapper
    
    def __repr__(self):
        provider_name = getattr(self._provider, "name", type(self._provider).__name__)
        return f"CachingProxy({provider_name}, cache={self._cache}, predicate={self._predicate})"


class CachingChainProxy(CachingProxy):
    """Specialized proxy for provider chains.
    
    Handles chain-specific methods and ensures proper caching
    across fallback providers.
    """
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        # Add chain-specific cacheable methods
        self._cacheable = self._cacheable | {
            "get_all", "search", "get_status",
        }
    
    @property
    def providers(self) -> List[Any]:
        """Get the chain's providers (if applicable)."""
        if hasattr(self._provider, "providers"):
            return self._provider.providers
        return [self._provider]
