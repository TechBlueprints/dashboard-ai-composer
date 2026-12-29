"""
Motion Provider.

Manages GPS polling, motion detection, anchor tracking, and significant move detection.
Provides a unified interface for location and motion state management.
"""

from .motion_manager import MotionManager, MotionState

__all__ = [
    "MotionManager",
    "MotionState",
]
