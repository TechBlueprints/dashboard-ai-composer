"""
Static Payload Provider Proxy

A proxy that returns a fixed payload from configuration.
Useful as a fallback in provider chains when all other providers fail.

Config syntax:
    static({"temp": 72, "conditions": "Unknown"})
    static({"activities": [], "message": "No activities available"})
    fixed({"error": false, "data": null})

Example, with the payload in a section of its own:
    [hardware]
    victron_sources = victron, static(victron.fallback)

    [victron.fallback]
    data = {"batteries": [], "status": "offline"}
"""

import json
import re
from typing import Any, Callable, Dict, Optional, Set


class StaticProxy:
    """Provider proxy that returns a fixed payload.
    
    Returns the same payload for any method call. Useful as the last
    provider in a chain to ensure a valid response even when all
    real providers fail.
    
    Usage:
        # From config string
        proxy = StaticProxy.from_string('{"temp": 72, "source": "fallback"}')
        
        # Direct instantiation
        proxy = StaticProxy(
            payload={"activities": [], "location_name": "Unknown"},
            name="fallback"
        )
        
        # Use like any provider
        result = proxy.get_all(lat, lon)  # Returns the fixed payload
    """
    
    def __init__(
        self,
        payload: Any,
        name: str = "static",
        methods: Optional[Set[str]] = None,
    ):
        """Initialize static proxy.
        
        Args:
            payload: The fixed payload to return
            name: Provider name for logging
            methods: Optional set of method names that return the payload.
                    If None, all method calls return the payload.
        """
        self._payload = payload
        self._name = name
        self._methods = methods
        self._call_count = 0
    
    @property
    def name(self) -> str:
        return self._name
    
    @property
    def payload(self) -> Any:
        """Get the fixed payload."""
        return self._payload
    
    @property
    def call_count(self) -> int:
        """Number of times a method was called."""
        return self._call_count
    
    @classmethod
    def from_string(cls, payload_str: str, name: str = "static") -> "StaticProxy":
        """Create from a JSON string.
        
        Args:
            payload_str: JSON string of the payload
            name: Provider name
            
        Returns:
            Configured StaticProxy
            
        Raises:
            ValueError: If JSON is invalid
        """
        try:
            payload = json.loads(payload_str)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON payload: {e}")
        
        return cls(payload=payload, name=name)
    
    @classmethod
    def from_config(cls, config, key: str, name: str = "static") -> "StaticProxy":
        """Create from a config provider.
        
        Args:
            config: ConfigProvider instance
            key: Config key containing the JSON payload
            name: Provider name
            
        Returns:
            Configured StaticProxy
        """
        payload_str = config.get(key, "{}")
        return cls.from_string(payload_str, name=name)
    
    def __getattr__(self, name: str) -> Callable:
        """Return a method that returns the fixed payload.
        
        Any method call on this proxy returns the fixed payload.
        """
        if name.startswith("_"):
            raise AttributeError(name)
        
        def method(*args, **kwargs) -> Any:
            self._call_count += 1
            return self._payload
        
        # Check if this method should return the payload
        if self._methods is not None and name not in self._methods:
            raise AttributeError(f"Method {name} not configured for static proxy")
        
        return method
    
    def __repr__(self) -> str:
        payload_preview = str(self._payload)
        if len(payload_preview) > 50:
            payload_preview = payload_preview[:47] + "..."
        return f"StaticProxy({payload_preview})"


class StaticProviderFactory:
    """Factory for creating static providers from config specs.
    
    Parses config strings like:
        static({"temp": 72})           - Inline JSON payload
        fixed({"data": null})          - Inline JSON payload
        fallback(victron.fallback)     - Config reference (reads from [victron.fallback] section)
        static(config.key.data)        - Config reference (reads from config.key.data)
    """
    
    # Aliases for static provider in config
    ALIASES = ("static", "fixed", "fallback", "default", "stub", "mock")
    
    @classmethod
    def is_static_spec(cls, spec: str) -> bool:
        """Check if a spec string is for a static provider."""
        spec = spec.strip().lower()
        for alias in cls.ALIASES:
            if spec.startswith(f"{alias}("):
                return True
        return False
    
    @classmethod
    def parse_spec(cls, spec: str) -> tuple:
        """Parse a static provider spec.
        
        Args:
            spec: String like "static({...})" or "static(config.key)"
            
        Returns:
            Tuple of (alias, content, is_config_ref)
            is_config_ref is True if content is a config key reference
        """
        spec = spec.strip()
        
        # Match: alias({json}) or alias(config.key)
        for alias in cls.ALIASES:
            pattern = rf'^{alias}\s*\(\s*(.+)\s*\)$'
            match = re.match(pattern, spec, re.IGNORECASE | re.DOTALL)
            if match:
                content = match.group(1).strip()
                # Check if it's a config reference (doesn't start with { or [)
                is_config_ref = not content.startswith('{') and not content.startswith('[')
                return (alias, content, is_config_ref)
        
        raise ValueError(f"Invalid static provider spec: {spec}")
    
    @classmethod
    def create(cls, spec: str, config=None) -> StaticProxy:
        """Create a StaticProxy from a spec string.
        
        Args:
            spec: String like "static({\"temp\": 72})" or "static(config.key)"
            config: Optional ConfigProvider for resolving config references
            
        Returns:
            Configured StaticProxy
        """
        alias, content, is_config_ref = cls.parse_spec(spec)
        
        if is_config_ref:
            # Content is a config key reference like "victron.fallback"
            # Read from config section [victron.fallback] key "data"
            if config:
                payload_json = config.get(f"{content}.data", "{}")
                return StaticProxy.from_string(payload_json, name=f"{alias}-{content}")
            else:
                # No config provided, return empty payload
                return StaticProxy(payload={}, name=f"{alias}-{content}")
        else:
            # Content is inline JSON
            return StaticProxy.from_string(content, name=alias)


def parse_static_spec(spec: str, config=None) -> Optional[StaticProxy]:
    """Parse a spec and return StaticProxy if it's a static spec.
    
    Args:
        spec: Provider spec string
        config: Optional ConfigProvider for resolving config references
        
    Returns:
        StaticProxy if spec is for static provider, None otherwise
    """
    if StaticProviderFactory.is_static_spec(spec):
        return StaticProviderFactory.create(spec, config)
    return None
