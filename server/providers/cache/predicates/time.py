"""
Time-Based Cache Predicate

Expires cache entries after a specified duration.
"""

import re
import time
from typing import Dict

from .interface import CachePredicate


class TimePredicate(CachePredicate):
    """Expire cache entries after a time duration.
    
    Config syntax:
        time=15m                   (15 minutes, unlimited stale)
        time=15m,stale=24h         (15 min fresh, 24h stale acceptable)
        time=5m,stale=168h         (5 min fresh, 1 week stale fallback)
        ttl=1h                     (alias)
        duration=30m               (alias)
    
    The stale timeout defines how long expired data can still be served
    as a fallback when the upstream provider fails.
    
    Usage:
        predicate = TimePredicate(seconds=900)
        predicate = TimePredicate(seconds=300, stale_seconds=604800)  # 5m fresh, 1 week stale
        predicate = TimePredicate.from_string("5m,stale=168h")
        
        if predicate.is_expired(cache_entry):
            # Try to refresh cache
            try:
                data = provider.get_data()
            except Exception:
                if predicate.is_stale_acceptable(cache_entry):
                    return cache_entry["data"]  # Serve stale
                raise
    """
    
    # Aliases for this predicate in config
    ALIASES = ("time", "ttl", "duration", "expires")
    
    def __init__(self, seconds: float, stale_seconds: float = None):
        """Initialize time predicate.
        
        Args:
            seconds: Time-to-live in seconds (when data is considered fresh)
            stale_seconds: Maximum age for stale fallback (None = unlimited)
        """
        if seconds <= 0:
            raise ValueError("TTL must be positive")
        self._ttl = seconds
        self._stale_ttl = stale_seconds  # None means unlimited stale
    
    @property
    def name(self) -> str:
        return "time"
    
    @property
    def ttl_seconds(self) -> float:
        """Get the TTL in seconds."""
        return self._ttl
    
    @property
    def stale_seconds(self) -> float:
        """Get the stale TTL in seconds (None if unlimited)."""
        return self._stale_ttl
    
    @classmethod
    def _parse_duration(cls, duration: str) -> float:
        """Parse a duration string to seconds.
        
        Args:
            duration: Duration string like "15m", "1h", "24h"
            
        Returns:
            Duration in seconds
            
        Raises:
            ValueError: If format is invalid
        """
        duration = duration.strip().lower()
        
        match = re.match(
            r'^(\d+(?:\.\d+)?)\s*'
            r'(s|sec|second|seconds|'
            r'm|min|minute|minutes|'
            r'h|hr|hour|hours|'
            r'd|day|days)$',
            duration
        )
        
        if not match:
            raise ValueError(
                f"Invalid duration format: '{duration}'. "
                "Expected: 30s, 15m, 1h, 24h, etc."
            )
        
        value = float(match.group(1))
        unit = match.group(2)
        
        multipliers = {
            's': 1, 'sec': 1, 'second': 1, 'seconds': 1,
            'm': 60, 'min': 60, 'minute': 60, 'minutes': 60,
            'h': 3600, 'hr': 3600, 'hour': 3600, 'hours': 3600,
            'd': 86400, 'day': 86400, 'days': 86400,
        }
        
        return value * multipliers[unit]
    
    @classmethod
    def from_string(cls, duration: str) -> "TimePredicate":
        """Parse duration string with optional stale timeout.
        
        Formats:
            - 30s, 30sec, 30 seconds
            - 15m, 15min, 15 minutes
            - 1h, 1hr, 1 hour, 1 hours
            - 1d, 1 day, 1 days
            - 5m,stale=168h  (5 min fresh, 1 week stale fallback)
            
        Args:
            duration: Duration string, optionally with stale parameter
            
        Returns:
            Configured TimePredicate
            
        Raises:
            ValueError: If format is invalid
        """
        duration = duration.strip()
        
        # Check for stale parameter: "5m,stale=168h" or "5m, stale=168h"
        stale_seconds = None
        if "stale=" in duration.lower():
            parts = re.split(r',\s*stale=', duration, flags=re.IGNORECASE)
            if len(parts) == 2:
                duration = parts[0].strip()
                stale_seconds = cls._parse_duration(parts[1].strip())
        
        ttl_seconds = cls._parse_duration(duration)
        return cls(seconds=ttl_seconds, stale_seconds=stale_seconds)
    
    def is_expired(self, entry: Dict) -> bool:
        """Check if entry has exceeded TTL (needs refresh).
        
        Args:
            entry: Cache entry with 'timestamp' field
            
        Returns:
            True if entry is older than TTL
        """
        timestamp = entry.get("timestamp")
        if timestamp is None:
            return True  # No timestamp = expired
        
        age = time.time() - timestamp
        return age > self._ttl
    
    def is_stale_acceptable(self, entry: Dict) -> bool:
        """Check if stale data can be served as fallback.
        
        Called when cache is expired AND upstream failed.
        Returns True if the stale data is within the stale timeout.
        
        Args:
            entry: Cache entry with 'timestamp' field
            
        Returns:
            True if stale data can be used as fallback
        """
        # If no stale limit, always accept stale data
        if self._stale_ttl is None:
            return True
        
        timestamp = entry.get("timestamp")
        if timestamp is None:
            return False  # No timestamp = don't trust it
        
        age = time.time() - timestamp
        return age <= self._stale_ttl
    
    def time_remaining(self, entry: Dict) -> float:
        """Get seconds until entry expires.
        
        Args:
            entry: Cache entry
            
        Returns:
            Seconds until expiry (negative if already expired)
        """
        timestamp = entry.get("timestamp", 0)
        age = time.time() - timestamp
        return self._ttl - age
    
    def _format_duration(self, seconds: float) -> str:
        """Format seconds as human-readable duration."""
        if seconds >= 86400:
            return f"{seconds / 86400:.1f}d"
        elif seconds >= 3600:
            return f"{seconds / 3600:.1f}h"
        elif seconds >= 60:
            return f"{seconds / 60:.1f}m"
        else:
            return f"{seconds:.1f}s"
    
    def __repr__(self) -> str:
        ttl_str = self._format_duration(self._ttl)
        if self._stale_ttl is not None:
            stale_str = self._format_duration(self._stale_ttl)
            return f"TimePredicate({ttl_str}, stale={stale_str})"
        return f"TimePredicate({ttl_str})"
