"""
Tests for Motion Manager.

Run with: pytest tests/test_motion_manager.py -v
"""

import pytest
from unittest.mock import MagicMock, patch


class TestMotionManager:
    """Test the motion manager provider."""
    
    def test_initial_state_is_stopped(self):
        """Initial motion state should be stopped."""
        from providers.motion import MotionManager
        
        location_provider = MagicMock()
        location_provider.get_location.return_value = None
        
        manager = MotionManager(
            location_provider=location_provider,
            gps_poll_interval=1.0
        )
        
        state = manager.get_state()
        
        assert state.is_moving is False
    
    def test_get_motion_dict(self):
        """get_motion_dict should return motion state as dictionary."""
        from providers.motion import MotionManager
        
        location_provider = MagicMock()
        location_provider.get_location.return_value = None
        
        manager = MotionManager(location_provider=location_provider)
        
        motion = manager.get_motion_dict()
        
        assert "is_moving" in motion
        assert isinstance(motion.get("is_moving"), bool)
    
    def test_set_anchor(self):
        """Should allow manually setting anchor location."""
        from providers.motion import MotionManager
        
        location_provider = MagicMock()
        location_provider.get_location.return_value = None
        
        manager = MotionManager(location_provider=location_provider)
        
        manager.set_anchor(lat=44.0, lon=-72.5)
        
        anchor = manager.get_anchor_dict()
        # Check for latitude in either format
        lat = anchor.get("latitude") or anchor.get("lat")
        assert lat is not None
        assert abs(lat - 44.0) < 0.01
    
    def test_get_anchor_dict(self):
        """get_anchor_dict should return anchor location as dictionary."""
        from providers.motion import MotionManager
        
        location_provider = MagicMock()
        location_provider.get_location.return_value = None
        
        manager = MotionManager(location_provider=location_provider)
        manager.set_anchor(lat=43.9, lon=-72.5)
        
        anchor = manager.get_anchor_dict()
        
        assert isinstance(anchor, dict)
    
    def test_get_gps_dict(self):
        """get_gps_dict should return GPS data as dictionary."""
        from providers.motion import MotionManager
        
        location_provider = MagicMock()
        location_provider.get_location.return_value = None
        
        manager = MotionManager(location_provider=location_provider)
        
        gps = manager.get_gps_dict()
        
        assert isinstance(gps, dict)
    
    def test_name_property(self):
        """MotionManager should have a name property."""
        from providers.motion import MotionManager
        
        manager = MotionManager(location_provider=None)
        
        assert hasattr(manager, 'name')
        assert manager.name is not None
    
    def test_clear_anchor(self):
        """clear_anchor should remove anchor position."""
        from providers.motion import MotionManager
        
        manager = MotionManager(location_provider=None)
        
        manager.set_anchor(lat=43.9, lon=-72.5)
        manager.clear_anchor()
        
        anchor = manager.get_anchor_dict()
        lat = anchor.get("latitude") or anchor.get("lat")
        # Anchor should be cleared (None or empty)
        assert lat is None or anchor == {}
    
    def test_callbacks_stored(self):
        """Callbacks should be stored for later invocation."""
        from providers.motion import MotionManager
        
        on_stopped = MagicMock()
        on_started = MagicMock()
        on_move = MagicMock()
        
        manager = MotionManager(
            location_provider=None,
            on_motion_stopped=on_stopped,
            on_motion_started=on_started,
            on_significant_move=on_move
        )
        
        assert manager._on_motion_stopped == on_stopped
        assert manager._on_motion_started == on_started
        assert manager._on_significant_move == on_move


CAMP = (44.80, -73.10)
DOWNTOWN = (44.50, -73.00)


class TestInitialAnchorDeferral:
    """At boot the first poll often falls through to IP geolocation before
    the router session is up; that coarse fix must not become the anchor
    (and sweep the metro area) while a precise fix is still likely."""

    def _manager(self, **kwargs):
        from providers.motion import MotionManager
        kwargs.setdefault("location_provider", None)
        return MotionManager(**kwargs)

    def _fix(self, manager, latlon, accuracy):
        manager._update_gps(lat=latlon[0], lon=latlon[1], speed_ms=0,
                            source="test", accuracy=accuracy)

    def test_coarse_first_fix_is_deferred(self):
        on_initial = MagicMock()
        manager = self._manager(on_initial_position=on_initial,
                                initial_precise_wait_s=120)
        self._fix(manager, DOWNTOWN, accuracy=5000)  # ip-geolocation

        assert manager.get_anchor_dict()["latitude"] is None
        on_initial.assert_not_called()
        # GPS state itself still updates
        assert abs(manager.get_gps_dict()["latitude"] - DOWNTOWN[0]) < 0.001

    def test_precise_fix_after_coarse_sets_anchor(self):
        manager = self._manager(initial_precise_wait_s=120)
        self._fix(manager, DOWNTOWN, accuracy=5000)
        self._fix(manager, CAMP, accuracy=10)

        anchor = manager.get_anchor_dict()
        assert abs(anchor["latitude"] - CAMP[0]) < 0.001

    def test_coarse_fix_accepted_after_wait(self):
        manager = self._manager(initial_precise_wait_s=120)
        self._fix(manager, DOWNTOWN, accuracy=5000)
        manager._first_coarse_fix_at -= 121  # pretend the wait elapsed
        self._fix(manager, DOWNTOWN, accuracy=5000)

        anchor = manager.get_anchor_dict()
        assert abs(anchor["latitude"] - DOWNTOWN[0]) < 0.001

    def test_zero_wait_accepts_coarse_immediately(self):
        manager = self._manager(initial_precise_wait_s=0)
        self._fix(manager, DOWNTOWN, accuracy=5000)
        assert abs(manager.get_anchor_dict()["latitude"] - DOWNTOWN[0]) < 0.001


class TestSignificantMoveDebounce:
    """A single-poll GPS blip must not move the anchor; a sustained move must."""

    def _manager(self, **kwargs):
        from providers.motion import MotionManager
        kwargs.setdefault("location_provider", None)
        kwargs.setdefault("move_confirm_fixes", 3)
        return MotionManager(**kwargs)

    def _fix(self, manager, latlon, accuracy=10):
        manager._update_gps(lat=latlon[0], lon=latlon[1], speed_ms=0,
                            source="test", accuracy=accuracy)

    def test_single_blip_does_not_move_anchor(self):
        on_move = MagicMock()
        manager = self._manager(on_significant_move=on_move)
        self._fix(manager, CAMP)  # initial anchor

        self._fix(manager, DOWNTOWN)   # one-poll blip
        self._fix(manager, CAMP)    # back to reality

        anchor = manager.get_anchor_dict()
        assert abs(anchor["latitude"] - CAMP[0]) < 0.001
        on_move.assert_not_called()

    def test_sustained_move_reanchors_after_confirmation(self):
        on_move = MagicMock()
        manager = self._manager(on_significant_move=on_move)
        self._fix(manager, CAMP)

        for _ in range(3):
            self._fix(manager, DOWNTOWN)

        anchor = manager.get_anchor_dict()
        assert abs(anchor["latitude"] - DOWNTOWN[0]) < 0.001

    def test_streak_resets_when_position_returns(self):
        manager = self._manager()
        self._fix(manager, CAMP)

        # Two far fixes, then home again — streak must reset
        self._fix(manager, DOWNTOWN)
        self._fix(manager, DOWNTOWN)
        self._fix(manager, CAMP)
        self._fix(manager, DOWNTOWN)
        self._fix(manager, DOWNTOWN)

        anchor = manager.get_anchor_dict()
        assert abs(anchor["latitude"] - CAMP[0]) < 0.001

    def test_coarse_fix_never_moves_precise_anchor(self):
        """Cell-tower/IP fallback fixes must not move a GPS-set anchor,
        even when sustained (e.g. router API down for an hour)."""
        on_move = MagicMock()
        manager = self._manager(on_significant_move=on_move)
        self._fix(manager, CAMP, accuracy=10)  # real GPS anchor

        for _ in range(10):
            self._fix(manager, DOWNTOWN, accuracy=5000)  # ip-geolocation

        anchor = manager.get_anchor_dict()
        assert abs(anchor["latitude"] - CAMP[0]) < 0.001
        on_move.assert_not_called()

    def test_coarse_fix_can_move_coarse_anchor(self):
        """With no GPS at all, coarse fixes still track location."""
        manager = self._manager(initial_precise_wait_s=0)
        self._fix(manager, CAMP, accuracy=5000)  # coarse initial anchor

        for _ in range(3):
            self._fix(manager, DOWNTOWN, accuracy=5000)

        anchor = manager.get_anchor_dict()
        assert abs(anchor["latitude"] - DOWNTOWN[0]) < 0.001

    def test_precise_fix_moves_anchor_after_coarse_period(self):
        """GPS coming back after a coarse-blocked period re-anchors normally."""
        manager = self._manager()
        self._fix(manager, CAMP, accuracy=10)
        for _ in range(5):
            self._fix(manager, DOWNTOWN, accuracy=5000)  # blocked

        for _ in range(3):
            self._fix(manager, DOWNTOWN, accuracy=10)  # real GPS agrees

        anchor = manager.get_anchor_dict()
        assert abs(anchor["latitude"] - DOWNTOWN[0]) < 0.001

    def test_manual_anchor_treated_as_precise(self):
        manager = self._manager()
        manager.set_anchor(*CAMP)

        for _ in range(10):
            self._fix(manager, DOWNTOWN, accuracy=5000)

        anchor = manager.get_anchor_dict()
        assert abs(anchor["latitude"] - CAMP[0]) < 0.001

    def test_small_moves_never_reanchor(self):
        manager = self._manager()
        self._fix(manager, CAMP)
        nearby = (CAMP[0] + 0.01, CAMP[1])  # ~0.7 miles

        for _ in range(5):
            self._fix(manager, nearby)

        anchor = manager.get_anchor_dict()
        assert abs(anchor["latitude"] - CAMP[0]) < 0.001


class TestALostGpsFix:
    """Under way the router loses its position, and a cell tower or the
    internet address answers instead. Neither knows a speed."""

    ROAD = {"lat": 43.90, "lon": -72.50, "accuracy": 10, "speed": 27.0, "source": "peplink-gps"}
    GUESS = {"lat": 44.30, "lon": -72.90, "accuracy": 4000, "source": "cell-tower"}

    @pytest.fixture
    def under_way(self, monkeypatch):
        from providers.motion import MotionManager
        from providers.motion import motion_manager as module

        clock = [1000.0]
        monkeypatch.setattr(module.time, "time", lambda: clock[0])
        source = MagicMock()
        source.get_location.return_value = dict(self.ROAD)
        log = []
        manager = MotionManager(location_provider=source, log_func=log.append)

        def then(seconds, fix):
            clock[0] += seconds
            source.get_location.return_value = dict(fix) if fix else None
            manager.poll_location()
            manager._update_motion_state()
            return manager.get_state()

        assert then(0, self.ROAD).is_moving
        return then, log

    def test_it_is_no_stop_and_the_map_does_not_jump(self, under_way):
        then, log = under_way
        before = then(5, self.ROAD)
        for _ in range(3):
            lost = then(60, self.GUESS)
            assert lost.is_moving and lost.last_stopped is None
            assert (lost.latitude, lost.longitude) == (43.90, -72.50)
            assert lost.gps_source == "peplink-gps" and lost.speed_ms == 27.0
            # as old as it is, for the page to say so
            assert lost.gps_updated == before.gps_updated
        assert len([line for line in log if "No GPS fix" in line]) == 1

    def test_the_router_finds_itself_again(self, under_way):
        then, _ = under_way
        then(60, self.GUESS)
        back = then(60, {**self.ROAD, "lat": 43.95, "speed": 0.0})
        assert back.latitude == 43.95 and not back.is_moving and back.last_stopped

    def test_after_the_hold_the_guess_is_taken(self, under_way):
        then, _ = under_way
        after = then(301, self.GUESS)
        assert not after.is_moving and after.speed_mph == 0
        assert (after.latitude, after.gps_source) == (44.30, "cell-tower")

    def test_a_speed_read_long_ago_keeps_nobody_moving_when_nothing_answers(self, under_way):
        then, _ = under_way
        assert then(200, None).is_moving
        stopped = then(200, None)
        assert not stopped.is_moving and stopped.speed_mph == stopped.speed_ms == 0

    def test_a_dashboard_with_no_receiver_takes_every_place_at_once(self):
        from providers.motion import MotionManager

        source = MagicMock()
        manager = MotionManager(location_provider=source, log_func=lambda line: None)
        for lat in (43.9, 44.3):
            source.get_location.return_value = {"lat": lat, "lon": -72.5, "source": "itinerary", "accuracy": 50}
            manager.poll_location()
            assert manager.get_state().latitude == lat


class TestMotionManagerState:
    """Test motion manager state handling."""
    
    def test_get_state_returns_motionstate(self):
        """get_state should return a MotionState object."""
        from providers.motion import MotionManager
        from providers.motion.motion_manager import MotionState
        
        manager = MotionManager(location_provider=None)
        
        state = manager.get_state()
        
        assert isinstance(state, MotionState)
    
    def test_motion_state_has_expected_attributes(self):
        """MotionState should have all expected attributes."""
        from providers.motion.motion_manager import MotionState
        
        state = MotionState()
        
        # Check required attributes exist
        assert hasattr(state, 'is_moving')
        assert hasattr(state, 'latitude')
        assert hasattr(state, 'longitude')
        assert hasattr(state, 'speed_mph')
        assert hasattr(state, 'anchor_lat')
        assert hasattr(state, 'anchor_lon')
    
    def test_motion_state_defaults(self):
        """MotionState should have sensible defaults."""
        from providers.motion.motion_manager import MotionState
        
        state = MotionState()
        
        assert state.is_moving is False
        assert state.latitude is None
        assert state.speed_mph == 0.0


class TestMotionManagerThreading:
    """Test motion manager start/stop behavior."""
    
    def test_start_creates_threads(self):
        """start() should create worker threads."""
        from providers.motion import MotionManager
        
        location_provider = MagicMock()
        location_provider.get_location.return_value = None
        
        manager = MotionManager(
            location_provider=location_provider,
            gps_poll_interval=10.0  # Long interval to avoid actual polling
        )
        
        manager.start()
        
        # Check that threads were created
        assert manager._running is True
        
        manager.stop()
    
    def test_stop_stops_threads(self):
        """stop() should stop worker threads."""
        from providers.motion import MotionManager
        
        manager = MotionManager(location_provider=None)
        
        manager.start()
        manager.stop()
        
        assert manager._running is False


class TestHaversineDistance:
    """Test the distance calculation function."""
    
    def test_same_point_is_zero(self):
        """Distance from a point to itself should be 0."""
        from providers.motion.motion_manager import MotionManager
        
        distance = MotionManager._haversine_miles(43.9, -72.5, 43.9, -72.5)
        
        assert distance == 0
    
    def test_known_distance(self):
        """Test with a known distance (Quarry City to Alder Bend City ~25 mi)."""
        from providers.motion.motion_manager import MotionManager
        
        # Quarry City
        lat1, lon1 = 44.20, -72.70
        # Alder Bend City
        lat2, lon2 = 44.50, -73.00
        
        distance = MotionManager._haversine_miles(lat1, lon1, lat2, lon2)
        
        # Should be roughly 20-35 miles
        assert 15 < distance < 40
