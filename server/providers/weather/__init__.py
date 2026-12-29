"""Current conditions and the forecast.

The factory builds them from [weather] in dashboard.conf. The chain asks its
sources in order until one answers:

    [weather]
    provider = weather-chain
    sources = tempest, open-meteo
"""

from .base import WeatherProviderChain
from .tempest import TempestProvider
from .open_meteo import OpenMeteoProvider

__all__ = [
    "WeatherProviderChain",
    "TempestProvider",
    "OpenMeteoProvider",
]
