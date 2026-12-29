"""
Tests for Cache Predicates.

Run with: pytest tests/test_cache_predicates.py -v
"""

import pytest
import time
from unittest.mock import MagicMock

from providers.cache.predicates import (
    TimePredicate,
    DistancePredicate,
    MotionPredicate,
    AnyPredicate,
    AllPredicate,
    create_predicate,
)


class TestTimePredicate:
    """Test time-based cache expiration."""
    
    def test_fresh_entry_not_expired(self):
        """Entry created just now should not be expired."""
        predicate = TimePredicate(seconds=60)
        entry = {"timestamp": time.time()}
        
        assert predicate.is_expired(entry) is False
    
    def test_old_entry_is_expired(self):
        """Entry older than TTL should be expired."""
        predicate = TimePredicate(seconds=60)
        entry = {"timestamp": time.time() - 120}  # 2 minutes ago
        
        assert predicate.is_expired(entry) is True
    
    def test_missing_timestamp_is_expired(self):
        """Entry without timestamp should be considered expired."""
        predicate = TimePredicate(seconds=60)
        entry = {}
        
        assert predicate.is_expired(entry) is True
    
    def test_from_string_minutes(self):
        """Parse '15m' duration string."""
        predicate = TimePredicate.from_string("15m")
        
        assert predicate.ttl_seconds == 900
    
    def test_from_string_hours(self):
        """Parse '2h' duration string."""
        predicate = TimePredicate.from_string("2h")
        
        assert predicate.ttl_seconds == 7200
    
    def test_from_string_with_stale(self):
        """Parse duration with stale parameter."""
        predicate = TimePredicate.from_string("5m,stale=24h")
        
        assert predicate.ttl_seconds == 300
        assert predicate.stale_seconds == 86400
    
    def test_stale_acceptable_within_limit(self):
        """Stale data within limit should be acceptable."""
        predicate = TimePredicate(seconds=60, stale_seconds=3600)
        entry = {"timestamp": time.time() - 1800}  # 30 min ago
        
        # Expired (> 60s) but stale is acceptable (< 3600s)
        assert predicate.is_expired(entry) is True
        assert predicate.is_stale_acceptable(entry) is True
    
    def test_stale_rejected_beyond_limit(self):
        """Stale data beyond limit should be rejected."""
        predicate = TimePredicate(seconds=60, stale_seconds=3600)
        entry = {"timestamp": time.time() - 7200}  # 2 hours ago
        
        # Expired AND beyond stale limit
        assert predicate.is_expired(entry) is True
        assert predicate.is_stale_acceptable(entry) is False
    
    def test_unlimited_stale(self):
        """No stale limit should always accept stale data."""
        predicate = TimePredicate(seconds=60, stale_seconds=None)
        entry = {"timestamp": time.time() - 86400 * 30}  # 30 days ago
        
        assert predicate.is_stale_acceptable(entry) is True


class TestDistancePredicate:
    """Test distance-based cache expiration."""
    
    def test_same_location_not_expired(self):
        """Entry at same location should not be expired."""
        predicate = DistancePredicate(
            miles=1.0,
            get_location=lambda: (43.3, -72.0)
        )
        entry = {
            "metadata": {
                "location": {"lat": 43.3, "lon": -72.0}
            }
        }
        
        assert predicate.is_expired(entry) is False
    
    def test_distant_location_is_expired(self):
        """Entry from distant location should be expired."""
        predicate = DistancePredicate(
            miles=1.0,
            get_location=lambda: (43.3, -72.0)
        )
        entry = {
            "metadata": {
                "location": {"lat": 44.3, "lon": -72.0}  # ~69 miles away
            }
        }
        
        assert predicate.is_expired(entry) is True
    
    def test_no_cached_location_not_expired(self):
        """Entry without location metadata should not be expired."""
        predicate = DistancePredicate(
            miles=1.0,
            get_location=lambda: (43.3, -72.0)
        )
        entry = {}
        
        assert predicate.is_expired(entry) is False
    
    def test_from_string_miles(self):
        """Parse '5mi' distance string."""
        predicate = DistancePredicate.from_string(
            "5mi",
            get_location=lambda: (0, 0)
        )
        
        assert predicate.threshold_miles == 5.0
    
    def test_from_string_kilometers(self):
        """Parse '10km' distance string."""
        predicate = DistancePredicate.from_string(
            "10km",
            get_location=lambda: (0, 0)
        )
        
        # 10 km ≈ 6.21 miles
        assert abs(predicate.threshold_miles - 6.21371) < 0.01
    
    def test_on_store_adds_location(self):
        """on_store should add current location to entry."""
        predicate = DistancePredicate(
            miles=1.0,
            get_location=lambda: (43.8, -72.5)
        )
        entry = {"data": "test"}
        
        result = predicate.on_store(entry)
        
        assert result["metadata"]["location"]["lat"] == 43.8
        assert result["metadata"]["location"]["lon"] == -72.5


class TestMotionPredicate:
    """Test motion-based cache policies."""
    
    def test_stopped_allows_expiry(self):
        """When stopped, cache should be allowed to expire."""
        predicate = MotionPredicate(
            get_motion_state=lambda: {"is_moving": False, "speed_mps": 0},
            require_stopped=True
        )
        entry = {}
        
        assert predicate.is_expired(entry) is True
    
    def test_moving_blocks_expiry(self):
        """When moving, cache should not expire (blocked)."""
        predicate = MotionPredicate(
            get_motion_state=lambda: {"is_moving": True, "speed_mps": 20.0},
            require_stopped=True
        )
        entry = {}
        
        assert predicate.is_expired(entry) is False
    
    def test_slow_speed_allows_expiry(self):
        """When moving slowly, cache should expire if using speed threshold."""
        predicate = MotionPredicate(
            get_motion_state=lambda: {"is_moving": True, "speed_mps": 2.0},
            require_stopped=False,
            max_speed_mps=3.0  # 3 m/s threshold
        )
        entry = {}
        
        assert predicate.is_expired(entry) is True  # 2 < 3, allowed
    
    def test_fast_speed_blocks_expiry(self):
        """When moving fast, cache should not expire."""
        predicate = MotionPredicate(
            get_motion_state=lambda: {"is_moving": True, "speed_mps": 20.0},
            require_stopped=False,
            max_speed_mps=3.0
        )
        entry = {}
        
        assert predicate.is_expired(entry) is False  # 20 > 3, blocked
    
    def test_from_string_stopped(self):
        """Parse 'stopped' motion predicate."""
        predicate = MotionPredicate.from_string(
            "stopped",
            get_motion_state=lambda: {"is_moving": False}
        )
        
        assert predicate._require_stopped is True
    
    def test_stale_always_acceptable(self):
        """Stale data should always be acceptable when motion blocks refresh."""
        predicate = MotionPredicate(
            get_motion_state=lambda: {"is_moving": True},
            require_stopped=True
        )
        entry = {"timestamp": 0}  # Very old
        
        assert predicate.is_stale_acceptable(entry) is True


class TestCompositePredicates:
    """Test composite predicate logic."""
    
    def test_any_predicate_expires_if_one_expires(self):
        """AnyPredicate should expire if ANY child expires."""
        always_expired = MagicMock()
        always_expired.is_expired.return_value = True
        
        never_expired = MagicMock()
        never_expired.is_expired.return_value = False
        
        predicate = AnyPredicate([never_expired, always_expired])
        entry = {}
        
        assert predicate.is_expired(entry) is True
    
    def test_any_predicate_fresh_if_all_fresh(self):
        """AnyPredicate should be fresh only if ALL children are fresh."""
        never_expired1 = MagicMock()
        never_expired1.is_expired.return_value = False
        
        never_expired2 = MagicMock()
        never_expired2.is_expired.return_value = False
        
        predicate = AnyPredicate([never_expired1, never_expired2])
        entry = {}
        
        assert predicate.is_expired(entry) is False
    
    def test_all_predicate_expires_only_if_all_expire(self):
        """AllPredicate should expire only if ALL children expire."""
        always_expired = MagicMock()
        always_expired.is_expired.return_value = True
        
        never_expired = MagicMock()
        never_expired.is_expired.return_value = False
        
        predicate = AllPredicate([never_expired, always_expired])
        entry = {}
        
        # One is fresh, so composite is fresh
        assert predicate.is_expired(entry) is False
    
    def test_all_predicate_expires_when_all_expire(self):
        """AllPredicate should expire when all children expire."""
        always_expired1 = MagicMock()
        always_expired1.is_expired.return_value = True
        
        always_expired2 = MagicMock()
        always_expired2.is_expired.return_value = True
        
        predicate = AllPredicate([always_expired1, always_expired2])
        entry = {}
        
        assert predicate.is_expired(entry) is True


class TestPredicateFactory:
    """Test creating predicates from config strings."""
    
    def test_create_time_predicate(self):
        """Create time predicate from string."""
        predicate = create_predicate("time=30m")
        
        assert isinstance(predicate, TimePredicate)
        assert predicate.ttl_seconds == 1800
    
    def test_create_distance_predicate(self):
        """Create distance predicate from string."""
        predicate = create_predicate(
            "distance=5mi",
            get_location=lambda: (43.3, -72.0)
        )
        
        assert isinstance(predicate, DistancePredicate)
        assert predicate.threshold_miles == 5.0
    
    def test_create_composite(self):
        """Create composite predicate from multiple specs."""
        predicate = create_predicate(
            "time=1h, distance=10mi",
            get_location=lambda: (43.3, -72.0)
        )
        
        # Should be AnyPredicate with two children
        assert isinstance(predicate, AnyPredicate)
    
    def test_missing_location_callback_raises(self):
        """Distance predicate without location callback should raise."""
        with pytest.raises(ValueError, match="get_location"):
            create_predicate("distance=5mi")
