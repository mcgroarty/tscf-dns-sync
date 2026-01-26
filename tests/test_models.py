"""Tests for data models."""

from __future__ import annotations

from datetime import date

from tscf_dns_sync.models import (
    DnsRecord,
    ExitCode,
    ManagedRecord,
    RecordChange,
    TailscaleDevice,
)


class TestExitCode:
    """Tests for ExitCode enum."""

    def test_exit_codes_are_integers(self) -> None:
        """Test that exit codes are integers."""
        assert ExitCode.SUCCESS == 0
        assert ExitCode.GENERAL_ERROR == 1
        assert ExitCode.CONFIG_ERROR == 2
        assert ExitCode.AUTH_ERROR == 3
        assert ExitCode.CONFLICT_ERROR == 4
        assert ExitCode.NETWORK_ERROR == 5


class TestTailscaleDevice:
    """Tests for TailscaleDevice."""

    def test_has_addresses_with_ipv4(self) -> None:
        """Test has_addresses with IPv4 addresses."""
        device = TailscaleDevice(
            hostname="test",
            ipv4_addresses=["100.64.1.1"],
            ipv6_addresses=[],
        )
        assert device.has_addresses is True

    def test_has_addresses_with_ipv6(self) -> None:
        """Test has_addresses with IPv6 addresses."""
        device = TailscaleDevice(
            hostname="test",
            ipv4_addresses=[],
            ipv6_addresses=["fd7a:115c:a1e0::1"],
        )
        assert device.has_addresses is True

    def test_has_addresses_empty(self) -> None:
        """Test has_addresses with no addresses."""
        device = TailscaleDevice(
            hostname="test",
            ipv4_addresses=[],
            ipv6_addresses=[],
        )
        assert device.has_addresses is False


class TestDnsRecord:
    """Tests for DnsRecord."""

    def test_is_managed_with_tag(self) -> None:
        """Test is_managed with a valid tag comment."""
        record = DnsRecord(
            id="123",
            name="test.example.com",
            type="A",
            content="100.64.1.1",
            ttl=300,
            proxied=False,
            comment="tscf|2026-01-01|2026-01-26",
        )
        assert record.is_managed is True

    def test_is_managed_without_comment(self) -> None:
        """Test is_managed without a comment."""
        record = DnsRecord(
            id="123",
            name="test.example.com",
            type="A",
            content="100.64.1.1",
            ttl=300,
            proxied=False,
            comment=None,
        )
        assert record.is_managed is False

    def test_is_managed_with_unrelated_comment(self) -> None:
        """Test is_managed with an unrelated comment."""
        record = DnsRecord(
            id="123",
            name="test.example.com",
            type="A",
            content="100.64.1.1",
            ttl=300,
            proxied=False,
            comment="manual record",
        )
        assert record.is_managed is False


class TestManagedRecord:
    """Tests for ManagedRecord."""

    def test_from_dns_record_valid(self) -> None:
        """Test parsing a valid managed record."""
        record = DnsRecord(
            id="123",
            name="test.example.com",
            type="A",
            content="100.64.1.1",
            ttl=300,
            proxied=False,
            comment="tscf|2026-01-01|2026-01-26",
        )
        managed = ManagedRecord.from_dns_record(record)

        assert managed is not None
        assert managed.tag == "tscf"
        assert managed.first_seen == date(2026, 1, 1)
        assert managed.last_seen == date(2026, 1, 26)

    def test_from_dns_record_no_comment(self) -> None:
        """Test parsing a record without a comment."""
        record = DnsRecord(
            id="123",
            name="test.example.com",
            type="A",
            content="100.64.1.1",
            ttl=300,
            proxied=False,
            comment=None,
        )
        managed = ManagedRecord.from_dns_record(record)

        assert managed is None

    def test_from_dns_record_invalid_format(self) -> None:
        """Test parsing a record with invalid comment format."""
        record = DnsRecord(
            id="123",
            name="test.example.com",
            type="A",
            content="100.64.1.1",
            ttl=300,
            proxied=False,
            comment="not|valid",
        )
        managed = ManagedRecord.from_dns_record(record)

        assert managed is None

    def test_from_dns_record_invalid_date(self) -> None:
        """Test parsing a record with invalid date."""
        record = DnsRecord(
            id="123",
            name="test.example.com",
            type="A",
            content="100.64.1.1",
            ttl=300,
            proxied=False,
            comment="tscf|not-a-date|2026-01-26",
        )
        managed = ManagedRecord.from_dns_record(record)

        assert managed is None

    def test_format_comment(self) -> None:
        """Test formatting a managed record comment."""
        record = DnsRecord(
            id="123",
            name="test.example.com",
            type="A",
            content="100.64.1.1",
            ttl=300,
            proxied=False,
            comment="tscf|2026-01-01|2026-01-26",
        )
        managed = ManagedRecord.from_dns_record(record)

        assert managed is not None
        assert managed.format_comment() == "tscf|2026-01-01|2026-01-26"


class TestRecordChange:
    """Tests for RecordChange."""

    def test_format_create(self) -> None:
        """Test formatting a create change."""
        change = RecordChange(
            action="create",
            record_type="A",
            hostname="test.example.com",
            new_ip="100.64.1.1",
        )
        formatted = change.format()

        assert formatted == "+ A     test.example.com -> 100.64.1.1"

    def test_format_update(self) -> None:
        """Test formatting an update change."""
        change = RecordChange(
            action="update",
            record_type="A",
            hostname="test.example.com",
            new_ip="100.64.1.2",
            old_ip="100.64.1.1",
        )
        formatted = change.format()

        assert "~" in formatted
        assert "100.64.1.2" in formatted
        assert "100.64.1.1" in formatted

    def test_format_delete(self) -> None:
        """Test formatting a delete change."""
        change = RecordChange(
            action="delete",
            record_type="A",
            hostname="test.example.com",
            reason="expired",
        )
        formatted = change.format()

        assert formatted == "- A     test.example.com (expired)"
