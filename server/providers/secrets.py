"""
Secrets Provider Interface and Implementations

Provides a clean abstraction for accessing secrets (API keys, tokens, passwords).
Secrets are accessed using a 'provider.key' format, e.g., 'flickr.key', 'gemini.token'.

Example usage:
    secrets = ConfFileSecretsProvider('/etc/dashboard/secrets.conf')
    flickr_key = secrets.get('flickr.key')
    gemini_key = secrets.get('gemini.key', default='')
"""

import configparser
import os
from abc import ABC, abstractmethod
from typing import Optional

from .config import PlainPercent


class SecretsProvider(ABC):
    """Abstract interface for secrets access.
    
    All secrets are accessed using 'provider.key' format:
        flickr.key
        gemini.key
        openwebui.endpoint
        openwebui.token
    """
    
    @abstractmethod
    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Get a secret by provider.key format.
        
        Args:
            key: Secret key in 'provider.key' format (e.g., 'flickr.key')
            default: Value to return if secret not found
            
        Returns:
            The secret value, or default if not found
        """
        pass
    
    def require(self, key: str) -> str:
        """Get a secret, raising an error if not found.
        
        Args:
            key: Secret key in 'provider.key' format
            
        Returns:
            The secret value
            
        Raises:
            KeyError: If the secret is not found
        """
        value = self.get(key)
        if value is None:
            raise KeyError(f"Required secret not found: {key}")
        return value
    
    def get_provider_secrets(self, provider: str) -> dict:
        """Get all secrets for a specific provider.
        
        Args:
            provider: Provider name (e.g., 'flickr', 'gemini')
            
        Returns:
            Dict of key -> value for all secrets matching 'provider.*'
        """
        # Default implementation - subclasses may override for efficiency
        return {}


class ConfFileSecretsProvider(SecretsProvider):
    """Secrets provider that reads from a conf file.
    
    File format (INI with [secrets] section):
        [secrets]
        flickr.key = your_api_key
        gemini.key = your_gemini_key
        openwebui.endpoint = https://openwebui.example/api/chat/completions
        openwebui.token = sk-xxxxx

    A long value may go on in the next line, if that is indented: it is one value.
    """
    
    def __init__(self, path: str):
        """Initialize from a conf file path.
        
        Args:
            path: Path to the secrets.conf file
        """
        self.path = path
        self.secrets = {}
        self._load()
    
    def _load(self):
        """Load secrets from the conf file."""
        if not os.path.exists(self.path):
            return
        
        config = configparser.ConfigParser(interpolation=PlainPercent())
        # Preserve case in keys
        config.optionxform = str
        config.read(self.path)
        
        if config.has_section('secrets'):
            for key, value in config.items('secrets'):
                self.secrets[key] = "".join(line.strip() for line in value.splitlines())
    
    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Get a secret by provider.key format."""
        return self.secrets.get(key, default)
    
    def get_provider_secrets(self, provider: str) -> dict:
        """Get all secrets for a specific provider."""
        prefix = f"{provider}."
        return {
            k[len(prefix):]: v 
            for k, v in self.secrets.items() 
            if k.startswith(prefix)
        }
    
    def reload(self):
        """Reload secrets from the file."""
        self.secrets = {}
        self._load()


class EnvSecretsProvider(SecretsProvider):
    """Secrets provider that reads from environment variables.
    
    Environment variable naming:
        flickr.key -> DASHBOARD_FLICKR_KEY
        openwebui.token -> DASHBOARD_OPENWEBUI_TOKEN
    """
    
    def __init__(self, prefix: str = "DASHBOARD"):
        """Initialize with an environment variable prefix.
        
        Args:
            prefix: Prefix for environment variables (default: DASHBOARD)
        """
        self.prefix = prefix
    
    def _to_env_name(self, key: str) -> str:
        """Convert provider.key to DASHBOARD_PROVIDER_KEY format."""
        # flickr.key -> DASHBOARD_FLICKR_KEY
        # openwebui.token -> DASHBOARD_OPENWEBUI_TOKEN
        normalized = key.upper().replace('.', '_').replace('-', '_')
        return f"{self.prefix}_{normalized}"
    
    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Get a secret from environment variables."""
        env_name = self._to_env_name(key)
        return os.environ.get(env_name, default)


class ChainedSecretsProvider(SecretsProvider):
    """Chains multiple secrets providers, trying each in order.
    
    Useful for falling back from env vars to conf file:
        secrets = ChainedSecretsProvider([
            EnvSecretsProvider(),
            ConfFileSecretsProvider('/etc/dashboard/secrets.conf')
        ])
    """
    
    def __init__(self, providers: list):
        """Initialize with a list of providers to try in order.
        
        Args:
            providers: List of SecretsProvider instances
        """
        self.providers = providers
    
    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Try each provider in order until a value is found."""
        for provider in self.providers:
            value = provider.get(key)
            if value is not None:
                return value
        return default
    
    def get_provider_secrets(self, provider: str) -> dict:
        """Merge secrets from all providers for a given provider name."""
        result = {}
        # Later providers override earlier ones
        for p in self.providers:
            result.update(p.get_provider_secrets(provider))
        return result
