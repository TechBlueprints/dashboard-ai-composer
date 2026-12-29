"""
Dashboard Providers

Provider interfaces and implementations for the dashboard system.

This package provides modular, pluggable providers for various data sources.
Dashboard code should use the ProviderFactory to create providers:

    from providers import ProviderFactory, load_config, load_secrets
    from providers.interfaces import WeatherProvider, POIProvider  # Type hints only
    
    config = load_config("/etc/dashboard/dashboard.conf")
    secrets = load_secrets("/etc/dashboard/secrets.conf")
    
    factory = ProviderFactory(config, secrets)
    
    weather: WeatherProvider = factory.weather()
    poi: POIProvider = factory.poi()
    photo: PhotoProvider = factory.photo()

Provider types:
- **weather** - Weather conditions and forecasts (Tempest, Open-Meteo)
- **poi** - Points of interest discovery and enrichment (OSM, Yelp, Foursquare, Wikipedia, Google Places)
- **photo** - Image search (Flickr, Wikimedia, Unsplash, Google Places)
- **geocoding** - Address/coordinate conversion (Nominatim, Google Places)
- **routing** - Drive time calculations (OSRM)
- **llm** - Language model completions (Gemini, OpenAI, OpenWebUI)
- **location** - GPS and geolocation (Peplink, Cell Tower, IP, Manual)
- **hardware** - Device status (Peplink, Victron)
- **education** - LMS data (Canvas, School Calendar)

Services:
- **motion** - Motion tracking, GPS polling, significant move detection (MotionManager)

Each provider type is configured via dashboard.conf and secrets.conf.
"""

# Factory - the main entry point for dashboards
from .factory import ProviderFactory, create_factory

# Core infrastructure
from .config import ConfigProvider, load_config
from .secrets import SecretsProvider, ChainedSecretsProvider, ConfFileSecretsProvider, EnvSecretsProvider

# Interface definitions (for type hints only)
from .interfaces import (
    LLMProvider,
    LocationProvider,
    POIProvider,
    PhotoProvider,
    HardwareProvider,
    EducationProvider,
    SmartHomeProvider,
    WeatherProvider,
    RoutingProvider,
    GeocodingProvider,
)


def load_secrets(path: str = "/etc/dashboard/secrets.conf") -> SecretsProvider:
    """Load secrets with environment variable fallback.
    
    Args:
        path: Path to secrets.conf file
        
    Returns:
        SecretsProvider that checks env vars first, then conf file
    """
    return ChainedSecretsProvider([
        EnvSecretsProvider(),
        ConfFileSecretsProvider(path)
    ])


__all__ = [
    # Factory (main entry point)
    "ProviderFactory",
    "create_factory",
    
    # Config & Secrets loading
    "load_config",
    "load_secrets",
    "ConfigProvider",
    "SecretsProvider",
    "ChainedSecretsProvider",
    "ConfFileSecretsProvider",
    "EnvSecretsProvider",
    
    # Interfaces (for type hints)
    "LLMProvider",
    "LocationProvider",
    "POIProvider",
    "PhotoProvider",
    "HardwareProvider",
    "EducationProvider",
    "SmartHomeProvider",
    "WeatherProvider",
    "RoutingProvider",
    "GeocodingProvider",
]
