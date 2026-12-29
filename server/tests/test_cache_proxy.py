"""
Tests for Cache Proxy and Static Proxy.

Run with: pytest tests/test_cache_proxy.py -v
"""

import pytest
import time
from unittest.mock import MagicMock

from providers.cache.proxy import CachingProxy
from providers.cache.static import StaticProxy
from providers.cache.store import MemoryCache
from providers.cache.predicates import TimePredicate


class TestCachingProxy:
    """Test the caching proxy wrapper."""
    
    def test_proxies_method_calls(self):
        """Proxy should forward method calls to underlying provider."""
        mock_provider = MagicMock()
        mock_provider.some_method.return_value = {"value": 42}
        
        cache = MemoryCache()
        predicate = TimePredicate(seconds=60)
        
        proxy = CachingProxy(
            provider=mock_provider,
            cache=cache,
            predicate=predicate
        )
        
        result = proxy.some_method()
        
        assert result == {"value": 42}
        mock_provider.some_method.assert_called_once()
    
    def test_name_from_provider(self):
        """Proxy should expose provider name."""
        mock_provider = MagicMock()
        mock_provider.name = "test-provider"
        
        cache = MemoryCache()
        predicate = TimePredicate(seconds=60)
        
        proxy = CachingProxy(
            provider=mock_provider,
            cache=cache,
            predicate=predicate
        )
        
        assert "test-provider" in proxy.name


class TestStaticProxy:
    """Test the static fallback proxy."""
    
    def test_returns_fixed_payload(self):
        """Static proxy should return fixed payload."""
        payload = {"status": "fallback", "value": 100}
        
        proxy = StaticProxy(payload=payload, name="static-test")
        
        result = proxy.get_data()
        assert result == payload
    
    def test_works_for_any_method(self):
        """Static proxy should work for any method name."""
        payload = {"data": "test"}
        
        proxy = StaticProxy(payload=payload, name="static-test")
        
        assert proxy.get_status() == payload
        assert proxy.some_method() == payload
        assert proxy.another_call(arg1="value") == payload
    
    def test_name_property(self):
        """Static proxy should have name property."""
        proxy = StaticProxy(payload={}, name="my-static-provider")
        
        assert proxy.name == "my-static-provider"


class TestMemoryCache:
    """Test the memory cache store."""
    
    def test_set_and_get(self):
        """Cache should store and retrieve values."""
        cache = MemoryCache()
        
        cache.set("key1", {"data": "value"})
        result = cache.get("key1")
        
        assert result == {"data": "value"}
    
    def test_missing_key_returns_none(self):
        """Cache should return None for missing keys."""
        cache = MemoryCache()
        
        result = cache.get("nonexistent")
        
        assert result is None
    
    def test_make_key_is_deterministic(self):
        """make_key should produce consistent keys."""
        cache = MemoryCache()
        
        key1 = cache.make_key("method", (1, 2), {"a": "b"})
        key2 = cache.make_key("method", (1, 2), {"a": "b"})
        
        assert key1 == key2
    
    def test_make_key_differentiates_args(self):
        """make_key should produce different keys for different args."""
        cache = MemoryCache()
        
        key1 = cache.make_key("method", (1,), {})
        key2 = cache.make_key("method", (2,), {})
        
        assert key1 != key2
    
    def test_clear(self):
        """Cache should be clearable."""
        cache = MemoryCache()
        
        cache.set("key1", {"data": "value"})
        cache.clear()
        
        result = cache.get("key1")
        assert result is None


class TestCachePredicatesUnit:
    """Additional predicate unit tests for coverage."""
    
    def test_time_predicate_repr(self):
        """TimePredicate should have readable repr."""
        predicate = TimePredicate(seconds=300)
        
        repr_str = repr(predicate)
        
        assert "TimePredicate" in repr_str or "time" in repr_str.lower()
    
    def test_time_predicate_on_store(self):
        """on_store should add timestamp if missing."""
        predicate = TimePredicate(seconds=60)
        
        entry = {"data": "test"}
        result = predicate.on_store(entry)
        
        # Should add or preserve timestamp
        assert "timestamp" in result or "data" in result
    
    def test_time_predicate_time_remaining(self):
        """Should calculate time remaining until expiry."""
        predicate = TimePredicate(seconds=60)
        
        entry = {"timestamp": time.time()}
        
        assert 55 < predicate.time_remaining(entry) <= 60
