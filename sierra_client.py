"""
Thin wrapper around the Sierra REST API.

Uses sierra-ils-utils if available, falls back to raw httpx otherwise.
Credentials come from environment variables.
"""

import os
import time

import httpx


class SierraClient:
    """Authenticated client for the Sierra REST API."""

    def __init__(
        self,
        host=None,
        api_path=None,
        api_version=None,
        client_id=None,
        client_secret=None,
    ):
        self.host = host or os.getenv("SIERRA_HOST")
        self.api_path = api_path or os.getenv("SIERRA_API_PATH", "iii/sierra-api")
        self.api_version = api_version or os.getenv("SIERRA_API_VERSION", "v6")
        self.client_id = client_id or os.getenv("SIERRA_CLIENT_ID")
        self.client_secret = client_secret or os.getenv("SIERRA_CLIENT_SECRET")

        if not self.client_id or not self.client_secret:
            raise ValueError(
                "SIERRA_CLIENT_ID and SIERRA_CLIENT_SECRET "
                "must be set in environment or .env file."
            )

        if not self.host:
            raise ValueError(
                "SIERRA_HOST must be set in environment or .env file."
            )

        self.base_url = (
            f"https://{self.host}/{self.api_path}/{self.api_version}/"
        )
        self._token_info = None
        self._http = httpx.Client(timeout=120.0)
        self._sierra_lib = None
        self._init_lib()

    def _init_lib(self):
        """Try to load sierra-ils-utils; record whether it's available."""
        try:
            from sierra_ils_utils import SierraRESTClient

            self._sierra_lib = SierraRESTClient
            self._using_lib = True
        except ImportError:
            self._sierra_lib = None
            self._using_lib = False

    @property
    def _token_expired(self):
        """Check if the stored token is expired or about to expire."""
        if self._token_info is None:
            return True
        expires_at = self._token_info.get("_fetched_at", 0) + self._token_info.get(
            "expires_in", 3600
        )
        return time.time() + 30 >= expires_at  # 30s buffer

    def authenticate(self):
        """
        Obtain an OAuth 2.0 token via client credentials grant.

        Returns:
            dict with keys: access_token, token_type, expires_in
        """
        token_url = f"{self.base_url}token"
        resp = self._http.post(
            token_url,
            auth=httpx.BasicAuth(self.client_id, self.client_secret),
            data={"grant_type": "client_credentials"},
        )
        resp.raise_for_status()
        self._token_info = resp.json()
        self._token_info["_fetched_at"] = time.time()
        return self._token_info

    def get(self, resource, params=None):
        """
        GET a resource from the Sierra API.

        Args:
            resource: e.g. "items", "bibs", "patrons"
            params: dict of query parameters (limit, offset, fields, etc.)

        Returns:
            Parsed JSON response (dict).
        """
        # Strip leading/trailing slashes; we append our own
        resource = resource.strip("/")
        if self._using_lib:
            return self._get_via_lib(resource, params)
        else:
            return self._get_via_httpx(resource, params)

    def _get_via_lib(self, resource, params):
        """Use sierra-ils-utils SierraRESTClient."""
        with self._sierra_lib(
            base_url=self.base_url,
            client_id=self.client_id,
            client_secret=self.client_secret,
        ) as sierra:
            resp = sierra.request("GET", f"{resource}", params=params or {})
            resp.raise_for_status()
            return resp.json()

    def _get_via_httpx(self, resource, params):
        """Fallback: raw httpx with manual Bearer auth and token refresh."""
        if self._token_expired:
            self.authenticate()

        headers = {
            "Authorization": f"Bearer {self._token_info['access_token']}"
        }
        url = f"{self.base_url}{resource}"
        resp = self._http.get(url, params=params or {}, headers=headers)

        # Auto-refresh on 401 and retry once
        if resp.status_code == 401:
            self.authenticate()
            headers["Authorization"] = (
                f"Bearer {self._token_info['access_token']}"
            )
            resp = self._http.get(url, params=params or {}, headers=headers)

        resp.raise_for_status()
        return resp.json()

    def close(self):
        """Release the underlying HTTP client."""
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
