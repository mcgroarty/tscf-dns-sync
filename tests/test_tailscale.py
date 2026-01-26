"""Tests for TailScale API client."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import requests

from tscf_dns_sync.config import TailscaleConfig
from tscf_dns_sync.models import ExitCode
from tscf_dns_sync.tailscale import TailscaleClient, TailscaleError


@pytest.fixture
def tailscale_config() -> TailscaleConfig:
    """Create a test TailScale configuration."""
    return TailscaleConfig(
        client_id="test-client-id",
        client_secret="test-client-secret",
        tailnet="test.example.com",
    )


@pytest.fixture
def client(tailscale_config: TailscaleConfig) -> TailscaleClient:
    """Create a TailScale client for testing."""
    return TailscaleClient(tailscale_config)


class TestTailscaleError:
    """Tests for TailscaleError."""

    def test_error_with_default_exit_code(self) -> None:
        """Test error with default exit code."""
        error = TailscaleError("Test error")
        assert str(error) == "Test error"
        assert error.exit_code == ExitCode.GENERAL_ERROR

    def test_error_with_custom_exit_code(self) -> None:
        """Test error with custom exit code."""
        error = TailscaleError("Auth failed", ExitCode.AUTH_ERROR)
        assert error.exit_code == ExitCode.AUTH_ERROR


class TestTailscaleClient:
    """Tests for TailscaleClient."""

    def test_init(self, client: TailscaleClient) -> None:
        """Test client initialization."""
        assert client.config.client_id == "test-client-id"
        assert client.config.tailnet == "test.example.com"
        assert client._access_token is None

    @patch("tscf_dns_sync.tailscale.requests.post")
    def test_get_access_token_success(
        self, mock_post: MagicMock, client: TailscaleClient
    ) -> None:
        """Test successful token exchange."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"access_token": "test-token-123"}
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        token = client._get_access_token()

        assert token == "test-token-123"
        assert client._access_token == "test-token-123"
        mock_post.assert_called_once()

    @patch("tscf_dns_sync.tailscale.requests.post")
    def test_get_access_token_cached(
        self, mock_post: MagicMock, client: TailscaleClient
    ) -> None:
        """Test that token is cached."""
        client._access_token = "cached-token"

        token = client._get_access_token()

        assert token == "cached-token"
        mock_post.assert_not_called()

    @patch("tscf_dns_sync.tailscale.requests.post")
    def test_get_access_token_auth_failure(
        self, mock_post: MagicMock, client: TailscaleClient
    ) -> None:
        """Test token exchange with invalid credentials."""
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_post.return_value = mock_response

        with pytest.raises(TailscaleError) as exc_info:
            client._get_access_token()

        assert exc_info.value.exit_code == ExitCode.AUTH_ERROR
        assert "authentication failed" in str(exc_info.value).lower()

    @patch("tscf_dns_sync.tailscale.requests.post")
    def test_get_access_token_missing_token(
        self, mock_post: MagicMock, client: TailscaleClient
    ) -> None:
        """Test token exchange with missing access_token in response."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {}  # Missing access_token
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        with pytest.raises(TailscaleError) as exc_info:
            client._get_access_token()

        assert exc_info.value.exit_code == ExitCode.AUTH_ERROR
        assert "missing" in str(exc_info.value).lower()

    @patch("tscf_dns_sync.tailscale.requests.post")
    def test_get_access_token_network_error(
        self, mock_post: MagicMock, client: TailscaleClient
    ) -> None:
        """Test token exchange with network error."""
        mock_post.side_effect = requests.exceptions.ConnectionError("Connection failed")

        with pytest.raises(TailscaleError) as exc_info:
            client._get_access_token()

        assert exc_info.value.exit_code == ExitCode.AUTH_ERROR

    @patch.object(TailscaleClient, "_get_access_token")
    def test_get_devices_success(
        self, mock_token: MagicMock, client: TailscaleClient
    ) -> None:
        """Test successful device retrieval."""
        mock_token.return_value = "test-token"

        with patch.object(client.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {
                "devices": [
                    {
                        "hostname": "server1",
                        "addresses": ["100.64.1.1", "fd7a:115c:a1e0::1"],
                    },
                    {
                        "hostname": "laptop",
                        "addresses": ["100.64.1.2"],
                    },
                    {
                        "hostname": "",  # Empty hostname should be skipped
                        "addresses": ["100.64.1.3"],
                    },
                ]
            }
            mock_request.return_value = mock_response

            devices = client.get_devices()

            assert len(devices) == 2
            assert devices[0].hostname == "server1"
            assert devices[0].ipv4_addresses == ["100.64.1.1"]
            assert devices[0].ipv6_addresses == ["fd7a:115c:a1e0::1"]
            assert devices[1].hostname == "laptop"
            assert devices[1].ipv4_addresses == ["100.64.1.2"]
            assert devices[1].ipv6_addresses == []

    @patch.object(TailscaleClient, "_get_access_token")
    def test_get_devices_empty(
        self, mock_token: MagicMock, client: TailscaleClient
    ) -> None:
        """Test device retrieval with no devices."""
        mock_token.return_value = "test-token"

        with patch.object(client.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"devices": []}
            mock_request.return_value = mock_response

            devices = client.get_devices()

            assert devices == []

    @patch.object(TailscaleClient, "_get_access_token")
    def test_validate_credentials_success(
        self, mock_token: MagicMock, client: TailscaleClient
    ) -> None:
        """Test credential validation success."""
        mock_token.return_value = "test-token"

        with patch.object(client.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"devices": []}
            mock_request.return_value = mock_response

            result = client.validate_credentials()

            assert result is True

    @patch.object(TailscaleClient, "_get_access_token")
    def test_request_auth_retry(
        self, mock_token: MagicMock, client: TailscaleClient
    ) -> None:
        """Test that 401 clears token and retries once."""
        mock_token.side_effect = ["initial-token", "refreshed-token"]
        client._access_token = "initial-token"

        with patch.object(client.session, "request") as mock_request:
            # First call returns 401, second succeeds
            mock_401 = MagicMock()
            mock_401.status_code = 401

            mock_success = MagicMock()
            mock_success.status_code = 200
            mock_success.json.return_value = {"data": "test"}

            mock_request.side_effect = [mock_401, mock_success]

            result = client._request("GET", "/test")

            assert result == {"data": "test"}
            assert mock_request.call_count == 2
