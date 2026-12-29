"""
Provider Registry

Dynamic registry that loads provider class mappings from config.
This enables a plugin-like architecture where providers can be
registered without modifying Python code.

Config format (in registry.conf or dashboard.conf):

    [registry.weather]
    weather-chain = providers.weather.base.WeatherProviderChain
    tempest = providers.weather.tempest.TempestProvider
    open-meteo = providers.weather.open_meteo.OpenMeteoProvider
    
    [registry.poi]
    poi-chain = providers.poi.base.POIProviderChain
    osm = providers.poi.osm.OSMProvider
    
    [secrets.weather.tempest]
    station_id = tempest.station_id
    token = tempest.token
    
    [secrets.poi.foursquare]
    api_key = foursquare.key
    
    [config.location.peplink-gps]
    host = peplink.host
    username = peplink.username

Chains are detected by checking if the provider name ends with '-chain'.
"""

import configparser
import importlib
import os
from typing import Dict, List, Type, Optional, Any, Set

from . import inference as _inference
from .config import PlainPercent


class ProviderRegistry:
    """Dynamic provider registry loaded from config files."""
    
    def __init__(self):
        self._classes: Dict[str, Dict[str, str]] = {}
        self._secrets: Dict[str, Dict[str, Dict[str, str]]] = {}
        self._config: Dict[str, Dict[str, Dict[str, str]]] = {}
        self._chains: Set[str] = set()
    
    def load_from_file(self, path: str):
        """Load registry entries from a config file.
        
        Args:
            path: Path to config file with [registry.*] sections
        """
        if not os.path.exists(path):
            return
        
        config = configparser.ConfigParser(interpolation=PlainPercent())
        config.optionxform = str  # Preserve case
        config.read(path)
        
        for section in config.sections():
            if section.startswith("registry."):
                # [registry.weather] -> provider_type = "weather"
                provider_type = section[len("registry."):]
                if provider_type not in self._classes:
                    self._classes[provider_type] = {}
                
                for name, class_path in config.items(section):
                    self._classes[provider_type][name] = class_path
                    if name.endswith("-chain"):
                        self._chains.add(name)
            
            elif section.startswith("secrets."):
                # [secrets.weather.tempest] -> type="weather", name="tempest"
                parts = section[len("secrets."):].split(".", 1)
                if len(parts) == 2:
                    provider_type, name = parts
                    if provider_type not in self._secrets:
                        self._secrets[provider_type] = {}
                    if name not in self._secrets[provider_type]:
                        self._secrets[provider_type][name] = {}
                    
                    for kwarg_name, secret_key in config.items(section):
                        self._secrets[provider_type][name][kwarg_name] = secret_key
            
            elif section.startswith("config."):
                # [config.location.peplink-gps] -> type="location", name="peplink-gps"
                parts = section[len("config."):].split(".", 1)
                if len(parts) == 2:
                    provider_type, name = parts
                    if provider_type not in self._config:
                        self._config[provider_type] = {}
                    if name not in self._config[provider_type]:
                        self._config[provider_type][name] = {}
                    
                    for kwarg_name, config_key in config.items(section):
                        self._config[provider_type][name][kwarg_name] = config_key
    
    def load_defaults(self):
        """Load built-in default provider registrations."""
        # Weather providers
        self._classes.setdefault("weather", {}).update({
            "weather-chain": "providers.weather.base.WeatherProviderChain",
            "tempest": "providers.weather.tempest.TempestProvider",
            "open-meteo": "providers.weather.open_meteo.OpenMeteoProvider",
        })
        
        # POI providers
        self._classes.setdefault("poi", {}).update({
            "poi-chain": "providers.poi.base.POIProviderChain",
            "configurable": "providers.poi.configurable.ConfigurablePOIProvider",
            "family-friendly": "providers.poi.family_friendly.FamilyFriendlyPOIProvider",
            "osm": "providers.poi.osm.OSMProvider",
            "foursquare": "providers.poi.foursquare.FoursquareProvider",
            "opentripmap": "providers.poi.opentripmap.OpenTripMapProvider",
            "wikipedia": "providers.poi.wikipedia.WikipediaProvider",
            "google-places": "providers.poi.google_places.GooglePlacesProvider",
            "llm": "providers.poi.llm.LLMPOIProvider",
            "cursor": "providers.poi.cursor.CursorPOIProvider",
            "immich": "providers.poi.immich.ImmichPOIProvider",
        })
        
        # Photo providers
        self._classes.setdefault("photo", {}).update({
            "photo-chain": "providers.photo.base.PhotoProviderChain",
            "flickr": "providers.photo.flickr.FlickrProvider",
            "wikimedia": "providers.photo.wikimedia.WikimediaPhotoProvider",
            "unsplash": "providers.photo.unsplash.UnsplashProvider",
            "google-places": "providers.photo.google_places.GooglePlacesProvider",
            "google-photos": "providers.photo.google_photos.GooglePhotosProvider",
            "yelp": "providers.photo.yelp.YelpPhotoProvider",
            "immich": "providers.photo.immich.ImmichPhotoProvider",
        })
        
        # Geocoding providers
        self._classes.setdefault("geocoding", {}).update({
            "geocoding-chain": "providers.geocoding.base.GeocodingProviderChain",
            "nominatim": "providers.geocoding.nominatim.NominatimProvider",
            "google-places": "providers.geocoding.google_places.GooglePlacesGeocodingProvider",
        })
        
        # Note: Enrichment is now part of POI providers (enrich() method)
        
        # Routing providers
        self._classes.setdefault("routing", {}).update({
            "routing-chain": "providers.routing.base.RoutingProviderChain",
            "osrm": "providers.routing.osrm.OSRMProvider",
        })
        
        # LLM providers
        self._classes.setdefault("llm", {}).update({
            "llm-chain": "providers.llm.base.LLMProviderChain",
            "gemini": "providers.llm.gemini.GeminiProvider",
            "openai": "providers.llm.openai.OpenAIProvider",
            "openwebui": "providers.llm.openwebui.OpenWebUIProvider",
            "open-webui": "providers.llm.openwebui.OpenWebUIProvider",
            "claude-cli": "providers.llm.claude_cli.ClaudeCliProvider",
            "cursor-cli": "providers.llm.cursor_cli.CursorCliProvider",
        })
        
        # Location providers
        self._classes.setdefault("location", {}).update({
            "location-chain": "providers.location.base.LocationProviderChain",
            "peplink-gps": "providers.location.peplink_gps.PeplinkGPSProvider",
            "cell-tower": "providers.location.cell_tower.CellTowerProvider",
            "manual": "providers.location.manual.ManualProvider",
            "itinerary": "providers.location.itinerary.ItineraryLocationProvider",
            "ip-geolocation": "providers.location.ip_geolocation.IPGeolocationProvider",
        })
        
        # Hardware providers
        self._classes.setdefault("hardware", {}).update({
            "peplink": "providers.hardware.peplink.PeplinkProvider",
            "victron": "providers.hardware.victron.VictronProvider",
            "victron-chain": "providers.hardware.HardwareProviderChain",
        })
        
        # Education providers
        self._classes.setdefault("education", {}).update({
            "canvas": "providers.education.canvas.CanvasProvider",
            "school-calendar": "providers.education.school_calendar.SchoolCalendarProvider",
        })
        
        # Smart Home providers
        self._classes.setdefault("smarthome", {}).update({
            "circle": "providers.smarthome.circle.CircleProvider",
        })

        # Layout providers (UI pane arrangement)
        self._classes.setdefault("layout", {}).update({
            "layout-chain": "providers.layout.chain.LayoutProviderChain",
            "static": "providers.layout.static.StaticLayoutProvider",
        })
        
        # Mark chains
        for provider_type, providers in self._classes.items():
            for name in providers:
                if name.endswith("-chain"):
                    self._chains.add(name)
        
        # Default secrets mappings
        self._secrets.setdefault("weather", {})["tempest"] = {
            "station_id": "tempest.station_id", 
            "token": "tempest.token"
        }
        self._secrets.setdefault("poi", {}).update({
            "foursquare": {"api_key": "foursquare.key"},
            "opentripmap": {"api_key": "opentripmap.key"},
            "google-places": {"api_key": "google.search_key"},
            "cursor": {"token": "cursor.auth_token"},
            "immich": {"endpoint": "immich.endpoint", "api_key": "immich.token"},
        })
        # immich POI: cookies/creds are secrets above; behaviour knobs are config.
        self._config.setdefault("poi", {})["immich"] = {
            "max_radius_km": "immich.max_radius_km",
            "area_latitude": "immich.area_latitude",
            "area_longitude": "immich.area_longitude",
            "area_radius_miles": "immich.area_radius_miles",
            "people_ratio": "immich.people_ratio",
            "people_terms": "immich.people_terms",
            "landscape_terms": "immich.landscape_terms",
            "people_limit": "immich.people_limit",
            "landscape_limit": "immich.landscape_limit",
            "recency_half_life": "immich.recency_half_life",
            "dedup_km": "immich.dedup_km",
            "min_detail": "immich.min_detail",
            "family_names": "immich.family_names",
            "family_match": "immich.family_match",
        }
        self._secrets.setdefault("photo", {}).update({
            "flickr": {"api_key": "flickr.key"},
            "unsplash": {"access_key": "unsplash.key"},
            "google-places": {"api_key": "google.search_key"},
            "google-photos": {
                "cookies_file": "google-photos.cookies_file",
            },
            "immich": {"endpoint": "immich.endpoint", "api_key": "immich.token"},
        })
        # photo immich: creds are secrets above; Airstream-banner knobs are config.
        self._config.setdefault("photo", {})["immich"] = {
            "query": "photo.airstream_query",
            "taken_after": "photo.airstream_taken_after",
            "size": "photo.airstream_size",
            "max_video_seconds": "photo.airstream_max_video_seconds",
        }
        self._config["photo"]["flickr"] = {
            "radius_tight": "flickr.radius_tight",
            "radius_wide": "flickr.radius_wide",
        }
        # google-photos: cookies file is a secret; behaviour knobs are config.
        self._config.setdefault("photo", {})["google-photos"] = {
            "accounts": "google-photos.accounts",
            "max_radius_km": "google-photos.max_radius_km",
            "max_edge": "google-photos.max_edge",
            "exclude_archived": "google-photos.exclude_archived",
            "exclude_videos": "google-photos.exclude_videos",
            "require_geo": "google-photos.require_geo",
            "max_pages": "google-photos.max_pages",
        }
        self._secrets.setdefault("geocoding", {})["google-places"] = {"api_key": "google.search_key"}
        # Note: Enrichment is now part of POI providers (credentials in poi section)
        self._secrets.setdefault("llm", {}).update({
            "gemini": {"api_key": "gemini.key"},
            "openai": {"api_key": "openai.key"},
            "openwebui": {"endpoint": "openwebui.endpoint", "token": "openwebui.token"},
            "open-webui": {"endpoint": "openwebui.endpoint", "token": "openwebui.token"},
            "claude-cli": {"oauth_token": "claude.oauth_token"},
            "cursor-cli": {"token": "cursor.auth_token"},
        })
        self._secrets.setdefault("location", {}).update({
            "peplink-gps": {"host": "peplink.host", "username": "peplink.username", "password": "peplink.password"},
            "cell-tower": {"peplink_host": "peplink.host", "peplink_username": "peplink.username",
                          "peplink_password": "peplink.password", "google_api_key": "google.search_key"},
            "manual": {"latitude": "location.latitude", "longitude": "location.longitude", "name": "location.name",
                       "until": "location.until"},
        })
        self._secrets.setdefault("hardware", {}).update({
            "peplink": {"host": "peplink.host", "username": "peplink.username", "password": "peplink.password"},
            "victron": {"token": "victron.token", "installation_id": "victron.installation_id"},
        })
        self._secrets.setdefault("education", {})["canvas"] = {"domain": "canvas.domain", "token": "canvas.token"}
        
        # Config mappings for education
        self._config.setdefault("education", {})["canvas"] = {
            "hidden_courses": "canvas.hidden_courses",
            "overdue_days_max": "thresholds.overdue_days_max",
        }
        self._config.setdefault("education", {})["school-calendar"] = {
            "calendar_url": "school_calendar.url",
        }
        self._secrets.setdefault("smarthome", {})["circle"] = {
            "username": "circle.username",
            "password": "circle.password",
            "device_id": "circle.device_id",
            "aura_public_key": "circle.aura_public_key",
            "admin_token": "circle.admin_token",
        }
        self._config.setdefault("smarthome", {})["circle"] = {
            "api_base_url": "circle.api_base_url",
            "auth_base_url": "circle.auth_base_url",
            "vc_base_url": "circle.vc_base_url",
            "user_agent": "circle.user_agent",
            "auth_method": "circle.auth_method",
            "default_profile_pid": "circle.profile_pid",
        }
        
        # Default config mappings
        self._config.setdefault("location", {}).update({
            "peplink-gps": {"host": "peplink.host", "username": "peplink.username"},
            "cell-tower": {"peplink_host": "peplink.host", "peplink_username": "peplink.username"},
            "itinerary": {"itinerary_file": "itinerary.file"},
        })
        self._config.setdefault("hardware", {})["peplink"] = {"host": "peplink.host", "username": "peplink.username"}
    
    def get_class(self, provider_type: str, name: str) -> Optional[Type]:
        """Get a provider class by type and name.
        
        Args:
            provider_type: Type of provider (weather, poi, etc.)
            name: Provider name (tempest, osm, etc.)
            
        Returns:
            The provider class, or None if not found
        """
        class_path = self._classes.get(provider_type, {}).get(name)
        if not class_path:
            return None
        
        try:
            module_path, class_name = class_path.rsplit(".", 1)
            module = importlib.import_module(module_path)
            provider_class = getattr(module, class_name)
        except (ImportError, AttributeError) as e:
            print(f"Failed to load provider {provider_type}/{name}: {e}")
            return None
        # Every provider says whether it needs a model, a deployment's own
        # included ([registry.<type>] in dashboard.conf). One that does not
        # is not loaded.
        if _inference.of(provider_class) is None:
            print(f"Provider {provider_type}/{name} refused: {class_path} has no "
                  f"INFERENCE label (providers/inference.py)")
            return None
        return provider_class
    
    def is_chain(self, name: str) -> bool:
        """Check if a provider name is a chain."""
        return name in self._chains or name.endswith("-chain")
    
    def get_secrets_map(self, provider_type: str, name: str) -> Dict[str, str]:
        """Get secrets mapping for a provider."""
        return self._secrets.get(provider_type, {}).get(name, {})
    
    def get_config_map(self, provider_type: str, name: str) -> Dict[str, str]:
        """Get config mapping for a provider."""
        return self._config.get(provider_type, {}).get(name, {})
    
    def list_providers(self, provider_type: str) -> list:
        """List available provider names for a type."""
        return list(self._classes.get(provider_type, {}).keys())
    
    def list_types(self) -> list:
        """List available provider types."""
        return list(self._classes.keys())
    
    def _instantiate_configurable_poi(self, provider_class, secrets, config, extra_kwargs):
        """Instantiate the ConfigurablePOIProvider with all its dependencies.
        
        The ConfigurablePOIProvider needs:
        - Discovery providers (OSM, Foursquare, etc.)
        - LLM provider for ranking/suggestions
        - Geocoding provider for coordinate verification
        - Routing provider for drive time filtering
        """
        # Get list of discovery providers from config
        sources = config.get("poi.sources", "osm") if config else "osm"
        
        discovery_providers = []
        for source in split_sources(sources):
            if source in ("llm", "configurable"):
                continue  # Skip meta-providers
            
            provider = self.instantiate("poi", source, secrets, config)
            if provider:
                discovery_providers.append(provider)
        
        # Get LLM provider for ranking/suggestions (uses poi-ai purpose from config)
        llm_provider = None
        try:
            from .llm.base import LLMProviderChain
            llm_provider = LLMProviderChain(config, secrets, purpose="poi-ai")
        except Exception as e:
            print(f"[Registry] Could not create poi-ai LLM: {e}")
        
        # Get description expander LLM (fallback when Google doesn't have descriptions)
        description_expander_llm = None
        try:
            from .llm.base import LLMProviderChain
            description_expander_llm = LLMProviderChain(config, secrets, purpose="description-expander")
        except Exception as e:
            print(f"[Registry] Could not create description-expander LLM: {e}")

        # Get web-search discovery LLM (supplements sparse structured results).
        # Uses the [poi-ai] config section — that's where dashboard.conf defines
        # the web-search-enabled POI suggestion chain. (A previous "poi-discovery"
        # purpose here matched no config section, silently falling back to a
        # keyless default so web discovery never actually ran.)
        discovery_llm = None
        try:
            from .llm.base import LLMProviderChain
            discovery_llm = LLMProviderChain(config, secrets, purpose="poi-ai")
        except Exception as e:
            print(f"[Registry] Could not create poi-ai discovery LLM: {e}")
        
        # Get geocoding provider — the config value may be a cache spec like
        # diskCache(geocoding-chain, time=720h). registry.instantiate() can't
        # parse cache specs (that's factory logic), which silently left the POI
        # pipeline with NO geocoder: every LLM-discovered POI kept no
        # coordinates and died at the drive-time filter.
        geocoding_provider = None
        geocoding_name = config.get("geocoding.provider", "geocoding-chain") if config else None
        if geocoding_name:
            try:
                geocoding_provider = self._instantiate_spec("geocoding", geocoding_name, secrets, config)
            except Exception as e:
                print(f"[Registry] Could not create POI geocoding provider: {e}")
                geocoding_provider = None
        
        # Get routing provider
        routing_provider = None
        routing_name = config.get("routing.provider", "routing-chain") if config else None
        if routing_name:
            try:
                routing_provider = self._instantiate_spec("routing", routing_name, secrets, config)
            except Exception as e:
                print(f"[Registry] Could not create POI routing provider: {e}")

        try:
            return provider_class(
                config=config,
                secrets=secrets,
                discovery_providers=discovery_providers,
                llm_provider=llm_provider,
                description_expander_llm=description_expander_llm,
                discovery_llm=discovery_llm,
                geocoding_provider=geocoding_provider,
                routing_provider=routing_provider,
                **extra_kwargs
            )
        except Exception as e:
            print(f"Failed to instantiate configurable POI provider: {e}")
            return None
    
    def _instantiate_spec(self, provider_type: str, spec: str, secrets, config):
        """A provider by its name, or by the cache a setting puts around it:
        diskCache(routing-chain, time=24h)."""
        from .cache import parse_cache_spec, create_cached_provider
        cache_type, inner_name, policy_spec, cache_options = parse_cache_spec(spec)
        provider = self.instantiate(provider_type, inner_name, secrets, config)
        if provider and cache_type != "none":
            provider = create_cached_provider(
                provider=provider,
                cache_type=cache_type,
                predicate_spec=policy_spec,
                options=cache_options,
            )
        return provider

    def _instantiate_family_friendly_poi(self, provider_class, secrets, config, extra_kwargs):
        """Instantiate the FamilyFriendlyPOIProvider wrapper.
        
        Wraps the configurable POI provider with family-friendly filtering.
        """
        # Get the inner provider (configurable by default)
        inner_name = extra_kwargs.pop("inner_provider", "configurable")
        inner_provider = self.instantiate("poi", inner_name, secrets, config)
        
        if not inner_provider:
            print(f"[Registry] Could not create inner provider: {inner_name}")
            return None
        
        # Get LLM provider for filtering
        llm_provider = None
        try:
            from .llm.base import LLMProviderChain
            llm_provider = LLMProviderChain(config, secrets, purpose="family-filter")
        except Exception as e:
            print(f"[Registry] Could not create family-filter LLM: {e}")
        
        blocked = (config.get("family-filter.blocked_words") if config else None) or ""
        try:
            return provider_class(
                inner_provider=inner_provider,
                llm_provider=llm_provider,
                children_ages=(config.get("poi.children_ages") if config else None) or "",
                blocked_words=blocked.split(","),
                **extra_kwargs
            )
        except Exception as e:
            print(f"Failed to instantiate family-friendly POI provider: {e}")
            return None
    
    def instantiate(self, provider_type: str, name: str,
                    secrets=None, config=None, **extra_kwargs) -> Optional[Any]:
        """Instantiate a provider by type and name.
        
        Args:
            provider_type: Type of provider (weather, poi, etc.)
            name: Provider name (tempest, osm, weather-chain, static(...), etc.)
            secrets: SecretsProvider for credentials
            config: ConfigProvider for settings
            **extra_kwargs: Additional kwargs to pass to constructor
            
        Returns:
            Provider instance, or None if instantiation fails
        """
        # Check for static provider spec (e.g., static({"temp": 72}) or static(config.key))
        from .cache import parse_static_spec
        static_proxy = parse_static_spec(name, config)
        if static_proxy is not None:
            return static_proxy
        
        provider_class = self.get_class(provider_type, name)
        if not provider_class:
            return None
        
        kwargs = dict(extra_kwargs)
        
        # Special handling for ConfigurablePOIProvider
        if provider_type == "poi" and name == "configurable":
            return self._instantiate_configurable_poi(provider_class, secrets, config, extra_kwargs)
        
        # Special handling for FamilyFriendlyPOIProvider
        if provider_type == "poi" and name == "family-friendly":
            return self._instantiate_family_friendly_poi(provider_class, secrets, config, extra_kwargs)

        # Cursor POI provider needs a geocoder for coordinate verification
        if provider_type == "poi" and name == "cursor":
            geocoding_name = config.get("geocoding.provider", "geocoding-chain") if config else None
            if geocoding_name and "geocoding_provider" not in kwargs:
                kwargs["geocoding_provider"] = self.instantiate(
                    "geocoding", geocoding_name, secrets, config
                )
        
        # Chain providers need config and secrets passed directly
        if self.is_chain(name):
            kwargs["config"] = config
            kwargs["secrets"] = secrets
        else:
            # Regular providers get secrets/config values extracted
            
            # Get secrets for this provider
            secrets_map = self.get_secrets_map(provider_type, name)
            if secrets and secrets_map:
                for kwarg_name, secret_key in secrets_map.items():
                    value = secrets.get(secret_key)
                    if value:
                        # Handle type conversions
                        if kwarg_name in ("latitude", "longitude"):
                            try:
                                value = float(value)
                            except (ValueError, TypeError):
                                continue
                        kwargs[kwarg_name] = value
                
                # Check if required secrets are missing
                required_secrets = {"api_key", "token", "password", "client_id", "client_secret"}
                missing_required = any(
                    k in required_secrets and k not in kwargs
                    for k in secrets_map.keys()
                )
                if missing_required and secrets_map:
                    return None
            
            # Get config for this provider
            config_map = self.get_config_map(provider_type, name)
            if config and config_map:
                # Known list parameters that should be parsed from comma-separated strings
                list_params = {"hidden_courses", "excluded_categories", "included_categories"}
                
                for kwarg_name, config_key in config_map.items():
                    value = config.get(config_key)
                    if value and kwarg_name not in kwargs:
                        # Parse comma-separated strings into lists for known list params
                        if kwarg_name in list_params and isinstance(value, str):
                            value = [v.strip() for v in value.split(",") if v.strip()]
                        kwargs[kwarg_name] = value
        
        # Settings a class cannot do without and has no default for (a
        # router's address, a school's calendar): not built without them.
        lacking = [k for k in getattr(provider_class, "REQUIRED_SETTINGS", ())
                   if not kwargs.get(k)]
        if lacking:
            print(f"Provider {provider_type}/{name} not built: "
                  f"{', '.join(lacking)} not set")
            return None

        try:
            return provider_class(**kwargs)
        except Exception as e:
            print(f"Failed to instantiate {provider_type}/{name}: {e}")
            return None


# Global registry instance
_registry: Optional[ProviderRegistry] = None


def get_registry() -> ProviderRegistry:
    """Get the global registry instance, creating if needed."""
    global _registry
    if _registry is None:
        _registry = ProviderRegistry()
        _registry.load_defaults()
    return _registry


def init_registry(config_paths: list = None) -> ProviderRegistry:
    """Initialize the registry with optional config files.
    
    Args:
        config_paths: List of config file paths to load
        
    Returns:
        The initialized registry
    """
    global _registry
    _registry = ProviderRegistry()
    _registry.load_defaults()
    
    if config_paths:
        for path in config_paths:
            _registry.load_from_file(path)
    
    return _registry


# Convenience functions that use the global registry

def get_provider_class(provider_type: str, name: str) -> Optional[Type]:
    """Get a provider class by type and name."""
    return get_registry().get_class(provider_type, name)


def split_sources(sources: str) -> List[str]:
    """The entries of a list of sources, split at its commas, but not at those
    inside brackets: 'tempest, static({"a": 1, "b": 2})' is two entries."""
    entries, entry, depth = [], "", 0
    for char in sources or "":
        depth += (char == "(") - (char == ")")
        if char == "," and depth <= 0:
            entries.append(entry)
            entry = ""
        else:
            entry += char
    return [e.strip() for e in entries + [entry] if e.strip()]


def instantiate_provider(provider_type: str, name: str,
                         secrets=None, config=None, **extra_kwargs) -> Optional[Any]:
    """Instantiate a provider by type and name."""
    return get_registry().instantiate(provider_type, name, secrets, config, **extra_kwargs)


def list_providers(provider_type: str) -> list:
    """List available provider names for a type."""
    return get_registry().list_providers(provider_type)
