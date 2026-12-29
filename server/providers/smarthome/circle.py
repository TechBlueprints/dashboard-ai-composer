"""
Circle Parental Control Provider.

Provides internet usage monitoring and profile management via Circle's cloud
services. Auth flow:

1. Get an identity JWT for the account from the backend it lives on:
   - Cognito (accounts from before the Aura migration): SRP sign-in against
     Circle's user pool -> id token + refresh token (see cognito.py)
   - Aura: `POST {aura}/auth/session/signin`, `Authorization: Public <key>`,
     with the account email/password -> access_token + refresh_token
   `auth_method` picks one. "auto" asks Cognito first and moves on to Aura only
   when the pool does not know the user, which costs no password attempt. Aura
   answers 401 InvalidCredentials for a Cognito account whatever the password.
2. Grant an admin token (`POST {auth}/api/v2/grant/admin`) with
   {"deviceid": ..., "jwt": <identity jwt>} -> admin token
3. Call VC endpoints (`{vc}/api/...`) with `Authorization: Bearer <admin_token>`
"""

import base64
import json
import ssl
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
from typing import Optional, Dict, List

from .cognito import CognitoError, CognitoSrp


class CircleAuthError(RuntimeError):
    """Circle turned down the sign-in or the admin token grant."""

    def __init__(self, message: str, user_not_found: bool = False):
        super().__init__(message)
        self.user_not_found = user_not_found


class CircleProvider:
    """Circle parental control provider.

    Provides access to Circle internet usage data and profiles.

    Authentication:
    - If admin_token is provided, uses it directly (read-only)
    - Otherwise, signs in with username/password (Cognito or Aura) and grants an admin token

    Usage:
        circle = CircleProvider(
            username="user@example.com",
            password="xxx",
            device_id="my-dashboard",
        )

        # List all profiles
        profiles = circle.list_profiles()

        # Get usage data for a profile
        usage = circle.get_usage_categories(profile_pid="abc123", day="0", ndays="1")
    """

    #: Whether it needs a model (providers/inference.py)
    INFERENCE = {
        "level": "procedural",
        "why": (
            "Profiles and usage as the service reports them."
        ),
    }

    DEFAULT_API_BASE = "https://api.aurasvc.io"
    DEFAULT_AUTH_BASE = "https://auth.meetcircle-blue.co"
    DEFAULT_VC_BASE = "https://vc.meetcircle-blue.co"
    # Circle's production user pool and mobile app client (public, no client secret)
    COGNITO_POOL_ID = "us-west-2_TiQsgtChT"
    COGNITO_CLIENT_ID = "fd7ail96985e3p3omb792ko0f"
    AUTH_METHODS = ("auto", "cognito", "aura")
    # After a rejected sign-in, wait before the next one: repeated bad sign-ins
    # could lock the family's account.
    AUTH_BACKOFF_S = 900

    def __init__(
        self,
        username: str = "",
        password: str = "",
        device_id: str = "dashboard",
        aura_public_key: str = "",
        admin_token: str = "",
        default_profile_pid: str = "",
        api_base_url: str = "",
        auth_base_url: str = "",
        vc_base_url: str = "",
        user_agent: str = "dashboard-ai-composer/1.0",
        auth_method: str = "auto",
    ):
        """Initialize Circle provider.

        Args:
            username: Circle account email
            password: Circle account password
            device_id: Stable device identifier for auth (any unique string)
            aura_public_key: Aura public key, needed only for accounts on Aura
            admin_token: Optional pre-authenticated admin token (bypasses login)
            default_profile_pid: Default profile ID for usage queries
            api_base_url: Optional Aura API base URL (defaults to api.aurasvc.io)
            auth_base_url: Optional Circle auth base URL (defaults to auth.meetcircle-blue.co)
            vc_base_url: Optional Circle VC base URL (defaults to vc.meetcircle-blue.co)
            user_agent: User-Agent header for API requests
            auth_method: Sign-in backend: "auto" (default), "cognito" or "aura"
        """
        auth_method = auth_method.strip().lower()
        if auth_method not in self.AUTH_METHODS:
            raise ValueError(f"circle.auth_method must be one of {self.AUTH_METHODS}, not {auth_method!r}")
        self._username = username
        self._password = password
        self._device_id = device_id
        self._aura_public_key = aura_public_key
        self._admin_token = admin_token
        self._default_profile_pid = default_profile_pid
        self._api_base = (api_base_url or self.DEFAULT_API_BASE).rstrip("/")
        self._auth_base = (auth_base_url or self.DEFAULT_AUTH_BASE).rstrip("/")
        self._vc_base = (vc_base_url or self.DEFAULT_VC_BASE).rstrip("/")
        self._user_agent = user_agent

        self._ssl_ctx = None
        self._circle_id = None
        self._aura_access_token = None
        self._aura_refresh_token = None

        self._cognito = CognitoSrp(self.COGNITO_POOL_ID, self.COGNITO_CLIENT_ID)
        self._cognito_id_token = None
        self._cognito_refresh_token = None
        # "auto" settles on the backend that knows the account
        self._auth_backend = auth_method if auth_method != "auto" else None
        self._auth_retry_at = 0.0
        # The server answers requests on threads; only one may sign in at a time
        self._auth_lock = threading.Lock()

    @property
    def API_BASE(self) -> str:
        """API base URL (for backward compatibility)."""
        return self._api_base

    @property
    def name(self) -> str:
        return "circle"

    @property
    def is_configured(self) -> bool:
        """Check if Circle is configured with credentials."""
        return bool(self._admin_token or (self._username and self._password))

    def _get_ssl_context(self):
        """Get SSL context."""
        if not self._ssl_ctx:
            self._ssl_ctx = ssl.create_default_context()
        return self._ssl_ctx

    def _http_json(
        self,
        url: str,
        method: str = "GET",
        headers: Optional[Dict] = None,
        body: Optional[Dict] = None,
    ) -> Dict:
        """Make an HTTP request and parse the JSON response."""
        all_headers = {
            "Accept": "application/json",
            "User-Agent": self._user_agent,
        }
        if headers:
            all_headers.update(headers)
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            all_headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=all_headers, method=method)
        with urllib.request.urlopen(req, timeout=30, context=self._get_ssl_context()) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"_raw": raw}

    def _ensure_token(self) -> Optional[str]:
        """Return a valid admin token, signing in if necessary, or None."""
        with self._auth_lock:
            if self._admin_token and not _jwt_is_expired(self._admin_token, leeway_s=60):
                return self._admin_token

            if not self._username or not self._password:
                return self._admin_token or None

            if time.time() < self._auth_retry_at:
                return None

            try:
                self._admin_token = self._login() or ""
            except CircleAuthError as e:
                self._auth_retry_at = time.time() + self.AUTH_BACKOFF_S
                print(f"[Circle] {e}; next sign-in no sooner than {self.AUTH_BACKOFF_S // 60} minutes from now")
                return None
            except Exception as e:
                print(f"[Circle] Sign-in could not be completed: {type(e).__name__}")
                return None
            return self._admin_token or None

    def _ensure_identity_jwt(self) -> Optional[str]:
        """The JWT the admin grant takes: a Cognito id token or an Aura access token."""
        if self._auth_backend == "aura":
            return self._ensure_aura_access_token()
        if self._auth_backend == "cognito":
            return self._ensure_cognito_id_token()

        try:
            token = self._ensure_cognito_id_token()
        except CircleAuthError as e:
            # Only an unknown user means "wrong backend". A rejected password
            # must not be sent on to Aura as well.
            if not e.user_not_found:
                raise
            self._auth_backend = "aura"
            return self._ensure_aura_access_token()
        self._auth_backend = "cognito"
        return token

    def _ensure_cognito_id_token(self) -> Optional[str]:
        """Get a valid Cognito id token, refreshing or re-signing-in as needed."""
        if self._cognito_id_token and not _jwt_is_expired(self._cognito_id_token, leeway_s=60):
            return self._cognito_id_token

        tokens = {}
        if self._cognito_refresh_token:
            try:
                tokens = self._cognito.refresh(self._cognito_refresh_token)
            except Exception:
                pass  # fall through to full sign-in

        if not tokens.get("id_token"):
            try:
                tokens = self._cognito.sign_in(self._username, self._password)
            except CognitoError as e:
                raise CircleAuthError(f"Cognito sign-in rejected: {e.code}", e.user_not_found) from e

        self._cognito_id_token = tokens.get("id_token") or None
        self._cognito_refresh_token = tokens.get("refresh_token") or None
        return self._cognito_id_token

    def _ensure_aura_access_token(self) -> Optional[str]:
        """Get a valid Aura access token, refreshing or re-signing-in as needed."""
        if self._aura_access_token and not _jwt_is_expired(self._aura_access_token, leeway_s=60):
            return self._aura_access_token

        if not self._aura_public_key:
            raise CircleAuthError("This account signs in on Aura, which needs circle.aura_public_key in secrets.conf")

        if self._aura_refresh_token:
            try:
                result = self._http_json(
                    f"{self._api_base}/auth/session/refresh_token",
                    method="POST",
                    headers={"Authorization": f"Public {self._aura_public_key}"},
                    body={"refresh_token": self._aura_refresh_token},
                )
                access = (result.get("access_token") or "").strip()
                refresh = (result.get("refresh_token") or "").strip()
                if access:
                    self._aura_access_token = access
                    self._aura_refresh_token = refresh or self._aura_refresh_token
                    return access
            except Exception:
                pass  # fall through to full sign-in

        result = self._auth_json(
            "Aura sign-in",
            f"{self._api_base}/auth/session/signin",
            headers={"Authorization": f"Public {self._aura_public_key}"},
            body={"alias": self._username, "password": self._password},
        )
        access = (result.get("access_token") or "").strip()
        refresh = (result.get("refresh_token") or "").strip()
        if not access:
            return None
        self._aura_access_token = access
        self._aura_refresh_token = refresh
        return access

    def _auth_json(self, step: str, url: str, body: Dict, headers: Optional[Dict] = None) -> Dict:
        """POST one sign-in step; a 4xx answer becomes CircleAuthError."""
        try:
            return self._http_json(url, method="POST", headers=headers, body=body)
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                raise CircleAuthError(f"{step} rejected: HTTP {e.code}") from e
            raise

    def _login(self) -> Optional[str]:
        """Sign in to Circle and return an admin token."""
        jwt = self._ensure_identity_jwt()
        if not jwt:
            return None

        result = self._auth_json(
            "Admin token grant",
            f"{self._auth_base}/api/v2/grant/admin",
            body={"deviceid": self._device_id, "jwt": jwt},
        )
        self._circle_id = result.get("circleid") or result.get("circleId")
        return (result.get("token") or result.get("access-token") or "").strip() or None

    def _request(self, path: str, method: str = "GET", data: Optional[Dict] = None) -> Optional[Dict]:
        """Make an authenticated VC API request."""
        token = self._ensure_token()
        if not token:
            return None

        url = f"{self._vc_base}{path}"
        try:
            return self._http_json(
                url,
                method=method,
                headers={"Authorization": f"Bearer {token}"},
                body=data,
            )
        except urllib.error.HTTPError as e:
            # Retry once on unauthorized with a freshly granted admin token
            if e.code in (401, 403):
                with self._auth_lock:
                    # Another thread may have replaced the token already
                    if self._admin_token == token:
                        self._admin_token = ""
                token = self._ensure_token()
                if not token:
                    return None
                return self._http_json(
                    url,
                    method=method,
                    headers={"Authorization": f"Bearer {token}"},
                    body=data,
                )
            raise

    def list_profiles(self) -> List[Dict]:
        """List all Circle profiles.

        Returns:
            List of profile dicts with pid (profile ID) and name
        """
        result = self._request("/api/QUERY/users")
        if not result:
            return []

        users = result.get("users") if isinstance(result, dict) else result
        if not isinstance(users, list):
            return []

        profiles = []
        for profile in users:
            if not isinstance(profile, dict):
                continue
            profiles.append({
                "pid": profile.get("pid") or profile.get("id"),
                "name": profile.get("name"),
                "type": profile.get("type") or profile.get("mode"),
                "avatarUrl": profile.get("avatarUrl") or profile.get("photo"),
            })

        return profiles

    def get_usage_categories(
        self,
        profile_pid: Optional[str] = None,
        day: str = "0",
        ndays: str = "1"
    ) -> Dict:
        """Get usage by category for a profile.

        Args:
            profile_pid: Profile ID (uses default if not specified)
            day: Days ago to start (0 = today)
            ndays: Number of days to include

        Returns:
            Dict with usage data by category
        """
        pid = profile_pid or self._default_profile_pid
        if not pid:
            return {"error": "No profile ID specified"}

        qs = urllib.parse.urlencode({"user": str(pid), "day": str(day), "ndays": str(ndays)})
        result = self._request(f"/api/LOGS/usage/categories?{qs}")

        if not result:
            return {"error": "Failed to fetch usage data"}

        return result

    def get_profile_usage(
        self,
        profile_pid: Optional[str] = None,
        day: str = "0",
        ndays: str = "1"
    ) -> Dict:
        """Get detailed usage for a profile.

        Args:
            profile_pid: Profile ID (uses default if not specified)
            day: Days ago to start (0 = today)
            ndays: Number of days to include

        Returns:
            Dict with detailed usage data
        """
        pid = profile_pid or self._default_profile_pid
        if not pid:
            return {"error": "No profile ID specified"}

        qs = urllib.parse.urlencode({"user": str(pid), "day": str(day), "ndays": str(ndays)})
        result = self._request(f"/api/LOGS/usage?{qs}")

        if not result:
            return {"error": "Failed to fetch usage data"}

        return result

    def get_circle_status(self) -> Optional[Dict]:
        """Get Circle device status.

        Returns:
            Dict with Circle device info
        """
        return self._request("/api/QUERY/circleinfo")


def _jwt_is_expired(token: str, leeway_s: int = 0) -> bool:
    """Best-effort JWT exp check. If it's not a JWT, treat as not expired."""
    try:
        parts = token.split(".")
        if len(parts) < 2:
            return False
        payload_b64 = parts[1].encode("utf-8")
        payload_b64 += b"=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8", errors="ignore"))
        exp = payload.get("exp")
        if not isinstance(exp, (int, float)):
            return False
        return (time.time() + leeway_s) >= float(exp)
    except Exception:
        return False
