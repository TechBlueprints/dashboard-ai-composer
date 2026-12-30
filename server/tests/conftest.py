"""
Pytest configuration and shared fixtures.

Fixtures are reusable test setup/teardown components.
"""

import functools
import os
import json
import pytest
from unittest.mock import MagicMock

# Add the server directory to the path
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# =============================================================================
# Every feed a test makes is held to its card (docs/FEED_CARDS.md)
# =============================================================================

def _hold_feeds_to_their_cards():
    """Whatever test makes a feed by its own code, a field the feed's card does
    not name fails it."""
    from providers.cards import Cards
    from spool import feeds
    cards = Cards()

    def held(feed, make):
        @functools.wraps(make)
        def made(*args, **kwargs):
            fetch = make(*args, **kwargs)

            @functools.wraps(fetch)
            def fetched():
                answer = fetch()
                data = answer[0] if isinstance(answer, tuple) else answer
                unnamed = cards.of(feed).unnamed(data) if data else []
                assert unnamed == [], f"{feed}: its card does not name these"
                return answer
            return fetched
        return made

    for name in ("activities", "photos", "nearby_place", "gps", "itinerary", "motion", "peplink", "weather",
                 "victron", "airstream_photos", "canvas", "school_calendar"):
        setattr(feeds, f"_make_{name}_fetch", held(name.replace("_", "-"), getattr(feeds, f"_make_{name}_fetch")))


_hold_feeds_to_their_cards()


# =============================================================================
# HTTP Mock Helpers
# =============================================================================

def create_mock_response(data, status_code=200, headers=None):
    """Create a mock HTTP response object.
    
    Args:
        data: Dict or list to return as JSON, or string/bytes for raw response
        status_code: HTTP status code
        headers: Optional dict of headers
        
    Returns:
        MagicMock configured as urllib response
    """
    mock_response = MagicMock()
    
    if isinstance(data, (dict, list)):
        mock_response.read.return_value = json.dumps(data).encode()
    elif isinstance(data, str):
        mock_response.read.return_value = data.encode()
    elif isinstance(data, bytes):
        mock_response.read.return_value = data
    else:
        mock_response.read.return_value = b""
    
    mock_response.status = status_code
    mock_response.getcode.return_value = status_code
    mock_response.headers = headers or {}
    mock_response.getheader = lambda name, default=None: (headers or {}).get(name, default)
    
    # Context manager support
    mock_response.__enter__ = lambda s: s
    mock_response.__exit__ = MagicMock()
    
    return mock_response


@pytest.fixture
def mock_response():
    """Fixture that returns the create_mock_response helper."""
    return create_mock_response


# =============================================================================
# Mock Provider Fixtures
# =============================================================================

@pytest.fixture
def mock_secrets():
    """Mock secrets provider with test API keys."""
    secrets = MagicMock()
    secrets.get.side_effect = lambda key, default=None: {
        "google.search_key": "test-google-key",
        "flickr.key": "test-flickr-key",
        "openai.key": "test-openai-key",
        "gemini.key": "test-gemini-key",
        "foursquare.key": "test-foursquare-key",
        "canvas.url": "https://test.instructure.com",
        "canvas.token": "test-canvas-token",
        "peplink.host": "192.0.2.1",
        "peplink.username": "admin",
        "peplink.password": "password",
        "victron.email": "test@example.com",
        "victron.password": "secret",
        "victron.installation_id": "12345",
        "circle.email": "parent@example.com",
        "circle.password": "circlepass",
        "tempest.token": "test-tempest-token",
        "tempest.station_id": "12345",
        "unsplash.key": "test-unsplash-key",
        "location.latitude": "44.20",
        "location.longitude": "-72.70",
    }.get(key, default)
    return secrets


@pytest.fixture
def mock_config():
    """Mock config provider with test settings."""
    config = MagicMock()
    config.get.side_effect = lambda key, default=None: {
        "poi.sources": "osm,foursquare",
        "photo.sources": "flickr,google-places,wikimedia",
        "weather.provider": "open-meteo",
        "llm.providers": "gemini,openai",
        "osrm.url": "https://router.project-osrm.org",
        "canvas.hidden_courses": "",
    }.get(key, default)
    return config


# =============================================================================
# Real Credentials Fixtures - For integration tests
# =============================================================================

@pytest.fixture
def real_secrets():
    """Load real secrets from config file for integration tests.
    
    These tests are skipped unless DASHBOARD_SECRETS_FILE names a file.
    """
    secrets_path = os.environ.get("DASHBOARD_SECRETS_FILE", "")
    if not os.path.exists(secrets_path):
        pytest.skip("DASHBOARD_SECRETS_FILE names no file")
    
    from providers.secrets import ConfFileSecretsProvider
    return ConfFileSecretsProvider(secrets_path)


@pytest.fixture
def google_api_key(real_secrets):
    """Get real Google API key, skip if not configured."""
    key = real_secrets.get("google.search_key")
    if not key:
        pytest.skip("Google API key not configured")
    return key


@pytest.fixture
def flickr_api_key(real_secrets):
    """Get real Flickr API key, skip if not configured."""
    key = real_secrets.get("flickr.key")
    if not key:
        pytest.skip("Flickr API key not configured")
    return key


@pytest.fixture
def openai_api_key(real_secrets):
    """Get real OpenAI API key, skip if not configured."""
    key = real_secrets.get("openai.key")
    if not key:
        pytest.skip("OpenAI API key not configured")
    return key


# =============================================================================
# Sample Data Fixtures
# =============================================================================

@pytest.fixture
def sample_poi():
    """Sample POI for testing enrichment."""
    return {
        "name": "Chipotle",
        "category": "restaurant",
        "lat": 44.26,
        "lon": -72.75,
    }


@pytest.fixture
def sample_location():
    """The Lincoln Memorial, Washington, DC: a real place, for the tests that ask real services.
    The made-up towns of the other tests are on no map."""
    return {
        "lat": 38.8893,
        "lon": -77.0502,
    }


@pytest.fixture
def sample_motion_stopped():
    """Sample motion state - stopped."""
    return {
        "is_moving": False,
        "speed_mps": 0,
    }


@pytest.fixture
def sample_motion_moving():
    """Sample motion state - moving fast."""
    return {
        "is_moving": True,
        "speed_mps": 15.0,  # ~33 mph
    }


# =============================================================================
# Sample API Response Fixtures
# =============================================================================

@pytest.fixture
def sample_openmeteo_response():
    """Sample Open-Meteo weather API response."""
    return {
        "current": {
            "temperature_2m": 22.5,
            "apparent_temperature": 21.0,
            "relative_humidity_2m": 45,
            "wind_speed_10m": 12.5,
            "weather_code": 0,
            "uv_index": 5,
        },
        "daily": {
            "time": ["2026-01-21", "2026-01-22", "2026-01-23"],
            "temperature_2m_max": [25.0, 23.0, 20.0],
            "temperature_2m_min": [10.0, 8.0, 5.0],
            "weather_code": [0, 1, 3],
        },
        "hourly": {
            "time": ["2026-01-21T00:00", "2026-01-21T01:00"],
            "temperature_2m": [15.0, 14.5],
            "weather_code": [0, 0],
        }
    }


@pytest.fixture
def sample_osm_response():
    """Sample OpenStreetMap Overpass API response."""
    return {
        "elements": [
            {
                "type": "node",
                "id": 12345,
                "lat": 44.2004,
                "lon": -72.7003,
                "tags": {
                    "name": "Quarry City Coffee Roasters",
                    "amenity": "cafe",
                    "cuisine": "coffee",
                }
            },
            {
                "type": "way",
                "id": 67890,
                "center": {"lat": 44.2024, "lon": -72.7013},
                "tags": {
                    "name": "Old Mill Distillery",
                    "amenity": "restaurant",
                    "cuisine": "american",
                }
            }
        ]
    }


@pytest.fixture
def sample_nominatim_response():
    """Sample Nominatim reverse geocoding response."""
    return {
        "place_id": 12345,
        "lat": "44.20",
        "lon": "-72.70",
        "display_name": "Quarry City, Ridge County, Vermont, USA",
        "address": {
            "city": "Quarry City",
            "county": "Ridge County",
            "state": "Vermont",
            "country": "United States",
        }
    }


@pytest.fixture
def sample_osrm_table_response():
    """Sample OSRM table API response."""
    return {
        "code": "Ok",
        "durations": [
            [0, 600, 1200],    # From origin to 3 destinations
        ],
        "distances": [
            [0, 5000, 10000],  # Meters
        ],
    }


@pytest.fixture
def sample_victron_response():
    """Records of a made-up installation, as Victron's service sends them: a code
    and the number of the device it is from."""
    return [{"code": code, "instance": instance, "rawValue": value, "formattedValue": str(value)}
            for instance, readings in {
                0: {"dc": 120, "CV": 26.1},                        # the system's own sums
                4: {"SOC": 95, "Bcn": "House bank"},
                11: {"vcs": "Bulk", "s": "On", "OP1": 640, "IP1": 2100, "CV": 26, "CI": 50, "AI": 0, "AILIM": 30},
                37: {"alcn": "Van alternator", "alV": 27, "alI": 25},
            }.items() for code, value in readings.items()]


@pytest.fixture
def sample_canvas_courses_response():
    """Sample Canvas LMS courses API response."""
    return [
        {
            "id": 1001,
            "name": "Computer Science 101",
            "course_code": "CS101",
            "enrollment_state": "active",
        },
        {
            "id": 1002,
            "name": "Mathematics 201",
            "course_code": "MATH201",
            "enrollment_state": "active",
        }
    ]


@pytest.fixture
def sample_canvas_assignments_response():
    """Sample Canvas LMS assignments API response."""
    return [
        {
            "id": 5001,
            "name": "Homework 1",
            "due_at": "2026-01-25T23:59:00Z",
            "course_id": 1001,
            "points_possible": 100,
            "submission_types": ["online_upload"],
        },
        {
            "id": 5002,
            "name": "Quiz 1",
            "due_at": "2026-01-28T23:59:00Z",
            "course_id": 1001,
            "points_possible": 50,
            "submission_types": ["online_quiz"],
        }
    ]


@pytest.fixture
def sample_flickr_response():
    """Sample Flickr API photo search response."""
    return {
        "stat": "ok",
        "photos": {
            "page": 1,
            "pages": 10,
            "perpage": 5,
            "total": 50,
            "photo": [
                {
                    "id": "12345678",
                    "secret": "abcd1234",
                    "server": "1234",
                    "title": "Quarry City Mountain",
                },
                {
                    "id": "23456789",
                    "secret": "efgh5678",
                    "server": "2345",
                    "title": "Main Street",
                }
            ]
        }
    }


@pytest.fixture
def sample_peplink_gps_response():
    """Sample Peplink GPS location response."""
    return {
        "stat": "ok",
        "response": {
            "location": {
                "latitude": 44.20,
                "longitude": -72.70,
                "altitude": 210,
                "speed": 0,
                "timestamp": 1737500000,
            }
        }
    }


@pytest.fixture
def sample_gemini_response():
    """Sample Google Gemini API response."""
    return {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"text": "Here is my response to your prompt."}
                    ]
                }
            }
        ]
    }


@pytest.fixture
def sample_openai_response():
    """Sample OpenAI API response."""
    return {
        "choices": [
            {
                "message": {
                    "content": "Here is my response to your prompt."
                }
            }
        ]
    }
