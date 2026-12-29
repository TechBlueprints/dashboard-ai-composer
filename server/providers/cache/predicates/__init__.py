"""
Cache Expiration Predicates

Predicates determine when cached data should be considered expired.
Each predicate implements the CachePredicate interface.

Predicate types:
- **time** - Expire after a duration (15m, 1h, 24h)
- **distance** - Expire when location changes beyond threshold
- **motion** - Only expire when stopped or moving slowly
- **composite** - Combine multiple predicates (expires when ANY triggers)

Config syntax:
    time=15m
    distance=5mi
    motion=stopped
    time=1h, distance=5mi, motion=stopped

Usage:
    from providers.cache.predicates import create_predicate, TimePredicate
    
    # From config string
    predicate = create_predicate("time=15m, distance=5mi", get_location=...)
    
    # Direct instantiation
    predicate = TimePredicate(seconds=900)
"""

from .interface import CachePredicate
from .time import TimePredicate
from .distance import DistancePredicate
from .motion import MotionPredicate
from .composite import CompositePredicate, AnyPredicate, AllPredicate
from .registry import create_predicate, register_predicate, parse_predicate_spec

__all__ = [
    # Interface
    "CachePredicate",
    
    # Implementations
    "TimePredicate",
    "DistancePredicate",
    "MotionPredicate",
    "CompositePredicate",
    "AnyPredicate",
    "AllPredicate",
    
    # Factory
    "create_predicate",
    "register_predicate",
    "parse_predicate_spec",
]
