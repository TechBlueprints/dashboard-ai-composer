"""
Cache Predicate Interface

Defines the standard interface that all cache expiration predicates must implement.
"""

from abc import ABC, abstractmethod
from typing import Any, Dict


class CachePredicate(ABC):
    """Interface for cache expiration predicates.
    
    A predicate determines whether a cached entry should be considered
    expired and needs to be refreshed.
    
    Implementations:
    - TimePredicate: Expire after a time duration
    - DistancePredicate: Expire when location changes
    - CompositePredicate: Combine multiple predicates
    
    Example implementation:
        class MyPredicate(CachePredicate):
            @property
            def name(self) -> str:
                return "my-predicate"
            
            def is_expired(self, entry: Dict) -> bool:
                # Check if entry should be expired
                return some_condition
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Unique name for this predicate type.
        
        Used in config strings: 'name=value'
        
        Returns:
            Predicate name (e.g., "time", "distance")
        """
        pass
    
    @abstractmethod
    def is_expired(self, entry: Dict) -> bool:
        """Check if a cache entry has expired (needs refresh).
        
        Args:
            entry: Cache entry dict containing:
                - 'data': The cached data
                - 'timestamp': Unix timestamp when cached
                - 'metadata': Optional dict with predicate-specific data
                
        Returns:
            True if the entry should be considered expired
        """
        pass
    
    def is_stale_acceptable(self, entry: Dict) -> bool:
        """Check if stale data can be served as a fallback on error.
        
        Called when a cache entry is expired AND the upstream provider
        failed. If this returns True, the stale data will be returned
        instead of raising the error.
        
        Default implementation: always accept stale data (no limit).
        Override to add a "stale timeout" beyond which data is too old.
        
        Args:
            entry: Cache entry dict
                
        Returns:
            True if the stale data can be used as fallback
        """
        return True  # Default: always serve stale on error
    
    def on_store(self, entry: Dict) -> Dict:
        """Called when storing a new cache entry.
        
        Allows the predicate to add metadata needed for expiration checks.
        For example, DistancePredicate stores the current location.
        
        Args:
            entry: The entry being stored (mutable)
            
        Returns:
            The entry (possibly modified with additional metadata)
        """
        return entry
    
    def on_hit(self, entry: Dict) -> None:
        """Called when a cache hit occurs.
        
        Optional hook for predicates that need to track access patterns.
        
        Args:
            entry: The cache entry that was hit
        """
        pass
    
    def reset(self) -> None:
        """Reset any internal state.
        
        Called when cache is cleared.
        """
        pass
    
    def __repr__(self) -> str:
        return f"{self.__class__.__name__}()"
