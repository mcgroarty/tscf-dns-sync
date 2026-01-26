"""Configuration loading and validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from tscf_dns_sync.models import ExitCode


@dataclass
class TailscaleConfig:
    """TailScale API configuration."""

    client_id: str
    client_secret: str
    tailnet: str
    api_base_url: str = "https://api.tailscale.com"


@dataclass
class CloudflareConfig:
    """CloudFlare API configuration."""

    api_token: str
    zone_id: str | None = None


@dataclass
class DnsConfig:
    """DNS record configuration."""

    domain: str
    proxied: bool = False
    ttl: int = 300


@dataclass
class SyncConfig:
    """Sync behavior configuration."""

    record_tag: str
    expiration_days: int
    dry_run: bool = False


@dataclass
class LoggingConfig:
    """Logging configuration."""

    level: str = "INFO"
    format: str = "text"


@dataclass
class Config:
    """Complete application configuration."""

    tailscale: TailscaleConfig
    cloudflare: CloudflareConfig
    dns: DnsConfig
    sync: SyncConfig
    logging: LoggingConfig = field(default_factory=LoggingConfig)


class ConfigError(Exception):
    """Configuration validation error."""

    def __init__(self, message: str, exit_code: ExitCode = ExitCode.CONFIG_ERROR):
        super().__init__(message)
        self.exit_code = exit_code


def _get_required(data: dict[str, Any], key: str, section: str) -> Any:
    """Get a required configuration value."""
    if key not in data:
        raise ConfigError(f"Missing required configuration: {section}.{key}")
    return data[key]


def _get_optional(data: dict[str, Any], key: str, default: Any = None) -> Any:
    """Get an optional configuration value with a default."""
    return data.get(key, default)


def _parse_tailscale(data: dict[str, Any] | None) -> TailscaleConfig:
    """Parse TailScale configuration section."""
    if not data:
        raise ConfigError("Missing required configuration section: tailscale")

    return TailscaleConfig(
        client_id=_get_required(data, "client_id", "tailscale"),
        client_secret=_get_required(data, "client_secret", "tailscale"),
        tailnet=_get_required(data, "tailnet", "tailscale"),
        api_base_url=_get_optional(data, "api_base_url", "https://api.tailscale.com"),
    )


def _parse_cloudflare(data: dict[str, Any] | None) -> CloudflareConfig:
    """Parse CloudFlare configuration section."""
    if not data:
        raise ConfigError("Missing required configuration section: cloudflare")

    return CloudflareConfig(
        api_token=_get_required(data, "api_token", "cloudflare"),
        zone_id=_get_optional(data, "zone_id"),
    )


def _parse_dns(data: dict[str, Any] | None) -> DnsConfig:
    """Parse DNS configuration section."""
    if not data:
        raise ConfigError("Missing required configuration section: dns")

    return DnsConfig(
        domain=_get_required(data, "domain", "dns"),
        proxied=_get_optional(data, "proxied", False),
        ttl=_get_optional(data, "ttl", 300),
    )


def _parse_sync(data: dict[str, Any] | None) -> SyncConfig:
    """Parse sync configuration section."""
    if not data:
        raise ConfigError("Missing required configuration section: sync")

    return SyncConfig(
        record_tag=_get_required(data, "record_tag", "sync"),
        expiration_days=_get_required(data, "expiration_days", "sync"),
        dry_run=_get_optional(data, "dry_run", False),
    )


def _parse_logging(data: dict[str, Any] | None) -> LoggingConfig:
    """Parse logging configuration section."""
    if not data:
        return LoggingConfig()

    level = _get_optional(data, "level", "INFO")
    if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        raise ConfigError(
            f"Invalid logging.level: {level}. "
            "Must be one of: DEBUG, INFO, WARNING, ERROR"
        )

    fmt = _get_optional(data, "format", "text")
    if fmt not in ("text", "json"):
        raise ConfigError(f"Invalid logging.format: {fmt}. Must be one of: text, json")

    return LoggingConfig(level=level, format=fmt)


def load_config(path: Path) -> Config:
    """Load and validate configuration from a YAML file.

    Args:
        path: Path to the configuration file.

    Returns:
        Validated Config object.

    Raises:
        ConfigError: If the configuration is invalid or missing required fields.
    """
    if not path.exists():
        raise ConfigError(f"Configuration file not found: {path}")

    try:
        with open(path) as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise ConfigError(f"Invalid YAML in configuration file: {e}") from e

    if not isinstance(data, dict):
        raise ConfigError("Configuration file must contain a YAML mapping")

    return Config(
        tailscale=_parse_tailscale(data.get("tailscale")),
        cloudflare=_parse_cloudflare(data.get("cloudflare")),
        dns=_parse_dns(data.get("dns")),
        sync=_parse_sync(data.get("sync")),
        logging=_parse_logging(data.get("logging")),
    )


def apply_overrides(
    config: Config,
    *,
    tailscale_client_secret: str | None = None,
    cloudflare_api_token: str | None = None,
    dry_run: bool | None = None,
) -> Config:
    """Apply CLI overrides to configuration.

    Args:
        config: Base configuration.
        tailscale_client_secret: Override for TailScale OAuth client secret.
        cloudflare_api_token: Override for CloudFlare API token.
        dry_run: Override for dry run mode.

    Returns:
        New Config with overrides applied.
    """
    tailscale = TailscaleConfig(
        client_id=config.tailscale.client_id,
        client_secret=tailscale_client_secret or config.tailscale.client_secret,
        tailnet=config.tailscale.tailnet,
        api_base_url=config.tailscale.api_base_url,
    )

    cloudflare = CloudflareConfig(
        api_token=cloudflare_api_token or config.cloudflare.api_token,
        zone_id=config.cloudflare.zone_id,
    )

    sync = SyncConfig(
        record_tag=config.sync.record_tag,
        expiration_days=config.sync.expiration_days,
        dry_run=dry_run if dry_run is not None else config.sync.dry_run,
    )

    return Config(
        tailscale=tailscale,
        cloudflare=cloudflare,
        dns=config.dns,
        sync=sync,
        logging=config.logging,
    )
