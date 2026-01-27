"""Data models for tscf-dns-sync."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import IntEnum
from typing import Literal


class ExitCode(IntEnum):
    """Exit codes for the application."""

    SUCCESS = 0
    GENERAL_ERROR = 1
    CONFIG_ERROR = 2
    AUTH_ERROR = 3
    CONFLICT_ERROR = 4
    NETWORK_ERROR = 5


RecordType = Literal["A", "AAAA"]


@dataclass
class TailscaleDevice:
    """A device from the TailScale API."""

    hostname: str
    ipv4_addresses: list[str]
    ipv6_addresses: list[str]

    @property
    def has_addresses(self) -> bool:
        """Check if the device has any IP addresses."""
        return bool(self.ipv4_addresses or self.ipv6_addresses)


@dataclass
class DnsRecord:
    """A DNS record from CloudFlare."""

    id: str
    name: str
    type: str  # A, AAAA, CNAME, etc.
    content: str  # IP address
    ttl: int
    proxied: bool
    comment: str | None = None

    @property
    def is_managed(self) -> bool:
        """Check if this record is managed by tscf-dns-sync."""
        return self.comment is not None and "|" in self.comment


@dataclass
class ManagedRecord:
    """A DNS record managed by this script with parsed metadata."""

    record: DnsRecord
    tag: str
    first_seen: date
    last_seen: date

    @classmethod
    def from_dns_record(cls, record: DnsRecord) -> ManagedRecord | None:
        """Parse a managed record from a DNS record.

        Returns None if the record is not managed by this script.
        """
        if not record.comment:
            return None

        parts = record.comment.split("|")
        if len(parts) != 3:
            return None

        try:
            tag = parts[0]
            first_seen = date.fromisoformat(parts[1])
            last_seen = date.fromisoformat(parts[2])
        except ValueError:
            return None

        return cls(
            record=record,
            tag=tag,
            first_seen=first_seen,
            last_seen=last_seen,
        )

    def format_comment(self) -> str:
        """Format the comment for this record."""
        return f"{self.tag}|{self.first_seen.isoformat()}|{self.last_seen.isoformat()}"


@dataclass
class RecordChange:
    """Represents a change to a DNS record."""

    action: Literal["create", "update", "delete"]
    record_type: str  # A, AAAA
    hostname: str
    new_ip: str | None = None
    old_ip: str | None = None
    reason: str | None = None

    def format(self) -> str:
        """Format the change for display."""
        prefix = {"create": "+", "update": "~", "delete": "-"}[self.action]
        type_str = f"{self.record_type:<5}"

        if self.action == "create":
            return f"{prefix} {type_str} {self.hostname} -> {self.new_ip}"
        elif self.action == "update":
            return (
                f"{prefix} {type_str} {self.hostname} -> {self.new_ip} "
                f"(IP changed from {self.old_ip})"
            )
        else:  # delete
            reason = f" ({self.reason})" if self.reason else ""
            return f"{prefix} {type_str} {self.hostname}{reason}"


@dataclass
class Conflict:
    """Represents a conflict preventing sync."""

    hostname: str
    record_type: str
    message: str

    def format(self) -> str:
        """Format the conflict for display."""
        return f"  {self.hostname} ({self.record_type}): {self.message}"


@dataclass
class PendingExpiration:
    """A record pending expiration."""

    hostname: str
    days_remaining: int

    def format(self) -> str:
        """Format for display."""
        return f"  {self.hostname}  ({self.days_remaining} days remaining)"


@dataclass
class SyncResult:
    """Result of a sync operation."""

    changes: list[RecordChange]
    pending_expirations: list[PendingExpiration]
    conflicts: list[Conflict]

    @property
    def has_conflicts(self) -> bool:
        """Check if there are any conflicts."""
        return bool(self.conflicts)

    @property
    def has_changes(self) -> bool:
        """Check if there are any changes."""
        return bool(self.changes)
