"""
Cache Factory

Parses cache specifications from config and creates cached providers.
"""

import re
from typing import Any, Callable, Optional, Tuple

from .predicates import CachePredicate, create_predicate
from .proxy import CachingProxy
from .store import CacheStore, DiskCache, MemoryCache, TieredCache


def parse_cache_spec(spec: str) -> Tuple[str, str, str, dict]:
    """Parse a cache specification string.
    
    Format: cacheType(providerName, policySpec, options...)
    
    Examples:
        memoryCache(weather-chain, time=15m)
        diskCache(poi-chain, time=1h, distance=5mi, path=/var/cache)
        tieredCache(geocoding, time=24h)
        weather-chain  # No cache, just provider name
    
    Args:
        spec: Cache specification string
        
    Returns:
        Tuple of (cache_type, provider_name, policy_spec, options_dict)
        
    If spec doesn't match cache format, returns:
        ("none", spec, "", {})
    """
    spec = spec.strip()
    
    # Check for cache wrapper pattern: cacheType(...)
    match = re.match(r'^(memoryCache|diskCache|tieredCache|cache|cached)\s*\(\s*(.+)\s*\)$', spec, re.IGNORECASE)
    
    if not match:
        # No cache wrapper - just a provider name
        return ("none", spec, "", {})
    
    cache_type = match.group(1).lower()
    inner = match.group(2)
    
    # Parse inner content: providerName, key=value, key=value, ...
    parts = _split_respecting_parens(inner, ',')
    
    if not parts:
        raise ValueError(f"Invalid cache spec: {spec}")
    
    provider_name = parts[0].strip()
    
    # Parse remaining parts as key=value
    policy_parts = []
    options = {}
    
    for part in parts[1:]:
        part = part.strip()
        if "=" not in part:
            continue
        
        key, value = part.split("=", 1)
        key = key.strip().lower()
        value = value.strip()
        
        # Known options that aren't policy
        if key == "path":
            options["path"] = value
        elif key == "max_entries":
            options["max_entries"] = int(value)
        elif key == "name":
            options["name"] = value
        else:
            # Assume it's a policy spec
            policy_parts.append(f"{key}={value}")
    
    policy_spec = ", ".join(policy_parts)
    
    return (cache_type, provider_name, policy_spec, options)


def _split_respecting_parens(s: str, delimiter: str) -> list:
    """Split string by delimiter, respecting parentheses nesting."""
    parts = []
    current = []
    depth = 0
    
    for char in s:
        if char == '(':
            depth += 1
            current.append(char)
        elif char == ')':
            depth -= 1
            current.append(char)
        elif char == delimiter and depth == 0:
            parts.append(''.join(current))
            current = []
        else:
            current.append(char)
    
    if current:
        parts.append(''.join(current))
    
    return parts


def create_cache_store(
    cache_type: str,
    options: dict,
) -> CacheStore:
    """Create a cache store from type and options.
    
    Args:
        cache_type: "memoryCache", "diskCache", or "tieredCache"
        options: Dict with optional 'path', 'max_entries', 'name'
        
    Returns:
        Configured CacheStore
    """
    cache_type = cache_type.lower()
    
    if cache_type in ("memorycache", "memory", "cached", "cache"):
        return MemoryCache(
            max_entries=options.get("max_entries", 1000),
            name=options.get("name", "memory"),
        )
    
    elif cache_type in ("diskcache", "disk"):
        return DiskCache(
            cache_dir=options.get("path", "/var/cache/dashboard/providers"),
            name=options.get("name", "disk"),
        )
    
    elif cache_type in ("tieredcache", "tiered"):
        memory = MemoryCache(
            max_entries=options.get("max_entries", 500),
            name="memory-tier",
        )
        disk = DiskCache(
            cache_dir=options.get("path", "/var/cache/dashboard/providers"),
            name="disk-tier",
        )
        return TieredCache(memory, disk)
    
    else:
        # Default to memory
        return MemoryCache()


def create_cached_provider(
    provider: Any,
    cache_type: str = "memory",
    predicate_spec: str = "time=15m",
    options: Optional[dict] = None,
    get_location: Optional[Callable[[], tuple]] = None,
    get_motion_state: Optional[Callable[[], dict]] = None,
    log_func: Optional[Callable[[str], None]] = None,
) -> CachingProxy:
    """Create a cached provider wrapper.
    
    Args:
        provider: The provider to wrap
        cache_type: "memory", "disk", or "tiered"
        predicate_spec: Predicate string like "time=15m" or "time=1h, distance=5mi"
        options: Cache store options (path, max_entries)
        get_location: Location callback for distance predicates
        get_motion_state: Motion state callback for motion predicates
        log_func: Logging function
        
    Returns:
        CachingProxy wrapping the provider
        
    Example:
        weather = providers.weather()
        cached = create_cached_provider(
            weather,
            cache_type="memory",
            predicate_spec="time=15m, motion=stopped",
        )
    """
    options = options or {}
    
    # Create cache store
    cache = create_cache_store(cache_type, options)
    
    # Create predicate
    predicate = create_predicate(
        predicate_spec,
        get_location=get_location,
        get_motion_state=get_motion_state
    )
    
    # Create and return proxy
    return CachingProxy(
        provider=provider,
        cache=cache,
        predicate=predicate,
        log_func=log_func,
    )


def wrap_with_cache(
    provider: Any,
    spec: str,
    get_location: Optional[Callable[[], tuple]] = None,
    get_motion_state: Optional[Callable[[], dict]] = None,
    log_func: Optional[Callable[[str], None]] = None,
) -> Any:
    """Wrap a provider based on a cache specification.
    
    If spec indicates caching, wraps the provider.
    Otherwise returns the provider unchanged.
    
    Args:
        provider: The provider to potentially wrap
        spec: Full spec string that may include cache wrapper
        get_location: Location callback for distance predicates
        get_motion_state: Motion state callback for motion predicates
        log_func: Logging function
        
    Returns:
        Either a CachingProxy or the original provider
        
    Example:
        # With cache
        result = wrap_with_cache(weather, "memoryCache(weather, time=15m, motion=stopped)")
        
        # Without cache (returns provider unchanged)
        result = wrap_with_cache(weather, "weather-chain")
    """
    cache_type, _, predicate_spec, options = parse_cache_spec(spec)
    
    if cache_type == "none":
        return provider
    
    return create_cached_provider(
        provider=provider,
        cache_type=cache_type,
        predicate_spec=predicate_spec,
        options=options,
        get_location=get_location,
        get_motion_state=get_motion_state,
        log_func=log_func,
    )
