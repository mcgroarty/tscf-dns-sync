"""Tests for CloudFlare API client."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from tscf_dns_sync.cloudflare import CloudflareClient, CloudflareError
from tscf_dns_sync.config import CloudflareConfig
from tscf_dns_sync.models import ExitCode


@pytest.fixture
def cloudflare_config() -> CloudflareConfig:
    """Create a test CloudFlare configuration."""
    return CloudflareConfig(
        api_token="test-token",
        zone_id="test-zone-id",
    )


@pytest.fixture
def cloudflare_config_no_zone() -> CloudflareConfig:
    """Create a CloudFlare configuration without zone_id."""
    return CloudflareConfig(
        api_token="test-token",
        zone_id=None,
    )


@pytest.fixture
def client(cloudflare_config: CloudflareConfig) -> CloudflareClient:
    """Create a CloudFlare client for testing."""
    return CloudflareClient(cloudflare_config, domain="ts.example.com")


@pytest.fixture
def client_no_zone(cloudflare_config_no_zone: CloudflareConfig) -> CloudflareClient:
    """Create a CloudFlare client without zone_id for testing."""
    return CloudflareClient(cloudflare_config_no_zone, domain="ts.example.com")


class TestCloudflareError:
    """Tests for CloudflareError."""

    def test_error_with_default_exit_code(self) -> None:
        """Test error with default exit code."""
        error = CloudflareError("Test error")
        assert str(error) == "Test error"
        assert error.exit_code == ExitCode.GENERAL_ERROR

    def test_error_with_custom_exit_code(self) -> None:
        """Test error with custom exit code."""
        error = CloudflareError("Auth failed", ExitCode.AUTH_ERROR)
        assert error.exit_code == ExitCode.AUTH_ERROR


class TestCloudflareClient:
    """Tests for CloudflareClient."""

    def test_init(self, client: CloudflareClient) -> None:
        """Test client initialization."""
        assert client.domain == "ts.example.com"
        assert client.zone_id == "test-zone-id"
        assert "Authorization" in client.session.headers

    def test_init_sets_bearer_token(self, client: CloudflareClient) -> None:
        """Test that initialization sets Bearer token header."""
        assert client.session.headers["Authorization"] == "Bearer test-token"

    def test_ensure_zone_id_already_set(self, client: CloudflareClient) -> None:
        """Test _ensure_zone_id when zone_id is already set."""
        result = client._ensure_zone_id()
        assert result == "test-zone-id"

    def test_ensure_zone_id_auto_detect(self, client_no_zone: CloudflareClient) -> None:
        """Test _ensure_zone_id auto-detection."""
        with patch.object(client_no_zone.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {
                "success": True,
                "result": [
                    {"id": "zone-123", "name": "example.com"},
                    {"id": "zone-456", "name": "other.com"},
                ],
            }
            mock_request.return_value = mock_response

            result = client_no_zone._ensure_zone_id()

            assert result == "zone-123"
            assert client_no_zone.zone_id == "zone-123"

    def test_ensure_zone_id_no_match(self, client_no_zone: CloudflareClient) -> None:
        """Test _ensure_zone_id when no zone matches."""
        with patch.object(client_no_zone.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {
                "success": True,
                "result": [
                    {"id": "zone-456", "name": "other.com"},
                ],
            }
            mock_request.return_value = mock_response

            with pytest.raises(CloudflareError) as exc_info:
                client_no_zone._ensure_zone_id()

            assert exc_info.value.exit_code == ExitCode.CONFIG_ERROR
            assert "could not find" in str(exc_info.value).lower()

    def test_ensure_zone_id_rejects_suffix_without_dot(
        self, cloudflare_config_no_zone: CloudflareConfig
    ) -> None:
        """Test that zone matching requires proper subdomain (dot separator).

        e.g., 'notexample.com' should NOT match zone 'example.com'
        """
        # Create client with domain that shares suffix but isn't a subdomain
        client = CloudflareClient(cloudflare_config_no_zone, domain="notexample.com")

        with patch.object(client.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {
                "success": True,
                "result": [
                    {"id": "zone-123", "name": "example.com"},
                ],
            }
            mock_request.return_value = mock_response

            with pytest.raises(CloudflareError) as exc_info:
                client._ensure_zone_id()

            assert exc_info.value.exit_code == ExitCode.CONFIG_ERROR

    def test_request_auth_failure(self, client: CloudflareClient) -> None:
        """Test request with authentication failure."""
        with patch.object(client.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 401
            mock_request.return_value = mock_response

            with pytest.raises(CloudflareError) as exc_info:
                client._request("GET", "/test")

            assert exc_info.value.exit_code == ExitCode.AUTH_ERROR

    def test_request_api_error(self, client: CloudflareClient) -> None:
        """Test request with API error response."""
        with patch.object(client.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {
                "success": False,
                "errors": [{"message": "Invalid request"}],
            }
            mock_request.return_value = mock_response

            with pytest.raises(CloudflareError) as exc_info:
                client._request("GET", "/test")

            assert "Invalid request" in str(exc_info.value)

    def test_request_success(self, client: CloudflareClient) -> None:
        """Test successful request."""
        with patch.object(client.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {
                "success": True,
                "result": {"id": "test-123"},
            }
            mock_request.return_value = mock_response

            result = client._request("GET", "/test")

            assert result["success"] is True
            assert result["result"]["id"] == "test-123"

    def test_get_dns_records_success(self, client: CloudflareClient) -> None:
        """Test successful DNS record retrieval."""
        with patch.object(client, "_request") as mock_request:
            # Return one page of A records, then one page of AAAA records
            mock_request.side_effect = [
                {
                    "success": True,
                    "result": [
                        {
                            "id": "rec1",
                            "name": "server.ts.example.com",
                            "type": "A",
                            "content": "100.64.1.1",
                            "ttl": 300,
                            "proxied": False,
                            "comment": "tscf-sync|2024-01-01|2024-01-01",
                        }
                    ],
                    "result_info": {"total_pages": 1},
                },
                {
                    "success": True,
                    "result": [
                        {
                            "id": "rec2",
                            "name": "server.ts.example.com",
                            "type": "AAAA",
                            "content": "fd7a:115c:a1e0::1",
                            "ttl": 300,
                            "proxied": False,
                            "comment": None,
                        }
                    ],
                    "result_info": {"total_pages": 1},
                },
            ]

            records = client.get_dns_records()

            assert len(records) == 2
            assert records[0].type == "A"
            assert records[0].content == "100.64.1.1"
            assert records[1].type == "AAAA"

    def test_get_dns_records_pagination(self, client: CloudflareClient) -> None:
        """Test DNS record retrieval with pagination."""
        with patch.object(client, "_request") as mock_request:
            mock_request.side_effect = [
                # Page 1 of A records
                {
                    "success": True,
                    "result": [
                        {
                            "id": "rec1",
                            "name": "server1.ts.example.com",
                            "type": "A",
                            "content": "100.64.1.1",
                            "ttl": 300,
                            "proxied": False,
                            "comment": None,
                        }
                    ],
                    "result_info": {"total_pages": 2},
                },
                # Page 2 of A records
                {
                    "success": True,
                    "result": [
                        {
                            "id": "rec2",
                            "name": "server2.ts.example.com",
                            "type": "A",
                            "content": "100.64.1.2",
                            "ttl": 300,
                            "proxied": False,
                            "comment": None,
                        }
                    ],
                    "result_info": {"total_pages": 2},
                },
                # AAAA records (empty)
                {
                    "success": True,
                    "result": [],
                    "result_info": {"total_pages": 1},
                },
            ]

            records = client.get_dns_records()

            assert len(records) == 2
            assert records[0].name == "server1.ts.example.com"
            assert records[1].name == "server2.ts.example.com"

    def test_create_record(self, client: CloudflareClient) -> None:
        """Test creating a DNS record."""
        with patch.object(client, "_request") as mock_request:
            mock_request.return_value = {
                "success": True,
                "result": {
                    "id": "new-rec-id",
                    "name": "server.ts.example.com",
                    "type": "A",
                    "content": "100.64.1.1",
                    "ttl": 300,
                    "proxied": False,
                    "comment": "tscf-sync",
                },
            }

            record = client.create_record(
                name="server.ts.example.com",
                record_type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment="tscf-sync",
            )

            assert record.id == "new-rec-id"
            assert record.name == "server.ts.example.com"
            mock_request.assert_called_once()

    def test_update_record(self, client: CloudflareClient) -> None:
        """Test updating a DNS record."""
        with patch.object(client, "_request") as mock_request:
            mock_request.return_value = {
                "success": True,
                "result": {
                    "id": "rec-123",
                    "name": "server.ts.example.com",
                    "type": "A",
                    "content": "100.64.1.2",
                    "ttl": 300,
                    "proxied": False,
                    "comment": "updated",
                },
            }

            record = client.update_record(
                record_id="rec-123",
                name="server.ts.example.com",
                record_type="A",
                content="100.64.1.2",
                ttl=300,
                proxied=False,
                comment="updated",
            )

            assert record.content == "100.64.1.2"
            mock_request.assert_called_once()
            # Verify it's a PUT request
            call_args = mock_request.call_args
            assert call_args[0][0] == "PUT"

    def test_delete_record(self, client: CloudflareClient) -> None:
        """Test deleting a DNS record."""
        with patch.object(client, "_request") as mock_request:
            mock_request.return_value = {"success": True, "result": {"id": "rec-123"}}

            # delete_record returns None
            client.delete_record("rec-123")

            mock_request.assert_called_once()
            call_args = mock_request.call_args
            assert call_args[0][0] == "DELETE"

    def test_validate_credentials_success(self, client: CloudflareClient) -> None:
        """Test successful credential validation."""
        with patch.object(client, "_request") as mock_request:
            mock_request.return_value = {
                "success": True,
                "result": {"id": "zone-123", "name": "example.com"},
            }

            result = client.validate_credentials()

            assert result is True
