"""
Provider Factory

Creates provider instances from configuration.
The factory doesn't know about chains vs single providers - 
everything is just a provider name in the registry.

Config specifies which provider to use:
    [weather]
    provider = weather-chain    # Use the chain
    
    [weather]
    provider = open-meteo       # Use a single provider

Caching can be configured:
    [weather]
    provider = memoryCache(weather-chain, time=15m)
    
    [poi]
    provider = diskCache(configurable, time=1h, distance=5mi)

The registry can be extended via config:
    [registry.weather]
    my-custom-weather = mymodule.weather.MyCustomProvider

Usage:
    from providers import create_factory
    from providers.interfaces import WeatherProvider  # For type hints only
    
    factory = create_factory("/path/to/dashboard.conf", "/path/to/secrets.conf")
    weather: WeatherProvider = factory.get("weather")
"""

from typing import Optional, Any, List, Callable

from .config import ConfigProvider
from .secrets import SecretsProvider
from .registry import instantiate_provider, init_registry
from .cache import parse_cache_spec, create_cached_provider


# Default provider for each type (used if config doesn't specify)
DEFAULT_PROVIDERS = {
    "weather": "weather-chain",
    "poi": "configurable",  # Full pipeline with discovery, ranking, enrichment
    "photo": "photo-chain",
    "geocoding": "geocoding-chain",
    "routing": "routing-chain",
    "llm": "llm-chain",
    "location": "location-chain",
    "hardware": None,  # No default - must specify device
    "education": None,  # No default - must specify platform
    "layout": "layout-chain",
}

# Config keys for each provider type
CONFIG_KEYS = {
    "weather": "weather.provider",
    "poi": "poi.provider",
    "photo": "photo.provider",
    "geocoding": "geocoding.provider",
    "routing": "routing.provider",
    "llm": "llm.provider",
    "location": "location.provider",
    "hardware": "hardware.provider",
    "education": "education.provider",
    "layout": "layout.provider",
}


class ProviderFactory:
    """Factory for creating provider instances from configuration.
    
    The factory is completely generic - it reads the provider name
    from config and uses the registry to instantiate it.
    
    Providers are lazily created and cached on first access.
    
    Supports caching configuration:
        [weather]
        provider = memoryCache(weather-chain, time=15m)
        
        [poi]
        provider = diskCache(configurable, time=1h, distance=5mi)
    
    Example:
        factory = ProviderFactory(config, secrets)
        
        # Get providers by type
        weather = factory.get("weather")      # Reads [weather].provider
        poi = factory.get("poi")              # Reads [poi].provider
        
        # Get specific named provider
        victron = factory.get("hardware", name="victron")
        
        # Get with extra kwargs
        llm = factory.get("llm", purpose="poi-ai")
    """
    
    def __init__(self, config: ConfigProvider, secrets: SecretsProvider,
                 get_location: Optional[Callable[[], tuple]] = None,
                 get_motion_state: Optional[Callable[[], dict]] = None,
                 log_func: Optional[Callable[[str], None]] = None):
        """Initialize the factory with config and secrets.
        
        Args:
            config: Configuration provider (dashboard.conf)
            secrets: Secrets provider (secrets.conf + env vars)
            get_location: Optional callback returning (lat, lon) for distance-based cache expiry
            get_motion_state: Optional callback returning motion state dict for motion predicates
            log_func: Optional logging function for cache hits/misses
        """
        self.config = config
        self.secrets = secrets
        self._cache = {}
        self._get_location = get_location
        self._get_motion_state = get_motion_state
        self._log = log_func or (lambda x: None)
    
    def get(self, provider_type: str, name: Optional[str] = None, 
            cache_key: Optional[str] = None, **kwargs) -> Optional[Any]:
        """Get a provider instance.
        
        Supports cache wrapper syntax in config:
            memoryCache(provider-name, time=15m)
            diskCache(provider-name, time=1h, distance=5mi)
        
        Args:
            provider_type: Type of provider (weather, poi, photo, etc.)
            name: Specific provider name. If None, reads from config.
            cache_key: Custom cache key. If None, uses provider_type or name.
            **kwargs: Extra arguments to pass to provider constructor.
            
        Returns:
            Provider instance (possibly wrapped with caching proxy), 
            or None if not configured/available.
        """
        # Determine provider spec (may include cache wrapper)
        provider_spec = name
        if provider_spec is None:
            config_key = CONFIG_KEYS.get(provider_type)
            if config_key:
                provider_spec = self.config.get(config_key)
            if not provider_spec:
                provider_spec = DEFAULT_PROVIDERS.get(provider_type)
        
        if not provider_spec:
            return None
        
        # Parse cache specification
        cache_type, provider_name, policy_spec, cache_options = parse_cache_spec(provider_spec)
        
        # Build cache key
        if cache_key is None:
            cache_key = f"{provider_type}_{provider_spec}"
            if kwargs:
                # Include significant kwargs in cache key
                for k, v in sorted(kwargs.items()):
                    cache_key += f"_{k}={v}"
        
        # Return cached instance if available
        if cache_key in self._cache:
            return self._cache[cache_key]
        
        # Instantiate base provider
        provider = instantiate_provider(
            provider_type, provider_name, 
            self.secrets, self.config, 
            **kwargs
        )
        
        if not provider:
            return None
        
        # Wrap with caching proxy if specified
        if cache_type != "none":
            provider = create_cached_provider(
                provider=provider,
                cache_type=cache_type,
                predicate_spec=policy_spec,
                options=cache_options,
                get_location=self._get_location,
                get_motion_state=self._get_motion_state,
                log_func=self._log,
            )
            self._log(f"Created cached provider: {provider.name}")
        
        self._cache[cache_key] = provider
        return provider
    
    def set_location_callback(self, callback: Callable[[], tuple]) -> None:
        """Set the location callback for distance-based cache expiry.
        
        Args:
            callback: Function returning (lat, lon) tuple
        """
        self._get_location = callback
    
    def set_motion_callback(self, callback: Callable[[], dict]) -> None:
        """Set the motion state callback for motion-based cache policies.
        
        Args:
            callback: Function returning motion state dict with keys:
                - 'is_moving': bool
                - 'speed_mps': float (optional)
        """
        self._get_motion_state = callback
    
    def set_log_func(self, log_func: Callable[[str], None]) -> None:
        """Set the logging function for cache operations."""
        self._log = log_func
    
    # Convenience methods for common provider types
    
    def weather(self) -> Any:
        """Get the weather provider."""
        return self.get("weather")
    
    def poi(self) -> Any:
        """Get the POI provider."""
        return self.get("poi")
    
    def photo(self, config_key: str = None) -> Any:
        """Get a photo provider.
        
        Args:
            config_key: The [photo] setting that lists the sources, where it
                       is not "sources": "poi_sources", "airstream_sources"
        """
        if config_key:
            return self.get("photo", cache_key=f"photo_{config_key}", config_key=config_key)
        return self.get("photo")
    
    def geocoding(self) -> Any:
        """Get the geocoding provider."""
        return self.get("geocoding")
    
    def routing(self) -> Any:
        """Get the routing provider."""
        return self.get("routing")
    
    def llm(self, purpose: str = "default") -> Any:
        """Get an LLM provider for a specific purpose."""
        return self.get("llm", cache_key=f"llm_{purpose}", purpose=purpose)

    def layout(self) -> Any:
        """Get the layout provider (UI pane arrangement)."""
        return self.get("layout")
    
    def location(self) -> Any:
        """Get the location provider."""
        return self.get("location")
    
    def hardware(self, device: str) -> Any:
        """Get a hardware provider by device name.
        
        Looks up config key: hardware.{device}_provider
        Falls back to {device} as a direct provider name.
        """
        # Look for device-specific config: hardware.victron_provider
        config_key = f"hardware.{device}_provider"
        provider_spec = self.config.get(config_key)
        if provider_spec:
            # Use the config spec (may include cache wrapper)
            return self.get("hardware", name=provider_spec, cache_key=f"hardware_{device}")
        
        # No config - use device name directly
        return self.get("hardware", name=device)
    
    def education(self, platform: str = "canvas") -> Any:
        """Get an education provider by platform."""
        return self.get("education", name=platform)
    
    def smarthome(self, device: str = "circle") -> Any:
        """Get a smart home provider by device."""
        return self.get("smarthome", name=device)
    
    def clear_cache(self, provider_type: Optional[str] = None) -> dict:
        """Clear cached provider data.
        
        Args:
            provider_type: Optional type to clear (e.g., "education", "weather").
                          If None, clears all caches.
        
        Returns:
            Dict with cleared cache info
        """
        cleared = []
        
        for key, provider in list(self._cache.items()):
            # Filter by provider type if specified
            if provider_type and not key.startswith(f"{provider_type}_"):
                continue
            
            # Clear data cache if provider has one (CachingProxy)
            if hasattr(provider, 'clear_cache') and callable(provider.clear_cache):
                try:
                    provider.clear_cache()
                    cleared.append(key)
                    self._log(f"Cleared cache for: {key}")
                except Exception as e:
                    self._log(f"Error clearing cache for {key}: {e}")
        
        # If clearing all, also reset the instance cache
        if provider_type is None:
            self._cache = {}
            return {"cleared": "all", "count": len(cleared)}
        
        return {"cleared": cleared, "count": len(cleared)}


def create_factory(config_path: str, secrets_path: str,
                   registry_paths: List[str] = None) -> ProviderFactory:
    """Create a ProviderFactory with initialized registry.
    
    This is the recommended way to create a factory. It:
    1. Initializes the registry with defaults + custom config
    2. Loads config and secrets
    3. Returns a ready-to-use factory
    
    Args:
        config_path: Path to dashboard.conf
        secrets_path: Path to secrets.conf
        registry_paths: Optional additional paths to load registry entries from
        
    Returns:
        Configured ProviderFactory
        
    Example:
        factory = create_factory(
            "/etc/dashboard/dashboard.conf",
            "/etc/dashboard/secrets.conf"
        )
        weather = factory.weather()
    """
    from .config import load_config
    from .secrets import ChainedSecretsProvider, ConfFileSecretsProvider, EnvSecretsProvider
    
    # Initialize registry with config files
    all_registry_paths = [config_path]  # dashboard.conf can have [registry.*] sections
    if registry_paths:
        all_registry_paths.extend(registry_paths)
    init_registry(all_registry_paths)
    
    # Load config and secrets
    config = load_config(config_path)
    secrets = ChainedSecretsProvider([
        EnvSecretsProvider(),
        ConfFileSecretsProvider(secrets_path)
    ])
    
    return ProviderFactory(config, secrets)
