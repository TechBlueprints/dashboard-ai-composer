"""
Base classes and utilities for Weather providers.
"""

from typing import Optional, Dict, List

from ..failures import say
from ..interfaces import WeatherProvider


class BaseWeatherProvider(WeatherProvider):
    """Base class with common functionality for Weather providers."""
    
    def _c_to_f(self, celsius: float) -> float:
        """Convert Celsius to Fahrenheit."""
        return celsius * 9/5 + 32
    
    def _f_to_c(self, fahrenheit: float) -> float:
        """Convert Fahrenheit to Celsius."""
        return (fahrenheit - 32) * 5/9
    
    def _mps_to_mph(self, mps: float) -> float:
        """Convert meters per second to miles per hour."""
        return mps * 2.237
    
    def _kmh_to_mph(self, kmh: float) -> float:
        """Convert kilometers per hour to miles per hour."""
        return kmh * 0.621


class WeatherProviderChain(WeatherProvider):
    """Weather provider chain that implements WeatherProvider interface.
    
    Reads config to determine which providers to use and in what order.
    Tries each provider until one succeeds (fallback pattern).
    
    Config:
        [weather]
        sources = tempest, open-meteo
    
    Usage:
        chain = WeatherProviderChain(config, secrets)
        result = chain.get_current(lat, lon)
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "It asks its weather sources in order and passes on the first answer."
        ),
    }
    
    def __init__(self, config, secrets):
        """Initialize the chain from config.
        
        Args:
            config: ConfigProvider for settings
            secrets: SecretsProvider for credentials
        """
        from ..registry import instantiate_provider, split_sources
        
        self._providers: List[WeatherProvider] = []
        self._provider_names: List[str] = []
        
        # Read sources from config
        sources = config.get("weather.sources", "open-meteo")
        self._config = config
        self._secrets = secrets
        
        for source in split_sources(sources):
            provider = instantiate_provider("weather", source, secrets, config)
            if provider:
                self._providers.append(provider)
                self._provider_names.append(source)
    
    @property
    def name(self) -> str:
        return f"chain({','.join(self._provider_names)})"
    
    def get_current(self, lat: Optional[float] = None,
                    lon: Optional[float] = None) -> Optional[Dict]:
        """Try each provider until one returns current conditions."""
        for provider in self._providers:
            try:
                result = provider.get_current(lat, lon)
                if result:
                    result["source"] = provider.name
                    return result
            except Exception as e:
                say(f"weather-chain: {provider.name}", e)
                continue
        return None
    
    def get_forecast(self, lat: Optional[float] = None,
                     lon: Optional[float] = None, days: int = 3) -> Optional[Dict]:
        """Try each provider until one returns a forecast."""
        for provider in self._providers:
            try:
                result = provider.get_forecast(lat, lon, days)
                if result:
                    result["source"] = provider.name
                    return result
            except Exception as e:
                say(f"weather-chain: {provider.name}", e)
                continue
        return None
    
    def get_all(self, lat: Optional[float] = None,
                lon: Optional[float] = None) -> Optional[Dict]:
        """Try each provider until one returns combined weather data."""
        for provider in self._providers:
            try:
                result = provider.get_all(lat, lon)
                if result:
                    return result
            except Exception as e:
                say(f"weather-chain: {provider.name}", e)
                continue
        return None
