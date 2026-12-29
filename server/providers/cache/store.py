"""
Cache Storage Backends

Provides memory and disk storage for cached provider data.
"""

import hashlib
import json
import os
import threading
import time
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional


class CacheStore(ABC):
    """Base class for cache storage backends."""
    
    @abstractmethod
    def get(self, key: str) -> Optional[Dict]:
        """Get a cache entry by key.
        
        Args:
            key: Cache key
            
        Returns:
            Cache entry dict or None if not found
        """
        pass
    
    @abstractmethod
    def set(self, key: str, entry: Dict) -> None:
        """Store a cache entry.
        
        Args:
            key: Cache key
            entry: Cache entry with 'data', 'timestamp', etc.
        """
        pass
    
    @abstractmethod
    def delete(self, key: str) -> None:
        """Delete a cache entry."""
        pass
    
    @abstractmethod
    def clear(self) -> None:
        """Clear all cache entries."""
        pass
    
    def make_key(self, method: str, args: tuple, kwargs: dict) -> str:
        """Create a cache key from method name and arguments.
        
        Args:
            method: Method name
            args: Positional arguments
            kwargs: Keyword arguments
            
        Returns:
            Cache key string
        """
        # Create a stable representation of the call
        key_parts = [method]
        
        # Add args (skip self if present)
        for arg in args:
            if arg is None:
                key_parts.append("None")
            elif isinstance(arg, (int, float, str, bool)):
                key_parts.append(str(arg))
            elif isinstance(arg, (list, tuple)):
                key_parts.append(json.dumps(list(arg), sort_keys=True))
            elif isinstance(arg, dict):
                key_parts.append(json.dumps(arg, sort_keys=True))
            else:
                key_parts.append(str(type(arg).__name__))
        
        # Add kwargs sorted by key
        for k in sorted(kwargs.keys()):
            v = kwargs[k]
            if v is None:
                key_parts.append(f"{k}=None")
            elif isinstance(v, (int, float, str, bool)):
                key_parts.append(f"{k}={v}")
            else:
                key_parts.append(f"{k}={json.dumps(v, sort_keys=True)}")
        
        # Hash for consistent key length
        key_str = "|".join(key_parts)
        return hashlib.md5(key_str.encode()).hexdigest()


class MemoryCache(CacheStore):
    """In-memory cache storage.
    
    Thread-safe dictionary-based cache.
    Optionally limits max entries to prevent memory bloat.
    """
    
    def __init__(self, max_entries: int = 1000, name: str = "memory"):
        self._cache: Dict[str, Dict] = {}
        self._lock = threading.Lock()
        self._max_entries = max_entries
        self.name = name
    
    def get(self, key: str) -> Optional[Dict]:
        with self._lock:
            return self._cache.get(key)
    
    def set(self, key: str, entry: Dict) -> None:
        with self._lock:
            # Evict oldest entries if at capacity
            if len(self._cache) >= self._max_entries and key not in self._cache:
                self._evict_oldest()
            
            self._cache[key] = entry
    
    def delete(self, key: str) -> None:
        with self._lock:
            self._cache.pop(key, None)
    
    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
    
    def _evict_oldest(self) -> None:
        """Remove the oldest cache entry."""
        if not self._cache:
            return
        
        # Find oldest by timestamp
        oldest_key = min(
            self._cache.keys(),
            key=lambda k: self._cache[k].get("timestamp", 0)
        )
        del self._cache[oldest_key]
    
    def __len__(self) -> int:
        return len(self._cache)
    
    def __repr__(self):
        return f"MemoryCache(entries={len(self._cache)}, max={self._max_entries})"


class DiskCache(CacheStore):
    """Disk-based cache storage using JSON files.
    
    Each cache entry is stored as a separate JSON file.
    Suitable for data that should persist across restarts.
    """
    
    def __init__(self, cache_dir: str = "/var/cache/dashboard/providers", name: str = "disk"):
        self._cache_dir = cache_dir
        self.name = name
        self._lock = threading.Lock()
        
        # Ensure cache directory exists
        os.makedirs(cache_dir, exist_ok=True)
    
    def _key_to_path(self, key: str) -> str:
        """Convert cache key to file path."""
        # Sanitize key for filesystem
        safe_key = key.replace("/", "_").replace("\\", "_")
        return os.path.join(self._cache_dir, f"{safe_key}.json")
    
    def get(self, key: str) -> Optional[Dict]:
        path = self._key_to_path(key)
        
        with self._lock:
            try:
                if not os.path.exists(path):
                    return None
                
                with open(path, 'r') as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                return None
    
    def set(self, key: str, entry: Dict) -> None:
        path = self._key_to_path(key)
        
        with self._lock:
            try:
                with open(path, 'w') as f:
                    json.dump(entry, f)
            except IOError:
                pass  # Silently fail on write errors
    
    def delete(self, key: str) -> None:
        path = self._key_to_path(key)
        
        with self._lock:
            try:
                if os.path.exists(path):
                    os.remove(path)
            except IOError:
                pass
    
    def clear(self) -> None:
        with self._lock:
            try:
                for filename in os.listdir(self._cache_dir):
                    if filename.endswith('.json'):
                        os.remove(os.path.join(self._cache_dir, filename))
            except IOError:
                pass
    
    def __repr__(self):
        return f"DiskCache(dir={self._cache_dir})"


class TieredCache(CacheStore):
    """Two-tier cache: memory first, disk second.
    
    Reads check memory first, then disk (promoting to memory on hit).
    Writes go to both memory and disk.
    """
    
    def __init__(self, memory: MemoryCache, disk: DiskCache):
        self._memory = memory
        self._disk = disk
        self.name = "tiered"
    
    def get(self, key: str) -> Optional[Dict]:
        # Check memory first
        entry = self._memory.get(key)
        if entry:
            return entry
        
        # Check disk
        entry = self._disk.get(key)
        if entry:
            # Promote to memory
            self._memory.set(key, entry)
            return entry
        
        return None
    
    def set(self, key: str, entry: Dict) -> None:
        # Write to both
        self._memory.set(key, entry)
        self._disk.set(key, entry)
    
    def delete(self, key: str) -> None:
        self._memory.delete(key)
        self._disk.delete(key)
    
    def clear(self) -> None:
        self._memory.clear()
        self._disk.clear()
    
    def __repr__(self):
        return f"TieredCache(memory={self._memory}, disk={self._disk})"
