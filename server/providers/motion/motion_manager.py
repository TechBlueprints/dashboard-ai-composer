"""
Motion Manager.

Manages GPS polling, motion detection, anchor position tracking,
and significant move detection for the dashboard.

This consolidates all motion-related state management:
- GPS state (lat, lon, speed)
- Motion state (is_moving, speed_mph, last transitions)
- Anchor position (reference point for significant move detection)
- Significant move detection with callbacks
"""

import math
import threading
import time
from datetime import datetime
from typing import Optional, Callable, Dict, Any
from dataclasses import dataclass, field


@dataclass
class MotionState:
    """Current motion state snapshot."""
    # GPS data
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    speed_ms: float = 0.0
    speed_mph: float = 0.0
    gps_updated: Optional[str] = None
    gps_source: str = "unknown"
    gps_accuracy: Optional[float] = None  # meters; None = unknown
    
    # Motion detection
    is_moving: bool = False
    motion_updated: Optional[str] = None
    last_stopped: Optional[str] = None
    last_started_moving: Optional[str] = None
    
    # Anchor position (for significant move detection)
    anchor_lat: Optional[float] = None
    anchor_lon: Optional[float] = None
    anchor_updated: Optional[str] = None
    distance_from_anchor: float = 0.0
    anchor_accuracy: Optional[float] = None  # accuracy of the fix that set it


class MotionManager:
    """Manages motion detection, GPS polling, and anchor tracking.
    
    Usage:
        from providers import ProviderFactory
        from providers.motion import MotionManager
        
        providers = ProviderFactory(config, secrets)
        motion = MotionManager(
            location_provider=providers.location(),
            motion_threshold_mph=20.0,
            significant_move_miles=5.0,
            on_motion_stopped=my_callback,
            on_significant_move=my_other_callback
        )
        
        motion.start()  # Start background polling
        
        state = motion.get_state()
        print(f"Moving: {state.is_moving}, Speed: {state.speed_mph} mph")
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Moving or stopped follows from positions over time and limits set once."
        ),
    }
    
    def __init__(
        self,
        location_provider=None,
        gps_poll_interval: float = 5.0,
        motion_check_interval: float = 15.0,
        motion_threshold_mph: float = 20.0,
        significant_move_miles: float = 5.0,
        stopped_delay_seconds: float = 60.0,
        move_confirm_fixes: int = 3,
        precise_accuracy_m: float = 500.0,
        initial_precise_wait_s: float = 120.0,
        gps_hold_seconds: float = 300.0,
        on_motion_stopped: Optional[Callable[[], None]] = None,
        on_motion_started: Optional[Callable[[], None]] = None,
        on_significant_move: Optional[Callable[[float, float], None]] = None,
        on_initial_position: Optional[Callable[[float, float], None]] = None,
        log_func: Optional[Callable[[str], None]] = None
    ):
        """Initialize the motion manager.
        
        Args:
            location_provider: LocationProvider for GPS data
            gps_poll_interval: Seconds between GPS polls
            motion_check_interval: Seconds between motion checks
            motion_threshold_mph: Speed threshold for "moving" state
            significant_move_miles: Distance threshold for significant move
            stopped_delay_seconds: Delay before triggering on_motion_stopped
            move_confirm_fixes: Consecutive far fixes required before the
                anchor moves (a single-poll GPS blip must not re-anchor)
            precise_accuracy_m: Fixes with worse accuracy than this (cell
                tower / IP geolocation fallbacks) may never move an anchor
                that was set by a precise fix
            initial_precise_wait_s: With no anchor yet, hold off on a coarse
                fix for this long waiting for a precise one (at boot the
                router session isn't up for the first poll or two, and the
                IP-geolocation fallback would anchor — and sweep — the metro
                area). 0 accepts the first fix of any accuracy.
            gps_hold_seconds: After a fix from a receiver that knows the
                speed, how long one from a source that knows none (cell
                tower, IP geolocation) changes nothing. Under way a lost fix
                is no stop, and the map must not jump to a guess. The time of
                the position stays that of the last fix, so what shows it can
                say how old it is. 0 takes any fix at once
            on_motion_stopped: Callback when motion stops (after delay)
            on_motion_started: Callback when motion starts
            on_significant_move: Callback(lat, lon) on significant move
            on_initial_position: Callback(lat, lon) on first position fix
            log_func: Logging function
        """
        self._location_provider = location_provider
        self._gps_poll_interval = gps_poll_interval
        self._motion_check_interval = motion_check_interval
        self._motion_threshold_mph = motion_threshold_mph
        self._significant_move_miles = significant_move_miles
        self._stopped_delay_seconds = stopped_delay_seconds
        self._move_confirm_fixes = max(1, move_confirm_fixes)
        self._precise_accuracy_m = precise_accuracy_m
        self._initial_precise_wait_s = max(0.0, initial_precise_wait_s)
        self._gps_hold_s = max(0.0, gps_hold_seconds)
        
        # Callbacks
        self._on_motion_stopped = on_motion_stopped
        self._on_motion_started = on_motion_started
        self._on_significant_move = on_significant_move
        self._on_initial_position = on_initial_position
        self._log = log_func or print
        
        # State
        self._lock = threading.Lock()
        self._state = MotionState()
        
        # Worker threads
        self._running = False
        self._gps_thread: Optional[threading.Thread] = None
        self._motion_thread: Optional[threading.Thread] = None
        
        # Stop delay tracking
        self._stop_pending = False

        # Significant-move debounce (guarded by self._lock)
        self._move_streak = 0
        self._coarse_move_logged = False
        # Initial-anchor deferral: when the first coarse fix arrived
        self._first_coarse_fix_at: Optional[float] = None
        # When a source last said the speed; None = none has, or it is let go
        self._speed_read_at: Optional[float] = None
        self._hold_logged = False
    
    @property
    def name(self) -> str:
        return "motion-manager"
    
    def start(self) -> None:
        """Start background GPS and motion monitoring threads."""
        if self._running:
            return
        
        self._running = True
        
        self._gps_thread = threading.Thread(target=self._gps_worker, daemon=True)
        self._gps_thread.start()
        
        self._motion_thread = threading.Thread(target=self._motion_worker, daemon=True)
        self._motion_thread.start()
        
        self._log("Motion manager started")
    
    def stop(self) -> None:
        """Stop background monitoring threads."""
        self._running = False
    
    def get_state(self) -> MotionState:
        """Get current motion state snapshot."""
        with self._lock:
            return MotionState(
                latitude=self._state.latitude,
                longitude=self._state.longitude,
                speed_ms=self._state.speed_ms,
                speed_mph=self._state.speed_mph,
                gps_updated=self._state.gps_updated,
                gps_source=self._state.gps_source,
                gps_accuracy=self._state.gps_accuracy,
                is_moving=self._state.is_moving,
                motion_updated=self._state.motion_updated,
                last_stopped=self._state.last_stopped,
                last_started_moving=self._state.last_started_moving,
                anchor_lat=self._state.anchor_lat,
                anchor_lon=self._state.anchor_lon,
                anchor_updated=self._state.anchor_updated,
                distance_from_anchor=self._state.distance_from_anchor,
                anchor_accuracy=self._state.anchor_accuracy
            )
    
    def get_gps_dict(self) -> Dict[str, Any]:
        """Get GPS state as dict (for API response)."""
        with self._lock:
            return {
                "latitude": self._state.latitude,
                "longitude": self._state.longitude,
                "speed": self._state.speed_ms,
                "speed_mph": round(self._state.speed_mph, 1),
                "updated": self._state.gps_updated,
                "source": self._state.gps_source,
                "accuracy": self._state.gps_accuracy
            }
    
    def get_motion_dict(self) -> Dict[str, Any]:
        """Get motion state as dict (for API response)."""
        with self._lock:
            return {
                "is_moving": self._state.is_moving,
                "speed_mph": round(self._state.speed_mph, 1),
                "last_stopped": self._state.last_stopped,
                "last_started_moving": self._state.last_started_moving,
                "updated": self._state.motion_updated
            }
    
    def get_anchor_dict(self) -> Dict[str, Any]:
        """Get anchor position as dict (for API response)."""
        with self._lock:
            return {
                "latitude": self._state.anchor_lat,
                "longitude": self._state.anchor_lon,
                "updated": self._state.anchor_updated,
                "distance_from_anchor": round(self._state.distance_from_anchor, 2)
            }
    
    def set_anchor(self, lat: float, lon: float) -> None:
        """Manually set the anchor position (treated as a precise fix)."""
        with self._lock:
            self._state.anchor_lat = lat
            self._state.anchor_lon = lon
            self._state.anchor_updated = datetime.now().isoformat()
            self._state.distance_from_anchor = 0.0
            self._state.anchor_accuracy = 0.0
            self._move_streak = 0
        self._log(f"Anchor manually set: {lat}, {lon}")

    def clear_anchor(self) -> None:
        """Clear the anchor position (will be reset on next GPS fix)."""
        with self._lock:
            self._state.anchor_lat = None
            self._state.anchor_lon = None
            self._state.anchor_updated = None
            self._state.distance_from_anchor = 0.0
            self._state.anchor_accuracy = None
            self._move_streak = 0
        self._log("Anchor cleared")
    
    def force_refresh(self) -> None:
        """Force a data refresh as if we just stopped moving."""
        if self._on_motion_stopped:
            threading.Thread(target=self._on_motion_stopped, daemon=True).start()
    
    def poll_location(self) -> Optional[Dict[str, Any]]:
        """Ask the location provider once and take in its fix. Returns the fix."""
        loc = self._location_provider.get_location() if self._location_provider else None
        if not loc or loc.get("lat") is None or loc.get("lon") is None:
            return None
        self._update_gps(
            lat=loc["lat"],
            lon=loc["lon"],
            speed_ms=loc.get("speed"),
            source=loc.get("source", "unknown"),
            accuracy=loc.get("accuracy")
        )
        return loc

    def _gps_worker(self) -> None:
        """Background thread to poll GPS."""
        while self._running:
            try:
                self.poll_location()
            except Exception as e:
                self._log(f"GPS worker error: {e}")
            
            time.sleep(self._gps_poll_interval)
    
    def _motion_worker(self) -> None:
        """Background thread to monitor motion state."""
        while self._running:
            try:
                self._update_motion_state()
            except Exception as e:
                self._log(f"Motion worker error: {e}")
            
            time.sleep(self._motion_check_interval)
    
    def _holds_last_fix(self, source: str) -> bool:
        """Whether a fix without a speed is to change nothing yet
        (gps_hold_seconds). Must be called with lock held."""
        if self._speed_read_at is None:
            return False
        if time.time() - self._speed_read_at < self._gps_hold_s:
            if not self._hold_logged:
                self._hold_logged = True
                self._log(f"No GPS fix ({source} answers instead): the last one "
                          f"stands for up to {self._gps_hold_s:.0f}s")
            return True
        self._speed_read_at = None
        self._log(f"No GPS fix for {self._gps_hold_s:.0f}s: position now from {source}")
        return False

    def _update_gps(self, lat: float, lon: float, speed_ms: Optional[float], source: str,
                    accuracy: Optional[float] = None) -> None:
        """Update GPS state and check for significant move. `speed_ms` is None
        from a source that knows no speed."""
        now = datetime.now()

        with self._lock:
            if speed_ms is not None:
                self._speed_read_at = time.time()
                self._hold_logged = False
            elif self._holds_last_fix(source):
                return
            speed_ms = speed_ms or 0.0
            speed_mph = speed_ms * 2.23694  # m/s to mph
            self._state.latitude = lat
            self._state.longitude = lon
            self._state.speed_ms = speed_ms
            self._state.speed_mph = speed_mph
            self._state.gps_updated = now.isoformat()
            self._state.gps_source = source
            self._state.gps_accuracy = accuracy

            # Check for significant move
            self._check_significant_move(lat, lon, accuracy, source)
    
    def _update_motion_state(self) -> None:
        """Update motion detection state."""
        now = datetime.now()
        
        with self._lock:
            # No source answers at all: a speed read long ago is nobody's now
            if (self._speed_read_at is not None
                    and time.time() - self._speed_read_at > max(self._gps_hold_s, 60.0)):
                self._state.speed_ms = self._state.speed_mph = 0.0
            speed_mph = self._state.speed_mph
            was_moving = self._state.is_moving
            is_moving = speed_mph >= self._motion_threshold_mph

            self._state.is_moving = is_moving
            self._state.motion_updated = now.isoformat()
            
            # Track state transitions
            if is_moving and not was_moving:
                self._state.last_started_moving = now.isoformat()
                self._stop_pending = False  # Cancel any pending stop
                self._log(f"Motion started: {speed_mph:.1f} mph")
                
                if self._on_motion_started:
                    threading.Thread(
                        target=self._on_motion_started, daemon=True
                    ).start()
                    
            elif not is_moving and was_moving:
                self._state.last_stopped = now.isoformat()
                self._log(f"Motion stopped: {speed_mph:.1f} mph")
                
                # Trigger delayed stop callback
                self._stop_pending = True
                threading.Thread(
                    target=self._handle_motion_stopped, daemon=True
                ).start()
    
    def _handle_motion_stopped(self) -> None:
        """Handle motion stopped with delay."""
        self._log(f"Waiting {self._stopped_delay_seconds}s before triggering refresh...")
        time.sleep(self._stopped_delay_seconds)
        
        # Check if still stopped
        with self._lock:
            if self._state.is_moving:
                self._log("Started moving again, canceling data refresh")
                return
            self._stop_pending = False
        
        self._log("Still stopped, triggering data refresh")
        if self._on_motion_stopped:
            self._on_motion_stopped()
    
    def _is_precise(self, accuracy: Optional[float]) -> bool:
        """A fix precise enough to be trusted for anchor moves (real GPS,
        not a cell-tower/IP-geolocation fallback)."""
        return accuracy is not None and accuracy <= self._precise_accuracy_m

    def _check_significant_move(self, lat: float, lon: float,
                                accuracy: Optional[float] = None,
                                source: str = "unknown") -> None:
        """Check if we've moved significantly from anchor.

        Must be called with lock held.
        """
        anchor_lat = self._state.anchor_lat
        anchor_lon = self._state.anchor_lon

        # First position - set anchor
        if anchor_lat is None or anchor_lon is None:
            if not self._is_precise(accuracy) and self._initial_precise_wait_s > 0:
                now = time.time()
                if self._first_coarse_fix_at is None:
                    self._first_coarse_fix_at = now
                    self._log(f"Deferring initial anchor: coarse fix ({source}, "
                              f"accuracy={accuracy}m); waiting up to "
                              f"{self._initial_precise_wait_s:.0f}s for GPS")
                if now - self._first_coarse_fix_at < self._initial_precise_wait_s:
                    return
                self._log(f"No precise fix within "
                          f"{self._initial_precise_wait_s:.0f}s; anchoring on "
                          f"coarse fix ({source})")
            self._state.anchor_lat = lat
            self._state.anchor_lon = lon
            self._state.anchor_updated = datetime.now().isoformat()
            self._state.distance_from_anchor = 0.0
            self._state.anchor_accuracy = accuracy
            self._log(f"Initial anchor set: {lat}, {lon}")

            # Trigger initial position callback
            if self._on_initial_position:
                threading.Thread(
                    target=lambda: self._on_initial_position(lat, lon),
                    daemon=True
                ).start()
            return

        # Calculate distance from anchor
        distance = self._haversine_miles(lat, lon, anchor_lat, anchor_lon)
        self._state.distance_from_anchor = distance

        if distance < self._significant_move_miles:
            self._move_streak = 0
            self._coarse_move_logged = False
            return

        # A coarse fallback fix (cell tower, IP geolocation) may never move
        # an anchor set by real GPS: parked in a canyon with the router API
        # flapping, the fallback reports the metro area 20 miles away and a
        # sweep there poisons every drive time on screen.
        if (not self._is_precise(accuracy)
                and self._is_precise(self._state.anchor_accuracy)):
            if not self._coarse_move_logged:
                self._log(f"Ignoring {distance:.2f} mile move from coarse fix "
                          f"({source}, accuracy={accuracy}m) — anchor keeps "
                          f"its GPS position")
                self._coarse_move_logged = True
            self._move_streak = 0
            return

        # Debounce: one far fix is a blip, not a move. Require the position
        # to hold for consecutive polls before re-anchoring.
        self._move_streak += 1
        if self._move_streak < self._move_confirm_fixes:
            self._log(f"Possible significant move: {distance:.2f} miles from "
                      f"anchor (confirming {self._move_streak}/"
                      f"{self._move_confirm_fixes})")
            return

        self._move_streak = 0
        self._coarse_move_logged = False
        self._log(f"Significant move: {distance:.2f} miles from anchor")

        # Update anchor
        self._state.anchor_lat = lat
        self._state.anchor_lon = lon
        self._state.anchor_updated = datetime.now().isoformat()
        self._state.distance_from_anchor = 0.0
        self._state.anchor_accuracy = accuracy

        # Trigger callback
        if self._on_significant_move:
            threading.Thread(
                target=lambda: self._on_significant_move(lat, lon),
                daemon=True
            ).start()
    
    @staticmethod
    def _haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        """Calculate distance between two points in miles."""
        R = 3959  # Earth radius in miles
        lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = math.sin(dlat/2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon/2)**2
        return 2 * R * math.asin(math.sqrt(a))
