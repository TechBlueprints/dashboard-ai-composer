"""Driving times and distances.

The factory builds them from [routing] in dashboard.conf:

    [routing]
    provider = routing-chain
    sources = osrm
"""

from .base import RoutingProviderChain
from .osrm import OSRMProvider

__all__ = [
    "RoutingProviderChain",
    "OSRMProvider",
]
