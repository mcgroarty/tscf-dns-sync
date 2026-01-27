"""CloudFlare API client."""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

from tscf_dns_sync.config import CloudflareConfig
from tscf_dns_sync.models import DnsRecord, ExitCode, RecordType

logger = logging.getLogger(__name__)


class CloudflareError(Exception):
    """CloudFlare API error."""

    def __init__(self, message: str, exit_code: ExitCode = ExitCode.GENERAL_ERROR):
        super().__init__(message)
        self.exit_code = exit_code


class CloudflareClient:
    """Client for the CloudFlare API."""

    BASE_URL = "https://api.cloudflare.com/client/v4"
    MAX_RETRIES = 5
    BASE_DELAY = 1.0  # seconds
    MAX_DELAY = 60.0  # seconds

    def __init__(self, config: CloudflareConfig, domain: str):
        """Initialize the CloudFlare client.

        Args:
            config: CloudFlare configuration.
            domain: Target domain for DNS records.
        """
        self.config = config
        self.domain = domain
        self.zone_id = config.zone_id
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {config.api_token}",
                "Content-Type": "application/json",
            }
        )

    def _request(
        self,
        method: str,
        endpoint: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Make a request to the CloudFlare API with retry logic.

        Args:
            method: HTTP method.
            endpoint: API endpoint (relative to base URL).
            **kwargs: Additional arguments for requests.

        Returns:
            JSON response data.

        Raises:
            CloudflareError: If the request fails after retries.
        """
        url = f"{self.BASE_URL}{endpoint}"

        for attempt in range(self.MAX_RETRIES):
            try:
                response = self.session.request(method, url, **kwargs)

                if response.status_code == 401:
                    raise CloudflareError(
                        "CloudFlare authentication failed. Check your API token.",
                        ExitCode.AUTH_ERROR,
                    )

                if response.status_code == 429:
                    # Rate limited - use exponential backoff
                    delay = min(
                        self.BASE_DELAY * (2**attempt),
                        self.MAX_DELAY,
                    )
                    logger.warning(
                        f"CloudFlare rate limited. Retrying in {delay:.1f}s "
                        f"(attempt {attempt + 1}/{self.MAX_RETRIES})"
                    )
                    time.sleep(delay)
                    continue

                data = response.json()

                if not data.get("success", False):
                    errors = data.get("errors", [])
                    error_msg = "; ".join(
                        e.get("message", "Unknown error") for e in errors
                    )
                    raise CloudflareError(f"CloudFlare API error: {error_msg}")

                result: dict[str, Any] = data
                return result

            except requests.exceptions.ConnectionError as e:
                if attempt < self.MAX_RETRIES - 1:
                    delay = min(self.BASE_DELAY * (2**attempt), self.MAX_DELAY)
                    logger.warning(
                        f"CloudFlare connection error. Retrying in {delay:.1f}s "
                        f"(attempt {attempt + 1}/{self.MAX_RETRIES})"
                    )
                    time.sleep(delay)
                    continue
                raise CloudflareError(
                    f"Failed to connect to CloudFlare API: {e}",
                    ExitCode.NETWORK_ERROR,
                ) from e

            except requests.exceptions.HTTPError as e:
                raise CloudflareError(
                    f"CloudFlare API error: {e}",
                    ExitCode.GENERAL_ERROR,
                ) from e

        raise CloudflareError(
            "CloudFlare API request failed after max retries",
            ExitCode.NETWORK_ERROR,
        )

    def _ensure_zone_id(self) -> str:
        """Ensure we have a zone ID, auto-detecting if necessary.

        Returns:
            The zone ID.

        Raises:
            CloudflareError: If zone cannot be determined.
        """
        if self.zone_id:
            return self.zone_id

        # Auto-detect zone from domain
        logger.debug(f"Auto-detecting zone for domain: {self.domain}")

        data = self._request("GET", "/zones", params={"per_page": 50})
        zones = data.get("result", [])

        # Find the zone with the longest matching suffix
        matching_zone = None
        longest_match = 0

        for zone in zones:
            zone_name = zone.get("name", "")
            # Match if domain equals zone or is a proper subdomain (has . before zone)
            if (
                self.domain == zone_name or self.domain.endswith("." + zone_name)
            ) and len(zone_name) > longest_match:
                longest_match = len(zone_name)
                matching_zone = zone

        if not matching_zone:
            raise CloudflareError(
                f"Could not find CloudFlare zone for domain: {self.domain}. "
                "Please specify cloudflare.zone_id in your configuration.",
                ExitCode.CONFIG_ERROR,
            )

        zone_id: str = matching_zone["id"]
        self.zone_id = zone_id
        logger.debug(f"Auto-detected zone: {matching_zone['name']} ({self.zone_id})")
        return zone_id

    def get_dns_records(
        self, record_types: list[RecordType] | None = None
    ) -> list[DnsRecord]:
        """Get DNS records for the zone.

        Fetches ALL A/AAAA records in the zone (not filtered by domain) so that
        records from previous domain configurations can be detected as stale.

        Args:
            record_types: Filter by record types (default: A and AAAA).

        Returns:
            List of DnsRecord objects.
        """
        zone_id = self._ensure_zone_id()

        if record_types is None:
            record_types = ["A", "AAAA"]

        records: list[DnsRecord] = []

        for record_type in record_types:
            page = 1
            while True:
                params: dict[str, str | int] = {
                    "type": record_type,
                    "per_page": 100,
                    "page": page,
                }

                data = self._request(
                    "GET",
                    f"/zones/{zone_id}/dns_records",
                    params=params,
                )

                for record_data in data.get("result", []):
                    name = record_data.get("name", "")
                    record_type_val: str = record_data["type"]
                    if record_type_val not in ("A", "AAAA"):
                        continue

                    records.append(
                        DnsRecord(
                            id=record_data["id"],
                            name=name,
                            type=record_type_val,
                            content=record_data["content"],
                            ttl=record_data.get("ttl", 1),
                            proxied=record_data.get("proxied", False),
                            comment=record_data.get("comment"),
                        )
                    )

                # Check for more pages
                result_info = data.get("result_info", {})
                total_pages = result_info.get("total_pages", 1)
                if page >= total_pages:
                    break
                page += 1

        logger.debug(f"Retrieved {len(records)} DNS records from CloudFlare")
        return records

    def get_all_records_for_names(self, names: set[str]) -> list[DnsRecord]:
        """Get all DNS records (any type) for specific names.

        Used for conflict detection.

        Args:
            names: Set of fully qualified domain names.

        Returns:
            List of DnsRecord objects.
        """
        zone_id = self._ensure_zone_id()
        records: list[DnsRecord] = []

        # CloudFlare API doesn't support bulk name lookup, so we get all records
        # and filter. For large zones, this could be optimized.
        page = 1
        while True:
            params = {"per_page": 100, "page": page}
            data = self._request(
                "GET",
                f"/zones/{zone_id}/dns_records",
                params=params,
            )

            for record_data in data.get("result", []):
                name = record_data.get("name", "")
                if name in names:
                    records.append(
                        DnsRecord(
                            id=record_data["id"],
                            name=name,
                            type=record_data["type"],
                            content=record_data["content"],
                            ttl=record_data.get("ttl", 1),
                            proxied=record_data.get("proxied", False),
                            comment=record_data.get("comment"),
                        )
                    )

            result_info = data.get("result_info", {})
            total_pages = result_info.get("total_pages", 1)
            if page >= total_pages:
                break
            page += 1

        return records

    def create_record(
        self,
        name: str,
        record_type: RecordType,
        content: str,
        ttl: int,
        proxied: bool,
        comment: str,
    ) -> DnsRecord:
        """Create a DNS record.

        Args:
            name: Fully qualified domain name.
            record_type: Record type (A or AAAA).
            content: IP address.
            ttl: TTL in seconds.
            proxied: Whether CloudFlare proxy is enabled.
            comment: Record comment.

        Returns:
            The created DnsRecord.
        """
        zone_id = self._ensure_zone_id()

        data = self._request(
            "POST",
            f"/zones/{zone_id}/dns_records",
            json={
                "type": record_type,
                "name": name,
                "content": content,
                "ttl": ttl,
                "proxied": proxied,
                "comment": comment,
            },
        )

        record_data = data["result"]
        return DnsRecord(
            id=record_data["id"],
            name=record_data["name"],
            type=record_data["type"],
            content=record_data["content"],
            ttl=record_data.get("ttl", ttl),
            proxied=record_data.get("proxied", proxied),
            comment=record_data.get("comment"),
        )

    def update_record(
        self,
        record_id: str,
        name: str,
        record_type: str,
        content: str,
        ttl: int,
        proxied: bool,
        comment: str,
    ) -> DnsRecord:
        """Update a DNS record.

        Args:
            record_id: CloudFlare record ID.
            name: Fully qualified domain name.
            record_type: Record type (A or AAAA).
            content: IP address.
            ttl: TTL in seconds.
            proxied: Whether CloudFlare proxy is enabled.
            comment: Record comment.

        Returns:
            The updated DnsRecord.
        """
        zone_id = self._ensure_zone_id()

        data = self._request(
            "PUT",
            f"/zones/{zone_id}/dns_records/{record_id}",
            json={
                "type": record_type,
                "name": name,
                "content": content,
                "ttl": ttl,
                "proxied": proxied,
                "comment": comment,
            },
        )

        record_data = data["result"]
        return DnsRecord(
            id=record_data["id"],
            name=record_data["name"],
            type=record_data["type"],
            content=record_data["content"],
            ttl=record_data.get("ttl", ttl),
            proxied=record_data.get("proxied", proxied),
            comment=record_data.get("comment"),
        )

    def delete_record(self, record_id: str) -> None:
        """Delete a DNS record.

        Args:
            record_id: CloudFlare record ID.
        """
        zone_id = self._ensure_zone_id()
        self._request("DELETE", f"/zones/{zone_id}/dns_records/{record_id}")

    def validate_credentials(self) -> bool:
        """Validate that the API credentials are working.

        Returns:
            True if credentials are valid.

        Raises:
            CloudflareError: If credentials are invalid.
        """
        # Try to verify the token
        self._request("GET", "/user/tokens/verify")

        # Also verify we can access the zone
        self._ensure_zone_id()

        return True
