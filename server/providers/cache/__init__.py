"""
Caching Proxy for Providers

Provides transparent caching for any provider with configurable expiration predicates.

Config syntax:
    memoryCache(provider-name, time=15m)
    diskCache(provider-name, time=1h, path=/var/cache/dashboard)
    memoryCache(provider-name, distance=5mi)
    diskCache(provider-name, time=24h, distance=10mi)

Examples:
    providers.weather = memoryCache(weather-chain, time=15m)
    providers.poi = diskCache(configurable-poi, time=1h, distance=5mi)
    providers.geocoding = memoryCache(geocoding-chain, time=24h)

The proxy intercepts method calls, checks cache validity using predicates,
and either returns cached data or calls the underlying provider.

Predicates:
- time=15m - Expire after 15 minutes
- distance=5mi - Expire when location changes by 5 miles
- never - Never expire
- always - Always expire (disable caching)
"""

from .proxy import CachingProxy
from .predicates import (
    CachePredicate,
    TimePredicate,
    DistancePredicate,
    CompositePredicate,
    AnyPredicate,
    AllPredicate,
    create_predicate,
    register_predicate,
)
from .store import (
    CacheStore,
    MemoryCache,
    DiskCache,
    TieredCache,
)
from .factory import create_cached_provider, parse_cache_spec
from .static import StaticProxy, StaticProviderFactory, parse_static_spec

# Legacy aliases for backward compatibility
CachePolicy = CachePredicate
TimePolicy = TimePredicate
DistancePolicy = DistancePredicate
parse_policy = create_predicate

__all__ = [
    # Main proxies
    "CachingProxy",
    "StaticProxy",
    
    # Predicates
    "CachePredicate",
    "TimePredicate", 
    "DistancePredicate",
    "CompositePredicate",
    "AnyPredicate",
    "AllPredicate",
    "create_predicate",
    "register_predicate",
    
    # Legacy aliases
    "CachePolicy",
    "TimePolicy",
    "DistancePolicy",
    "parse_policy",
    
    # Stores
    "CacheStore",
    "MemoryCache",
    "DiskCache",
    "TieredCache",
    
    # Factory
    "create_cached_provider",
    "parse_cache_spec",
    "StaticProviderFactory",
    "parse_static_spec",
]
