"""Tests for configuration loading and validation."""

from __future__ import annotations

from pathlib import Path
from textwrap import dedent

import pytest

from tscf_dns_sync.config import ConfigError, load_config


@pytest.fixture
def valid_config_file(tmp_path: Path) -> Path:
    """Create a valid configuration file."""
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        dedent(
            """\
            tailscale:
              client_id: "k1234abc"
              client_secret: "tskey-client-test"
              tailnet: "test.example.com"

            cloudflare:
              api_token: "cf-test-token"

            dns:
              domain: "ts.example.com"

            sync:
              record_tag: "tscf-test"
              expiration_days: 30
            """
        )
    )
    return config_path


@pytest.fixture
def minimal_config_file(tmp_path: Path) -> Path:
    """Create a minimal configuration file."""
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        dedent(
            """\
            tailscale:
              client_id: "k1234abc"
              client_secret: "tskey-client-test"
              tailnet: "test.example.com"

            cloudflare:
              api_token: "cf-test-token"

            dns:
              domain: "ts.example.com"

            sync:
              record_tag: "tscf-test"
              expiration_days: 30
            """
        )
    )
    return config_path


class TestLoadConfig:
    """Tests for load_config function."""

    def test_load_valid_config(self, valid_config_file: Path) -> None:
        """Test loading a valid configuration file."""
        config = load_config(valid_config_file)

        assert config.tailscale.client_id == "k1234abc"
        assert config.tailscale.client_secret == "tskey-client-test"
        assert config.tailscale.tailnet == "test.example.com"
        assert config.tailscale.api_base_url == "https://api.tailscale.com"

        assert config.cloudflare.api_token == "cf-test-token"
        assert config.cloudflare.zone_id is None

        assert config.dns.domain == "ts.example.com"
        assert config.dns.proxied is False
        assert config.dns.ttl == 300

        assert config.sync.record_tag == "tscf-test"
        assert config.sync.expiration_days == 30
        assert config.sync.dry_run is False

        assert config.logging.level == "INFO"
        assert config.logging.format == "text"

    def test_missing_config_file(self, tmp_path: Path) -> None:
        """Test error when config file doesn't exist."""
        with pytest.raises(ConfigError) as exc_info:
            load_config(tmp_path / "nonexistent.yaml")

        assert "not found" in str(exc_info.value)

    def test_invalid_yaml(self, tmp_path: Path) -> None:
        """Test error on invalid YAML."""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("invalid: yaml: content:")

        with pytest.raises(ConfigError) as exc_info:
            load_config(config_path)

        assert "Invalid YAML" in str(exc_info.value)

    def test_missing_required_section(self, tmp_path: Path) -> None:
        """Test error when required section is missing."""
        config_path = tmp_path / "config.yaml"
        config_path.write_text(
            dedent(
                """\
                cloudflare:
                  api_token: "cf-test"
                """
            )
        )

        with pytest.raises(ConfigError) as exc_info:
            load_config(config_path)

        assert "tailscale" in str(exc_info.value).lower()

    def test_missing_required_field(self, tmp_path: Path) -> None:
        """Test error when required field is missing."""
        config_path = tmp_path / "config.yaml"
        config_path.write_text(
            dedent(
                """\
                tailscale:
                  client_id: "k1234abc"
                  tailnet: "test.example.com"

                cloudflare:
                  api_token: "cf-test"

                dns:
                  domain: "ts.example.com"

                sync:
                  record_tag: "test"
                  expiration_days: 30
                """
            )
        )

        with pytest.raises(ConfigError) as exc_info:
            load_config(config_path)

        assert "client_secret" in str(exc_info.value)

    def test_invalid_log_level(self, tmp_path: Path) -> None:
        """Test error on invalid log level."""
        config_path = tmp_path / "config.yaml"
        config_path.write_text(
            dedent(
                """\
                tailscale:
                  client_id: "k1234abc"
                  client_secret: "tskey-client-test"
                  tailnet: "test.example.com"

                cloudflare:
                  api_token: "cf-test"

                dns:
                  domain: "ts.example.com"

                sync:
                  record_tag: "test"
                  expiration_days: 30

                logging:
                  level: "INVALID"
                """
            )
        )

        with pytest.raises(ConfigError) as exc_info:
            load_config(config_path)

        assert "level" in str(exc_info.value).lower()

    def test_optional_values_have_defaults(self, minimal_config_file: Path) -> None:
        """Test that optional values get default values."""
        config = load_config(minimal_config_file)

        # Check defaults
        assert config.dns.proxied is False
        assert config.dns.ttl == 300
        assert config.sync.dry_run is False
        assert config.logging.level == "INFO"
        assert config.logging.format == "text"
