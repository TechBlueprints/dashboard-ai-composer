"""
Motion-Based Cache Predicate

Prevents cache refresh while in motion.
"""

from typing import Callable, Dict, Optional

from .interface import CachePredicate


class MotionPredicate(CachePredicate):
    """Prevent cache refresh while in motion.
    
    This predicate returns is_expired=False while moving, effectively
    blocking cache refreshes until motion stops.
    
    Config syntax:
        motion=stopped     (only refresh when stopped)
        motion=slow        (only refresh when speed < threshold)
        when_stopped       (alias for motion=stopped)
    
    Usage:
        predicate = MotionPredicate(
            get_motion_state=lambda: motion_manager.get_motion_dict(),
            require_stopped=True
        )
        
        # Or with speed threshold
        predicate = MotionPredicate(
            get_motion_state=motion_callback,
            max_speed_mps=3.0  # ~7 mph
        )
    
    Combine with time/distance using AllPredicate:
        all(time=60m, distance=1mi, motion=stopped)
        
        This means: expire if (time > 60m AND moved > 1mi AND currently stopped)
    """
    
    # Aliases for this predicate in config
    ALIASES = ("motion", "when_stopped", "stopped", "moving")
    
    def __init__(
        self,
        get_motion_state: Callable[[], Dict],
        require_stopped: bool = True,
        max_speed_mps: Optional[float] = None
    ):
        """Initialize motion predicate.
        
        Args:
            get_motion_state: Callback returning motion state dict with keys:
                - 'is_moving': bool
                - 'speed_mps': float (optional)
            require_stopped: If True, cache only expires when stopped
            max_speed_mps: If set, cache only expires when speed < this value
        """
        self._get_motion_state = get_motion_state
        self._require_stopped = require_stopped
        self._max_speed_mps = max_speed_mps
    
    @property
    def name(self) -> str:
        return "motion"
    
    @classmethod
    def from_string(
        cls,
        value: str,
        get_motion_state: Callable[[], Dict]
    ) -> "MotionPredicate":
        """Parse motion predicate from config string.
        
        Formats:
            - stopped, when_stopped: Only expire when stopped
            - slow, slow=3.0: Only expire when speed < threshold m/s
            - any: Always allow expiration (no motion check)
            
        Args:
            value: Config value
            get_motion_state: Motion state callback
            
        Returns:
            Configured MotionPredicate
        """
        value = value.strip().lower()
        
        # Handle "slow=3.0" format
        if value.startswith("slow="):
            try:
                speed = float(value.split("=")[1])
                return cls(
                    get_motion_state=get_motion_state,
                    require_stopped=False,
                    max_speed_mps=speed
                )
            except (ValueError, IndexError):
                pass
        
        if value in ("stopped", "when_stopped", "stop"):
            return cls(get_motion_state=get_motion_state, require_stopped=True)
        
        if value == "slow":
            # Default slow threshold: ~7 mph
            return cls(
                get_motion_state=get_motion_state,
                require_stopped=False,
                max_speed_mps=3.0
            )
        
        if value == "any":
            # No motion restriction - create a pass-through predicate
            return cls(
                get_motion_state=get_motion_state,
                require_stopped=False,
                max_speed_mps=None
            )
        
        # Default to stopped
        return cls(get_motion_state=get_motion_state, require_stopped=True)
    
    def is_expired(self, entry: Dict) -> bool:
        """Check if cache can be refreshed based on motion state.
        
        Returns False (not expired / don't refresh) if:
        - require_stopped is True and currently moving
        - max_speed_mps is set and current speed exceeds it
        
        Args:
            entry: Cache entry (not used, motion is checked in real-time)
            
        Returns:
            True if refresh is allowed, False if blocked by motion
        """
        try:
            motion_state = self._get_motion_state()
        except Exception:
            # If we can't get motion state, allow refresh
            return True
        
        if not motion_state:
            return True  # No motion data, allow refresh
        
        # Check if moving
        is_moving = motion_state.get("is_moving", False)
        
        if self._require_stopped and is_moving:
            return False  # Block refresh while moving
        
        # Check speed threshold
        if self._max_speed_mps is not None:
            speed = motion_state.get("speed_mps", 0)
            if speed is not None and speed > self._max_speed_mps:
                return False  # Block refresh while moving fast
        
        return True  # Allow refresh
    
    def is_stale_acceptable(self, entry: Dict) -> bool:
        """Stale data is always acceptable when blocked by motion.
        
        If we're moving and can't refresh, we should serve stale data.
        """
        return True
    
    def __repr__(self) -> str:
        if self._max_speed_mps is not None:
            return f"MotionPredicate(max_speed={self._max_speed_mps:.1f}mps)"
        if self._require_stopped:
            return "MotionPredicate(stopped)"
        return "MotionPredicate(any)"
