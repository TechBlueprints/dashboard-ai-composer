"""
API Response Recorder.

Records real API responses for use as mocks in unit/integration tests.
This allows capturing production-like responses without hitting real APIs during testing.

What is recorded is real: a position, a child's courses, a router's address. git
ignores the folder. Take the person out before a recording goes anywhere else.

Usage:
    # In a system test:
    from tests.fixtures.api_recorder import APIRecorder
    
    recorder = APIRecorder("fixtures/recorded")
    
    # Record a response
    with recorder.record("yelp_search_restaurant"):
        result = yelp_provider.search(lat=43.9, lon=-72.5, category="restaurant")
    
    # Later, in a unit test, load the fixture:
    from tests.fixtures.api_recorder import load_fixture
    mock_response = load_fixture("yelp_search_restaurant")
"""

import json
import os
import hashlib
from datetime import datetime
from typing import Any, Dict, Optional
from functools import wraps


class APIRecorder:
    """Records API responses to files for use as test fixtures."""
    
    def __init__(self, fixture_dir: str = None):
        """Initialize recorder.
        
        Args:
            fixture_dir: Directory to store recorded fixtures.
                        Defaults to tests/fixtures/recorded/
        """
        if fixture_dir is None:
            fixture_dir = os.path.join(
                os.path.dirname(__file__),
                "recorded"
            )
        self.fixture_dir = fixture_dir
        os.makedirs(self.fixture_dir, exist_ok=True)
    
    def save(self, name: str, response: Any, metadata: Dict = None) -> str:
        """Save an API response as a fixture.
        
        Args:
            name: Fixture name (used as filename base)
            response: The API response data to save
            metadata: Optional metadata (timestamps, request info, etc.)
            
        Returns:
            Path to saved fixture file
        """
        fixture = {
            "name": name,
            "recorded_at": datetime.now().isoformat(),
            "data": response,
            "metadata": metadata or {}
        }
        
        filepath = os.path.join(self.fixture_dir, f"{name}.json")
        
        with open(filepath, "w") as f:
            json.dump(fixture, f, indent=2, default=str)
        
        return filepath
    
    def load(self, name: str) -> Optional[Any]:
        """Load a recorded fixture.
        
        Args:
            name: Fixture name
            
        Returns:
            The recorded response data, or None if not found
        """
        filepath = os.path.join(self.fixture_dir, f"{name}.json")
        
        if not os.path.exists(filepath):
            return None
        
        with open(filepath, "r") as f:
            fixture = json.load(f)
        
        return fixture.get("data")
    
    def record_call(self, name: str, func, *args, **kwargs) -> Any:
        """Call a function and record its result.
        
        Args:
            name: Fixture name for the recording
            func: Function to call
            *args, **kwargs: Arguments to pass to function
            
        Returns:
            The function's return value
        """
        result = func(*args, **kwargs)
        
        self.save(name, result, metadata={
            "function": func.__name__ if hasattr(func, '__name__') else str(func),
            "args": str(args)[:200],
            "kwargs": {k: str(v)[:100] for k, v in kwargs.items()}
        })
        
        return result


def load_fixture(name: str, fixture_dir: str = None) -> Optional[Any]:
    """Convenience function to load a fixture.
    
    Args:
        name: Fixture name
        fixture_dir: Optional custom fixture directory
        
    Returns:
        The recorded response data, or None if not found
    """
    recorder = APIRecorder(fixture_dir)
    return recorder.load(name)


def fixture_path(name: str) -> str:
    """Get the path to a fixture file.
    
    Args:
        name: Fixture name
        
    Returns:
        Full path to fixture file
    """
    base_dir = os.path.join(os.path.dirname(__file__), "recorded")
    return os.path.join(base_dir, f"{name}.json")


def make_fixture_key(*args, **kwargs) -> str:
    """Generate a unique key from arguments for caching fixtures.
    
    Args:
        *args, **kwargs: The function arguments
        
    Returns:
        A short hash string
    """
    key_str = json.dumps({"args": args, "kwargs": kwargs}, sort_keys=True, default=str)
    return hashlib.md5(key_str.encode()).hexdigest()[:8]
