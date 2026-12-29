"""
Predicate Registry and Factory

Registers predicate types and creates them from config strings.
"""

from typing import Callable, Dict, List, Optional, Tuple, Type

from .interface import CachePredicate
from .time import TimePredicate
from .distance import DistancePredicate
from .motion import MotionPredicate
from .composite import AnyPredicate, AllPredicate, NeverPredicate, AlwaysPredicate


# Registry of predicate types by name/alias
_PREDICATE_REGISTRY: Dict[str, Type[CachePredicate]] = {}


def register_predicate(name: str, predicate_class: Type[CachePredicate]) -> None:
    """Register a predicate type.
    
    Args:
        name: Name or alias for the predicate
        predicate_class: The predicate class
    """
    _PREDICATE_REGISTRY[name.lower()] = predicate_class


def get_predicate_class(name: str) -> Optional[Type[CachePredicate]]:
    """Get a predicate class by name.
    
    Args:
        name: Predicate name or alias
        
    Returns:
        Predicate class or None
    """
    return _PREDICATE_REGISTRY.get(name.lower())


def _init_registry():
    """Initialize the default predicate registry."""
    # Time predicate
    for alias in TimePredicate.ALIASES:
        register_predicate(alias, TimePredicate)
    
    # Distance predicate
    for alias in DistancePredicate.ALIASES:
        register_predicate(alias, DistancePredicate)
    
    # Motion predicate
    for alias in MotionPredicate.ALIASES:
        register_predicate(alias, MotionPredicate)
    
    # Special predicates
    for alias in NeverPredicate.ALIASES:
        register_predicate(alias, NeverPredicate)
    
    for alias in AlwaysPredicate.ALIASES:
        register_predicate(alias, AlwaysPredicate)


# Initialize on module load
_init_registry()


def parse_predicate_spec(spec: str) -> List[Tuple[str, str]]:
    """Parse a predicate specification string.
    
    Args:
        spec: String like "time=15m" or "time=1h, distance=5mi"
        
    Returns:
        List of (name, value) tuples
        
    Examples:
        "time=15m" -> [("time", "15m")]
        "time=1h, distance=5mi" -> [("time", "1h"), ("distance", "5mi")]
        "never" -> [("never", "")]
    """
    parts = []
    
    # Split by comma
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        
        if "=" in part:
            key, value = part.split("=", 1)
            parts.append((key.strip().lower(), value.strip()))
        else:
            # Bare predicate name (like "never" or "always")
            parts.append((part.lower(), ""))
    
    return parts


def create_predicate(
    spec: str,
    get_location: Optional[Callable[[], Tuple[Optional[float], Optional[float]]]] = None,
    get_motion_state: Optional[Callable[[], Dict]] = None,
) -> CachePredicate:
    """Create a predicate from a specification string.
    
    Args:
        spec: Predicate specification like "time=15m" or "time=1h, distance=5mi"
        get_location: Location callback for distance predicates
        get_motion_state: Motion state callback for motion predicates
        
    Returns:
        Configured CachePredicate
        
    Raises:
        ValueError: If spec is invalid or missing required callbacks
        
    Examples:
        create_predicate("time=15m")
        create_predicate("time=5m, stale=168h")  # 5m fresh, 168h stale fallback
        create_predicate("time=1h, distance=5mi", get_location=lambda: (35.0, -106.0))
        create_predicate("time=1h, motion=stopped", get_motion_state=get_motion)
        create_predicate("never")
    """
    parts = parse_predicate_spec(spec)
    
    if not parts:
        # Default to 15-minute TTL
        return TimePredicate(seconds=900)
    
    # Check for stale parameter (belongs to time predicate)
    stale_value = None
    filtered_parts = []
    for name, value in parts:
        if name == "stale":
            stale_value = value
        else:
            filtered_parts.append((name, value))
    
    predicates = []
    
    for name, value in filtered_parts:
        predicate_class = get_predicate_class(name)
        
        if predicate_class is None:
            raise ValueError(f"Unknown predicate type: '{name}'")
        
        # Create the predicate
        if predicate_class == TimePredicate:
            if not value:
                raise ValueError("Time predicate requires a duration (e.g., time=15m)")
            # Include stale parameter if present
            if stale_value:
                predicates.append(TimePredicate.from_string(f"{value},stale={stale_value}"))
                stale_value = None  # Consume it
            else:
                predicates.append(TimePredicate.from_string(value))
        
        elif predicate_class == DistancePredicate:
            if not value:
                raise ValueError("Distance predicate requires a distance (e.g., distance=5mi)")
            if not get_location:
                raise ValueError("Distance predicate requires get_location callback")
            predicates.append(DistancePredicate.from_string(value, get_location))
        
        elif predicate_class == MotionPredicate:
            if not get_motion_state:
                raise ValueError("Motion predicate requires get_motion_state callback")
            predicates.append(MotionPredicate.from_string(value or "stopped", get_motion_state))
        
        elif predicate_class in (NeverPredicate, AlwaysPredicate):
            predicates.append(predicate_class())
        
        else:
            # Generic instantiation for custom predicates
            if value:
                predicates.append(predicate_class.from_string(value))
            else:
                predicates.append(predicate_class())
    
    # If we have a stale value but no time predicate, create one with default 15m
    if stale_value and not any(isinstance(p, TimePredicate) for p in predicates):
        predicates.insert(0, TimePredicate.from_string(f"15m,stale={stale_value}"))
    
    # Return single predicate or combine with AnyPredicate
    if len(predicates) == 1:
        return predicates[0]
    
    return AnyPredicate(predicates)


def create_all_predicate(
    spec: str,
    get_location: Optional[Callable] = None,
    get_motion_state: Optional[Callable[[], Dict]] = None,
) -> CachePredicate:
    """Create an AllPredicate (AND logic) from specification.
    
    Args:
        spec: Predicate specification
        get_location: Location callback
        get_motion_state: Motion state callback
        
    Returns:
        AllPredicate that requires ALL conditions
    """
    parts = parse_predicate_spec(spec)
    
    if len(parts) <= 1:
        return create_predicate(spec, get_location, get_motion_state)
    
    predicates = []
    for name, value in parts:
        single_spec = f"{name}={value}" if value else name
        predicates.append(create_predicate(single_spec, get_location, get_motion_state))
    
    return AllPredicate(predicates)
