"""
Composite Cache Predicates

Combine multiple predicates with AND/OR logic.
"""

from typing import Dict, List

from .interface import CachePredicate


class CompositePredicate(CachePredicate):
    """Base class for combining multiple predicates.
    
    Subclasses implement different combination logic:
    - AnyPredicate: Expires if ANY predicate triggers (OR)
    - AllPredicate: Expires only if ALL predicates trigger (AND)
    """
    
    def __init__(self, predicates: List[CachePredicate]):
        """Initialize with list of predicates.
        
        Args:
            predicates: List of predicates to combine
        """
        if not predicates:
            raise ValueError("At least one predicate required")
        self._predicates = predicates
    
    @property
    def name(self) -> str:
        return "composite"
    
    @property
    def predicates(self) -> List[CachePredicate]:
        """Get the list of predicates."""
        return self._predicates
    
    def on_store(self, entry: Dict) -> Dict:
        """Let all predicates add their metadata."""
        for predicate in self._predicates:
            entry = predicate.on_store(entry)
        return entry
    
    def on_hit(self, entry: Dict) -> None:
        """Notify all predicates of cache hit."""
        for predicate in self._predicates:
            predicate.on_hit(entry)
    
    def reset(self) -> None:
        """Reset all predicates."""
        for predicate in self._predicates:
            predicate.reset()


class AnyPredicate(CompositePredicate):
    """Expires if ANY predicate triggers (OR logic).
    
    This is the default behavior for combining predicates.
    
    Config syntax:
        time=1h, distance=5mi
        
    Meaning: Expire after 1 hour OR if moved 5 miles.
    
    Usage:
        predicate = AnyPredicate([
            TimePredicate(seconds=3600),
            DistancePredicate(miles=5.0, get_location=...)
        ])
    """
    
    @property
    def name(self) -> str:
        return "any"
    
    def is_expired(self, entry: Dict) -> bool:
        """Expired if ANY predicate says expired."""
        return any(p.is_expired(entry) for p in self._predicates)
    
    def __repr__(self) -> str:
        preds = ", ".join(repr(p) for p in self._predicates)
        return f"AnyPredicate([{preds}])"


class AllPredicate(CompositePredicate):
    """Expires only if ALL predicates trigger (AND logic).
    
    Config syntax:
        all(time=1h, distance=5mi)
        
    Meaning: Expire only if BOTH 1 hour has passed AND moved 5 miles.
    
    Usage:
        predicate = AllPredicate([
            TimePredicate(seconds=3600),
            DistancePredicate(miles=5.0, get_location=...)
        ])
    """
    
    @property
    def name(self) -> str:
        return "all"
    
    def is_expired(self, entry: Dict) -> bool:
        """Expired only if ALL predicates say expired."""
        return all(p.is_expired(entry) for p in self._predicates)
    
    def __repr__(self) -> str:
        preds = ", ".join(repr(p) for p in self._predicates)
        return f"AllPredicate([{preds}])"


class NeverPredicate(CachePredicate):
    """Never expires - cache is permanent.
    
    Useful for static data or testing.
    
    Config syntax:
        never
    """
    
    ALIASES = ("never", "permanent", "forever")
    
    @property
    def name(self) -> str:
        return "never"
    
    def is_expired(self, entry: Dict) -> bool:
        return False
    
    def __repr__(self) -> str:
        return "NeverPredicate()"


class AlwaysPredicate(CachePredicate):
    """Always expires - effectively disables caching.
    
    Useful for debugging or forcing fresh data.
    
    Config syntax:
        always
    """
    
    ALIASES = ("always", "none", "disabled")
    
    @property
    def name(self) -> str:
        return "always"
    
    def is_expired(self, entry: Dict) -> bool:
        return True
    
    def __repr__(self) -> str:
        return "AlwaysPredicate()"
