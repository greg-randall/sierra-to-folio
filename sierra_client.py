"""
Thin wrapper around the Sierra REST API.

Handles env var loading, base URL construction, OAuth2 authentication,
and convenience get()/get_raw() methods with retry and token refresh.
All HTTP goes through a single shared httpx Client.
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
        self._http = httpx.Client(timeout=120.0)
        self._token_info = None
        self._token_fetched_at = 0

    # ---- auth ----

    def authenticate(self):
        """Obtain an OAuth 2.0 token via client credentials grant.

        Returns:
            dict with keys: access_token, token_type, expires_in
        """
        resp = self._http.post(
            f"{self.base_url}token",
            auth=httpx.BasicAuth(self.client_id, self.client_secret),
            data={"grant_type": "client_credentials"},
        )
        resp.raise_for_status()
        self._token_info = resp.json()
        self._token_fetched_at = time.time()
        return self._token_info

    @property
    def _token_expired(self):
        if self._token_info is None:
            return True
        return time.time() - self._token_fetched_at + 30 >= self._token_info.get(
            "expires_in", 3600
        )

    def _auth_headers(self, extra=None):
        if self._token_expired:
            self.authenticate()
        h = {"Authorization": f"Bearer {self._token_info['access_token']}"}
        if extra:
            h.update(extra)
        return h

    # ---- requests ----

    def _request(self, method, resource, params=None, headers=None, retries=3):
        """Make an HTTP request with retry on 5xx and 401 re-auth."""
        resource = resource.strip("/")
        url = f"{self.base_url}{resource}"

        for attempt in range(retries):
            h = self._auth_headers(headers)
            resp = self._http.request(method, url, params=params or {}, headers=h)

            if resp.status_code == 401:
                self.authenticate()
                h = self._auth_headers(headers)
                resp = self._http.request(method, url, params=params or {}, headers=h)

            if resp.status_code < 500:
                resp.raise_for_status()
                return resp

            # 5xx: backoff and retry
            if attempt < retries - 1:
                time.sleep(2 ** attempt)

        resp.raise_for_status()
        return resp

    def get(self, resource, params=None):
        """GET a resource. Returns parsed JSON."""
        return self._request("GET", resource, params=params).json()

    def get_raw(self, resource, params=None, headers=None):
        """GET a resource. Returns the raw httpx Response.

        Use this when you need response.elapsed, response.content, or
        custom Accept headers (e.g. application/marc-xml).
        """
        return self._request("GET", resource, params=params, headers=headers)

    def close(self):
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
