# Provider Unit Test Plan

*An early plan, kept as it was. The tests as they are: [docs/TESTING.md](../../docs/TESTING.md).*

This document outlines the comprehensive testing strategy for all dashboard providers.

## Testing Philosophy

1. **Unit Tests** - Mock all external API calls using `unittest.mock.patch`
2. **Integration Tests** - Optional tests with real APIs, marked with `@pytest.mark.integration`
3. **System Tests** - Full API tests that record responses for fixtures, marked with `@pytest.mark.system`
4. **Recorded Fixtures** - Real API responses saved for use as mocks

## Test Organization

```
tests/
├── conftest.py                  # Shared fixtures and mock helpers
├── pytest.ini                   # Test configuration
├── TEST_PLAN.md                 # This document
│
├── fixtures/
│   ├── __init__.py
│   ├── api_recorder.py          # API response recording utility
│   └── recorded/                # Saved API responses as JSON fixtures
│       ├── yelp_restaurant_search.json
│       ├── openmeteo_current.json
│       └── ...
│
├── test_cache_predicates.py     # ✅ Cache expiration logic (29 tests)
├── test_cache_proxy.py          # ✅ Caching proxy wrapper
│
├── test_education_providers.py  # ✅ Canvas, School Calendar
├── test_factory.py              # ✅ Provider factory & registry
├── test_geocoding_providers.py  # ✅ Nominatim, Google Places
├── test_hardware_providers.py   # ✅ Peplink, Victron
├── test_llm_providers.py        # ✅ Gemini, OpenAI, OpenWebUI
├── test_location_providers.py   # ✅ GPS, Manual, IP Geolocation
├── test_motion_manager.py       # ✅ Motion detection, anchor tracking
├── test_photo_providers.py      # ✅ Flickr, Wikimedia, Google, Yelp
├── test_poi_providers.py        # ✅ OSM, Yelp, Foursquare, Wikipedia
├── test_routing_providers.py    # ✅ OSRM drive time calculation
├── test_smarthome_providers.py  # ✅ Circle parental controls
├── test_weather_providers.py    # ✅ Open-Meteo, Tempest
├── test_yelp_provider.py        # ✅ Yelp enrichment & validation
│
└── test_system_providers.py     # 🔄 System tests with real APIs
```

## Running Tests

### Unit Tests (No API Calls)
```bash
cd server
source .venv/bin/activate

# Run all unit tests
pytest -v -k "not integration and not system"

# Run specific provider
pytest -v tests/test_weather_providers.py

# With coverage report
pytest --cov=providers --cov-report=html -k "not integration and not system"
```

### Integration Tests (Real APIs, Individual Calls)
```bash
# Requires secrets file
DASHBOARD_SECRETS_FILE=/path/to/secrets.conf pytest -v -k integration
```

### System Tests (Full API Recording)
```bash
# Run system tests
DASHBOARD_SECRETS_FILE=/path/to/secrets.conf pytest -v -k system

# Record API responses as fixtures
RECORD_FIXTURES=1 DASHBOARD_SECRETS_FILE=/path/to/secrets.conf pytest -v -k system
```

## Provider Test Matrix

| Provider | Type | Unit Tests | Integration | System | Fixture |
|----------|------|------------|-------------|--------|---------|
| **LLM** |
| Gemini | LLMProvider | ✅ | ✅ | ✅ | `gemini_*.json` |
| OpenAI | LLMProvider | ✅ | ✅ | - | - |
| OpenWebUI | LLMProvider | ✅ | - | - | - |
| **Location** |
| PeplinkGPS | LocationProvider | ✅ | ✅ | ✅ | `peplink_gps.json` |
| Manual | LocationProvider | ✅ | - | - | - |
| IPGeolocation | LocationProvider | ✅ | ✅ | - | - |
| **POI** |
| OSM | POIProvider | ✅ | ✅ | ✅ | `osm_*.json` |
| Yelp | POIProvider | ✅ | ✅ | ✅ | `yelp_*.json` |
| Foursquare | POIProvider | ✅ | - | - | - |
| Wikipedia | POIProvider | ✅ | ✅ | ✅ | `wikipedia_*.json` |
| GooglePlaces | POIProvider | ✅ | ✅ | - | - |
| **Photo** |
| Flickr | PhotoProvider | ✅ | ✅ | ✅ | `flickr_*.json` |
| Wikimedia | PhotoProvider | ✅ | ✅ | ✅ | `wikimedia_*.json` |
| GooglePlaces | PhotoProvider | ✅ | ✅ | - | - |
| **Hardware** |
| Peplink | HardwareProvider | ✅ | ✅ | ✅ | `peplink_status.json` |
| Victron | HardwareProvider | ✅ | ✅ | ✅ | `victron_status.json` |
| **Education** |
| Canvas | EducationProvider | ✅ | ✅ | ✅ | `canvas_*.json` |
| SchoolCalendar | EducationProvider | ✅ | - | - | - |
| **Weather** |
| OpenMeteo | WeatherProvider | ✅ | ✅ | ✅ | `openmeteo_*.json` |
| Tempest | WeatherProvider | ✅ | ✅ | ✅ | `tempest_*.json` |
| **Routing** |
| OSRM | RoutingProvider | ✅ | ✅ | ✅ | `osrm_*.json` |
| **Geocoding** |
| Nominatim | GeocodingProvider | ✅ | ✅ | ✅ | `nominatim_*.json` |
| GooglePlaces | GeocodingProvider | ✅ | ✅ | ✅ | `google_geocode_*.json` |
| **SmartHome** |
| Circle | SmartHomeProvider | ✅ | ✅ | - | - |
| **Cache** |
| TimePredicate | CachePredicate | ✅ | - | - | - |
| DistancePredicate | CachePredicate | ✅ | - | - | - |
| MotionPredicate | CachePredicate | ✅ | - | - | - |
| AnyPredicate | CachePredicate | ✅ | - | - | - |
| AllPredicate | CachePredicate | ✅ | - | - | - |
| CachingProxy | Proxy | ✅ | - | - | - |
| StaticProxy | Proxy | ✅ | - | - | - |
| **Motion** |
| MotionManager | Motion | ✅ | - | - | - |

## Using Recorded Fixtures

### Recording New Fixtures

```python
# In test_system_providers.py
@pytest.mark.system
def test_yelp_search(self, real_secrets, sample_location, recorder):
    provider = YelpProvider(api_key=real_secrets.get("yelp.key"))
    result = provider.search(lat=sample_location["lat"], ...)
    
    if RECORD_FIXTURES:
        recorder.save("yelp_restaurant_search", result)
```

### Using Fixtures in Unit Tests

```python
# In test_yelp_provider.py
from tests.fixtures.api_recorder import load_fixture

def test_with_recorded_fixture(self, mock_urlopen, mock_response):
    # Load recorded fixture instead of hardcoding response
    fixture = load_fixture("yelp_restaurant_search")
    if fixture:
        mock_urlopen.return_value = mock_response({"businesses": fixture})
```

## Mock Patterns

### Basic HTTP Mock
```python
@patch('urllib.request.urlopen')
def test_api_call(self, mock_urlopen, mock_response):
    mock_urlopen.return_value = mock_response({"result": "ok"})
    
    provider = SomeProvider(api_key="test")
    result = provider.some_method()
    
    assert result == expected
```

### Error Handling Mock
```python
@patch('urllib.request.urlopen')
def test_api_error(self, mock_urlopen):
    mock_urlopen.side_effect = Exception("Server Error")
    
    provider = SomeProvider(api_key="test")
    result = provider.some_method()
    
    assert result is None  # Graceful degradation
```

### Sequential Response Mock
```python
@patch('urllib.request.urlopen')
def test_multi_step(self, mock_urlopen, mock_response):
    mock_urlopen.side_effect = [
        mock_response({"token": "abc123"}),  # First call: auth
        mock_response({"data": "result"}),   # Second call: data
    ]
```

## Adding Tests for New Providers

1. Create `test_{provider_type}_{name}.py` or add to existing file
2. Implement unit tests with mocked API calls
3. Add `@pytest.mark.integration` tests for real API validation
4. Add system test in `test_system_providers.py` for fixture recording
5. Update this TEST_PLAN.md with the new provider

## Test Coverage Goals

- **Unit Tests**: 100% of public methods covered
- **Error Paths**: All exception handling tested
- **Edge Cases**: Empty responses, missing data, invalid credentials
- **Integration**: Verify real API compatibility periodically
- **System**: Record fixtures quarterly for regression testing
