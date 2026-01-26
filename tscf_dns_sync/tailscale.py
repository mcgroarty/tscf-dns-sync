"""TailScale API client with OAuth support."""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

from tscf_dns_sync.config import TailscaleConfig
from tscf_dns_sync.models import ExitCode, TailscaleDevice

logger = logging.getLogger(__name__)

# OAuth token endpoint
OAUTH_TOKEN_URL = "https://api.tailscale.com/api/v2/oauth/token"  # nosec B105


class TailscaleError(Exception):
    """TailScale API error."""

    def __init__(self, message: str, exit_code: ExitCode = ExitCode.GENERAL_ERROR):
        super().__init__(message)
        self.exit_code = exit_code


class TailscaleClient:
    """Client for the TailScale API using OAuth client credentials."""

    MAX_RETRIES = 5
    BASE_DELAY = 1.0  # seconds
    MAX_DELAY = 60.0  # seconds

    def __init__(self, config: TailscaleConfig):
        """Initialize the TailScale client.

        Args:
            config: TailScale configuration.
        """
        self.config = config
        self.base_url = config.api_base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        self._access_token: str | None = None

    def _get_access_token(self) -> str:
        """Obtain an OAuth access token using client credentials.

        Returns:
            Access token string.

        Raises:
            TailscaleError: If token exchange fails.
        """
        if self._access_token:
            return self._access_token

        logger.debug("Exchanging OAuth client credentials for access token")

        try:
            response = requests.post(
                OAUTH_TOKEN_URL,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=30,
            )

            if response.status_code == 401:
                raise TailscaleError(
                    "TailScale OAuth authentication failed. "
                    "Check your client_id and client_secret.",
                    ExitCode.AUTH_ERROR,
                )

            response.raise_for_status()
            token_data = response.json()
            access_token: str = token_data["access_token"]
            self._access_token = access_token
            logger.debug("Successfully obtained OAuth access token")
            return access_token

        except requests.exceptions.RequestException as e:
            raise TailscaleError(
                f"Failed to obtain TailScale OAuth token: {e}",
                ExitCode.AUTH_ERROR,
            ) from e
        except KeyError as e:
            raise TailscaleError(
                f"Invalid OAuth token response: missing {e}",
                ExitCode.AUTH_ERROR,
            ) from e

    def _request(
        self,
        method: str,
        endpoint: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Make a request to the TailScale API with retry logic.

        Args:
            method: HTTP method.
            endpoint: API endpoint (relative to base URL).
            **kwargs: Additional arguments for requests.

        Returns:
            JSON response data.

        Raises:
            TailscaleError: If the request fails after retries.
        """
        url = f"{self.base_url}{endpoint}"

        # Get OAuth access token
        access_token = self._get_access_token()
        headers = kwargs.pop("headers", {})
        headers["Authorization"] = f"Bearer {access_token}"

        for attempt in range(self.MAX_RETRIES):
            try:
                response = self.session.request(method, url, headers=headers, **kwargs)

                if response.status_code == 401:
                    # Token may have expired, clear and retry once
                    if attempt == 0 and self._access_token:
                        logger.debug("Access token may have expired, refreshing")
                        self._access_token = None
                        access_token = self._get_access_token()
                        headers["Authorization"] = f"Bearer {access_token}"
                        continue

                    raise TailscaleError(
                        "TailScale authentication failed. "
                        "Check your client_id and client_secret.",
                        ExitCode.AUTH_ERROR,
                    )

                if response.status_code == 429:
                    # Rate limited - use exponential backoff
                    delay = min(
                        self.BASE_DELAY * (2**attempt),
                        self.MAX_DELAY,
                    )
                    logger.warning(
                        f"TailScale rate limited. Retrying in {delay:.1f}s "
                        f"(attempt {attempt + 1}/{self.MAX_RETRIES})"
                    )
                    time.sleep(delay)
                    continue

                response.raise_for_status()
                result: dict[str, Any] = response.json()
                return result

            except requests.exceptions.ConnectionError as e:
                if attempt < self.MAX_RETRIES - 1:
                    delay = min(self.BASE_DELAY * (2**attempt), self.MAX_DELAY)
                    logger.warning(
                        f"TailScale connection error. Retrying in {delay:.1f}s "
                        f"(attempt {attempt + 1}/{self.MAX_RETRIES})"
                    )
                    time.sleep(delay)
                    continue
                raise TailscaleError(
                    f"Failed to connect to TailScale API: {e}",
                    ExitCode.NETWORK_ERROR,
                ) from e

            except requests.exceptions.HTTPError as e:
                raise TailscaleError(
                    f"TailScale API error: {e}",
                    ExitCode.GENERAL_ERROR,
                ) from e

        raise TailscaleError(
            "TailScale API request failed after max retries",
            ExitCode.NETWORK_ERROR,
        )

    def get_devices(self) -> list[TailscaleDevice]:
        """Get all devices in the tailnet.

        Returns:
            List of TailscaleDevice objects.
        """
        endpoint = f"/api/v2/tailnet/{self.config.tailnet}/devices"
        data = self._request("GET", endpoint)

        devices = []
        for device_data in data.get("devices", []):
            hostname = device_data.get("hostname", "")
            if not hostname:
                continue

            # TailScale returns addresses as a list of IP strings
            addresses = device_data.get("addresses", [])
            ipv4 = [addr for addr in addresses if "." in addr]
            ipv6 = [addr for addr in addresses if ":" in addr]

            devices.append(
                TailscaleDevice(
                    hostname=hostname,
                    ipv4_addresses=ipv4,
                    ipv6_addresses=ipv6,
                )
            )

        logger.debug(f"Retrieved {len(devices)} devices from TailScale")
        return devices

    def validate_credentials(self) -> bool:
        """Validate that the API credentials are working.

        Returns:
            True if credentials are valid.

        Raises:
            TailscaleError: If credentials are invalid.
        """
        # Try to list devices - this will fail if credentials are bad
        endpoint = f"/api/v2/tailnet/{self.config.tailnet}/devices"
        self._request("GET", endpoint)
        return True
