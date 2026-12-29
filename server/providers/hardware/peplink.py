"""
Peplink Router Hardware Provider.

Provides router status including WAN, SpeedFusion, and client info.
Supports background polling with cached status.

Also exports PeplinkBase — a shared base class for any provider that talks
to the Peplink API (session management, SSL, authenticated fetch).
"""

import json
import ssl
import threading
import time
import urllib.request
from datetime import datetime
from typing import Optional, Dict, Callable

from ..failures import say


class PeplinkBase:
    """Shared base for Peplink API clients.

    Handles authentication (bauth cookie), SSL (self-signed cert), and JSON
    fetching with automatic re-login on stale session.  Subclass this for any
    provider that needs to call the Peplink REST API.
    """

    #: Settings without which the registry does not build it: a router's
    #: address and login are the deployment's, and there is no default.
    REQUIRED_SETTINGS = ("host", "username")

    def __init__(self, host: str, username: str, password: str = ""):
        self.host = host
        self.username = username
        self.password = password
        self._cookies = None
        self._ssl_ctx = None

    def _get_ssl_context(self):
        """Return an SSL context that accepts Peplink's self-signed cert."""
        if not self._ssl_ctx:
            self._ssl_ctx = ssl.create_default_context()
            self._ssl_ctx.check_hostname = False
            self._ssl_ctx.verify_mode = ssl.CERT_NONE
        return self._ssl_ctx

    def _login(self) -> Optional[str]:
        """Authenticate and return a bauth session cookie, or None on failure."""
        if not self.password:
            return None
        try:
            login_url = f"https://{self.host}/api/login"
            login_data = json.dumps({
                "username": self.username,
                "password": self.password
            }).encode()
            req = urllib.request.Request(
                login_url,
                data=login_data,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=10, context=self._get_ssl_context()) as resp:
                result = json.loads(resp.read().decode())
                if result.get("stat") == "ok":
                    for header in resp.headers.get_all("Set-Cookie") or []:
                        if "bauth=" in header:
                            return header.split(";")[0]
        except Exception as e:
            say("peplink: sign-in", e, "nothing is read from it")
        return None

    def _ensure_session(self) -> Optional[str]:
        """Return the current session cookie, logging in first if needed."""
        if not self._cookies:
            self._cookies = self._login()
        return self._cookies

    def _fetch_json(self, path: str) -> Optional[Dict]:
        """GET a Peplink API path and return parsed JSON.

        Re-authenticates once automatically if the session cookie is stale
        (i.e. the router returns stat=fail).
        """
        for _attempt in range(2):
            cookies = self._ensure_session()
            if not cookies:
                return None
            try:
                url = f"https://{self.host}{path}"
                req = urllib.request.Request(url, headers={"Cookie": cookies})
                with urllib.request.urlopen(req, timeout=10, context=self._get_ssl_context()) as resp:
                    data = json.loads(resp.read().decode())
                if data.get("stat") == "fail":
                    self._cookies = None  # Session stale — re-login and retry
                    continue
                return data
            except Exception as e:
                say("peplink", e, "nothing is read from it")
                return None
        return None


class PeplinkProvider(PeplinkBase):
    """Peplink router status provider with optional background polling.
    
    Provides WAN status, SpeedFusion status, and connected client count.
    
    Usage:
        # Without polling (on-demand fetch)
        peplink = PeplinkProvider(host="192.0.2.1", username="admin", password="xxx")
        status = peplink.get_status()
        
        # With background polling
        peplink = PeplinkProvider(host="192.0.2.1", username="admin", password="xxx", poll_interval=30)
        peplink.start()  # Start background polling
        status = peplink.get_cached_status()  # Returns last polled status
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "The router's own status readings."
        ),
    }
    
    def __init__(
        self,
        host: str,
        username: str,
        password: str = "",
        poll_interval: float = 30.0,
        log_func: Optional[Callable[[str], None]] = None
    ):
        """Initialize Peplink provider.

        Args:
            host: Router IP/hostname
            username: API username
            password: API password
            poll_interval: Seconds between status polls (0 to disable)
            log_func: Optional logging function
        """
        super().__init__(host=host, username=username, password=password)
        self._poll_interval = poll_interval
        self._log = log_func or (lambda x: None)

        # Cached status
        self._lock = threading.Lock()
        self._cached_status: Optional[Dict] = None
        self._last_updated: Optional[str] = None

        # Background polling
        self._running = False
        self._poll_thread: Optional[threading.Thread] = None
    
    @property
    def name(self) -> str:
        return "peplink"
    
    def start(self) -> None:
        """Start background polling thread."""
        if self._running or self._poll_interval <= 0:
            return
        
        self._running = True
        self._poll_thread = threading.Thread(target=self._poll_worker, daemon=True)
        self._poll_thread.start()
        self._log(f"Peplink polling started (interval: {self._poll_interval}s)")
    
    def stop(self) -> None:
        """Stop background polling thread."""
        self._running = False
    
    def _poll_worker(self) -> None:
        """Background thread to poll status."""
        while self._running:
            try:
                status = self.get_status()
                if status:
                    with self._lock:
                        self._cached_status = status
                        self._last_updated = datetime.now().isoformat()
            except Exception as e:
                self._log(f"Peplink poll error: {e}")
            
            time.sleep(self._poll_interval)
    
    def get_cached_status(self) -> Dict:
        """Get the last polled status (for API responses).
        
        Returns cached status dict with 'updated' timestamp.
        If polling not started, fetches on-demand.
        """
        with self._lock:
            if self._cached_status:
                return {
                    **self._cached_status,
                    "updated": self._last_updated
                }
        
        # Fallback to on-demand fetch
        status = self.get_status()
        if status:
            return {
                **status,
                "updated": datetime.now().isoformat()
            }
        
        return {
            "wan": {},
            "speedfusion": {"status": "UNKNOWN"},
            "clients": 0,
            "updated": None
        }
    
    def get_status_dict(self) -> Dict:
        """Get status formatted for API response.
        
        Returns:
            Dict with wan, speedfusion, clients, updated fields
        """
        return self.get_cached_status()
    
    def get_status(self) -> Optional[Dict]:
        """Get router status including WAN, SpeedFusion, and clients.
        
        This fetches fresh data from the router (not cached).
        Use get_cached_status() for background-polled data.
        """
        wan_data = self._fetch_json("/api/status.wan.connection")
        sf_data = self._fetch_json("/api/status.pepvpn")
        client_data = self._fetch_json("/api/status.client")
        
        if not wan_data:
            return None
        
        result = {
            "wan": wan_data.get("response", {}),
            "speedfusion": {"status": "UNKNOWN"},
            "clients": 0
        }
        
        # Parse SpeedFusion status
        if sf_data and "response" in sf_data:
            resp = sf_data["response"]
            if "profile" in resp:
                for key, val in resp["profile"].items():
                    if isinstance(val, dict) and val.get("status"):
                        result["speedfusion"] = {
                            "status": val["status"],
                            "name": val.get("name", key),
                            "id": key
                        }
                        break
        
        # Parse client count
        if client_data and "response" in client_data:
            client_list = client_data["response"].get("list", [])
            result["clients"] = len(client_list) if isinstance(client_list, list) else 0
        
        return result
    
    def get_wan_status(self) -> Optional[Dict]:
        """Get detailed WAN connection status."""
        data = self._fetch_json("/api/status.wan.connection")
        return data.get("response") if data else None
    
    def get_speedfusion_status(self) -> Optional[Dict]:
        """Get SpeedFusion VPN status."""
        data = self._fetch_json("/api/status.pepvpn")
        return data.get("response") if data else None
    
    def get_client_count(self) -> int:
        """Get number of connected clients."""
        data = self._fetch_json("/api/status.client")
        if data and "response" in data:
            client_list = data["response"].get("list", [])
            return len(client_list) if isinstance(client_list, list) else 0
        return 0
