"""
Config Provider Interface and Implementations

Provides a clean abstraction for accessing non-secret configuration.
Config values are accessed using 'section.key' format, e.g., 'peplink.host', 'thresholds.max_drive_time'.

Example usage:
    config = ConfFileConfigProvider('/etc/dashboard/dashboard.conf')
    peplink_host = config.get('peplink.host')
    max_drive_time = config.get_int('thresholds.max_drive_time', default=30)
"""

import configparser
import os
from abc import ABC, abstractmethod
from typing import Optional, Any


class ConfigProvider(ABC):
    """Abstract interface for configuration access.
    
    All config values are accessed using 'section.key' format:
        peplink.host
        peplink.username
        thresholds.max_drive_time
        intervals.gps_poll
        photo.sources
    """
    
    @abstractmethod
    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Get a config value by section.key format.
        
        Args:
            key: Config key in 'section.key' format (e.g., 'peplink.host')
            default: Value to return if config not found
            
        Returns:
            The config value as string, or default if not found
        """
        pass
    
    def get_int(self, key: str, default: int = 0) -> int:
        """Get a config value as integer."""
        value = self.get(key)
        if value is None:
            return default
        try:
            return int(value)
        except ValueError:
            return default
    
    def get_float(self, key: str, default: float = 0.0) -> float:
        """Get a config value as float."""
        value = self.get(key)
        if value is None:
            return default
        try:
            return float(value)
        except ValueError:
            return default
    
    def get_bool(self, key: str, default: bool = False) -> bool:
        """Get a config value as boolean."""
        value = self.get(key)
        if value is None:
            return default
        return value.lower() in ('true', 'yes', '1', 'on')
    
    def get_list(self, key: str, default: Optional[list] = None) -> list:
        """Get a config value as comma-separated list."""
        value = self.get(key)
        if value is None:
            return default or []
        return [item.strip() for item in value.split(',') if item.strip()]
    
    def require(self, key: str) -> str:
        """Get a config value, raising an error if not found.
        
        Args:
            key: Config key in 'section.key' format
            
        Returns:
            The config value
            
        Raises:
            KeyError: If the config is not found
        """
        value = self.get(key)
        if value is None:
            raise KeyError(f"Required config not found: {key}")
        return value
    
    def get_section(self, section: str) -> dict:
        """Get all config values for a specific section.
        
        Args:
            section: Section name (e.g., 'peplink', 'thresholds')
            
        Returns:
            Dict of key -> value for all config in that section
        """
        # Default implementation - subclasses may override for efficiency
        return {}


class PlainPercent(configparser.Interpolation):
    """A percent sign in a value is a percent sign, written once or twice.
    ConfigParser's own rule ends the server at the first single one, with the
    rest of the value, a password perhaps, in the message."""

    def before_get(self, parser, section, option, value, defaults):
        return value.replace("%%", "%") if value else value


class ConfFileConfigProvider(ConfigProvider):
    """Config provider that reads from a conf file.
    
    File format (standard INI):
        [peplink]
        host = 192.0.2.1
        username = admin
        
        [thresholds]
        max_drive_time = 30
        significant_move_miles = 1.0
        
        [intervals]
        gps_poll = 5
        motion_check = 15
    """
    
    def __init__(self, path: str):
        """Initialize from a conf file path.
        
        Args:
            path: Path to the dashboard.conf file
        """
        self.path = path
        self.config = {}
        self.sections = {}
        self._load()
    
    def _load(self):
        """Load config from the conf file."""
        if not os.path.exists(self.path):
            return
        
        parser = configparser.ConfigParser(interpolation=PlainPercent())
        # Preserve case in keys
        parser.optionxform = str
        parser.read(self.path)
        
        for section in parser.sections():
            self.sections[section] = {}
            for key, value in parser.items(section):
                full_key = f"{section}.{key}"
                self.config[full_key] = value
                self.sections[section][key] = value
    
    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Get a config value by section.key format."""
        return self.config.get(key, default)
    
    def get_section(self, section: str) -> dict:
        """Get all config values for a specific section."""
        return self.sections.get(section, {}).copy()
    
    def reload(self):
        """Reload config from the file."""
        self.config = {}
        self.sections = {}
        self._load()


class DefaultsConfigProvider(ConfigProvider):
    """Config provider with hardcoded defaults.
    
    Useful as a fallback when config file doesn't exist.
    """
    
    def __init__(self, defaults: dict):
        """Initialize with a defaults dictionary.
        
        Args:
            defaults: Dict of section.key -> value defaults
        """
        self.defaults = defaults
    
    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Get a config value from defaults."""
        return self.defaults.get(key, default)


class ChainedConfigProvider(ConfigProvider):
    """Chains multiple config providers, trying each in order.
    
    Useful for layering defaults with overrides:
        config = ChainedConfigProvider([
            ConfFileConfigProvider('/etc/dashboard/dashboard.conf'),
            DefaultsConfigProvider(DEFAULTS)
        ])
    """
    
    def __init__(self, providers: list):
        """Initialize with a list of providers to try in order.
        
        Args:
            providers: List of ConfigProvider instances
        """
        self.providers = providers
    
    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Try each provider in order until a value is found."""
        for provider in self.providers:
            value = provider.get(key)
            if value is not None:
                return value
        return default
    
    def get_section(self, section: str) -> dict:
        """Merge sections from all providers."""
        result = {}
        # Later providers get overridden by earlier ones
        for provider in reversed(self.providers):
            result.update(provider.get_section(section))
        return result


# Default configuration values
DEFAULTS = {
    # Server
    "server.port": "5000",
    
    # Thresholds
    "thresholds.significant_move_miles": "1.0",
    "thresholds.max_activity_distance": "15.0",
    "thresholds.max_drive_time": "30",
    "thresholds.max_osm_radius": "40",
    "thresholds.motion_threshold_mph": "20",
    "thresholds.stopped_delay_seconds": "60",
    
    # Intervals (seconds)
    "intervals.gps_poll": "5",
    "intervals.peplink_poll": "30",
    "intervals.motion_check": "15",
    
    # Paths
    "paths.cache_dir": "/var/cache/dashboard",
    "paths.state_file": "/var/cache/dashboard/state.json",
    
    # Flickr: how far around a place to look, in km (wide: parks and nature)
    "flickr.radius_tight": "0.15",
    "flickr.radius_wide": "1.0",
    
    # Location
    "location.sources": "peplink-gps,cell-tower,manual,ip-geolocation",
    
    # Circle (cloud integration)
    "circle.api_base_url": "https://api.aurasvc.io",
    "circle.auth_base_url": "https://auth.meetcircle-blue.co",
    "circle.vc_base_url": "https://vc.meetcircle-blue.co",
    "circle.user_agent": "dashboard-ai-composer/1.0",
}


def load_config(path: str = "/etc/dashboard/dashboard.conf") -> ConfigProvider:
    """Load configuration with defaults fallback.
    
    Args:
        path: Path to dashboard.conf file
        
    Returns:
        ConfigProvider that checks conf file first, then defaults
    """
    return ChainedConfigProvider([
        ConfFileConfigProvider(path),
        DefaultsConfigProvider(DEFAULTS)
    ])
