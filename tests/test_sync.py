"""Tests for DNS sync logic."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest

from tscf_dns_sync.config import (
    CloudflareConfig,
    Config,
    DnsConfig,
    LoggingConfig,
    SyncConfig,
    TailscaleConfig,
)
from tscf_dns_sync.models import DnsRecord, ManagedRecord, TailscaleDevice
from tscf_dns_sync.sync import DesiredRecord, DnsSync


@pytest.fixture
def mock_config() -> Config:
    """Create a mock configuration."""
    return Config(
        tailscale=TailscaleConfig(
            client_id="test-client-id",
            client_secret="test-client-secret",
            tailnet="test.example.com",
        ),
        cloudflare=CloudflareConfig(
            api_token="test-token",
            zone_id="test-zone-id",
        ),
        dns=DnsConfig(
            domain="ts.example.com",
            proxied=False,
            ttl=300,
        ),
        sync=SyncConfig(
            record_tag="tscf-test",
            expiration_days=30,
            dry_run=False,
        ),
        logging=LoggingConfig(),
    )


@pytest.fixture
def mock_tailscale() -> MagicMock:
    """Create a mock TailScale client."""
    return MagicMock()


@pytest.fixture
def mock_cloudflare() -> MagicMock:
    """Create a mock CloudFlare client."""
    return MagicMock()


@pytest.fixture
def sync(
    mock_config: Config, mock_tailscale: MagicMock, mock_cloudflare: MagicMock
) -> DnsSync:
    """Create a DnsSync instance with mocked dependencies."""
    return DnsSync(mock_config, mock_tailscale, mock_cloudflare)


class TestDnsSync:
    """Tests for DnsSync class."""

    def test_build_fqdn(self, sync: DnsSync) -> None:
        """Test FQDN building."""
        assert sync._build_fqdn("myhost") == "myhost.ts.example.com"
        assert sync._build_fqdn("server-1") == "server-1.ts.example.com"

    def test_get_desired_records_empty(self, sync: DnsSync) -> None:
        """Test with no devices."""
        result = sync._get_desired_records([])
        assert result == []

    def test_get_desired_records_ipv4_only(self, sync: DnsSync) -> None:
        """Test device with only IPv4."""
        devices = [
            TailscaleDevice(
                hostname="server",
                ipv4_addresses=["100.64.1.1"],
                ipv6_addresses=[],
            )
        ]
        result = sync._get_desired_records(devices)

        assert len(result) == 1
        assert result[0].hostname == "server"
        assert result[0].fqdn == "server.ts.example.com"
        assert result[0].record_type == "A"
        assert result[0].ip == "100.64.1.1"

    def test_get_desired_records_both_ip_versions(self, sync: DnsSync) -> None:
        """Test device with both IPv4 and IPv6."""
        devices = [
            TailscaleDevice(
                hostname="server",
                ipv4_addresses=["100.64.1.1"],
                ipv6_addresses=["fd7a:115c:a1e0::1"],
            )
        ]
        result = sync._get_desired_records(devices)

        assert len(result) == 2
        types = {r.record_type for r in result}
        assert types == {"A", "AAAA"}

    def test_get_desired_records_multiple_devices(self, sync: DnsSync) -> None:
        """Test multiple devices."""
        devices = [
            TailscaleDevice(
                hostname="server",
                ipv4_addresses=["100.64.1.1"],
                ipv6_addresses=["fd7a:115c:a1e0::1"],
            ),
            TailscaleDevice(
                hostname="laptop",
                ipv4_addresses=["100.64.1.2"],
                ipv6_addresses=["fd7a:115c:a1e0::2"],
            ),
        ]
        result = sync._get_desired_records(devices)

        assert len(result) == 4
        hostnames = {r.hostname for r in result}
        assert hostnames == {"server", "laptop"}

    def test_parse_managed_records_empty(self, sync: DnsSync) -> None:
        """Test with no records."""
        managed, unmanaged = sync._parse_managed_records([])
        assert managed == []
        assert unmanaged == []

    def test_parse_managed_records_with_tag(self, sync: DnsSync) -> None:
        """Test records with our tag are identified as managed."""
        today = date.today().isoformat()
        records = [
            DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment=f"tscf-test|{today}|{today}",
            )
        ]
        managed, unmanaged = sync._parse_managed_records(records)

        assert len(managed) == 1
        assert len(unmanaged) == 0
        assert managed[0].tag == "tscf-test"

    def test_parse_managed_records_without_tag(self, sync: DnsSync) -> None:
        """Test records without our tag are unmanaged."""
        records = [
            DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment="some other comment",
            )
        ]
        managed, unmanaged = sync._parse_managed_records(records)

        assert len(managed) == 0
        assert len(unmanaged) == 1

    def test_parse_managed_records_different_tag(self, sync: DnsSync) -> None:
        """Test records with different tag are unmanaged."""
        today = date.today().isoformat()
        records = [
            DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment=f"other-tag|{today}|{today}",
            )
        ]
        managed, unmanaged = sync._parse_managed_records(records)

        assert len(managed) == 0
        assert len(unmanaged) == 1

    def test_detect_conflicts_no_conflicts(self, sync: DnsSync) -> None:
        """Test no conflicts when unmanaged records don't overlap."""
        desired = [
            DesiredRecord(
                hostname="server",
                fqdn="server.ts.example.com",
                record_type="A",
                ip="100.64.1.1",
            )
        ]
        unmanaged = [
            DnsRecord(
                id="rec1",
                name="other.ts.example.com",
                type="A",
                content="100.64.1.2",
                ttl=300,
                proxied=False,
                comment=None,
            )
        ]

        conflicts = sync._detect_conflicts(desired, unmanaged)
        assert len(conflicts) == 0

    def test_detect_conflicts_unmanaged_a_record(self, sync: DnsSync) -> None:
        """Test conflict with unmanaged A record."""
        desired = [
            DesiredRecord(
                hostname="server",
                fqdn="server.ts.example.com",
                record_type="A",
                ip="100.64.1.1",
            )
        ]
        unmanaged = [
            DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="192.168.1.1",
                ttl=300,
                proxied=False,
                comment=None,
            )
        ]

        conflicts = sync._detect_conflicts(desired, unmanaged)
        assert len(conflicts) == 1
        assert conflicts[0].hostname == "server.ts.example.com"
        assert conflicts[0].record_type == "A"

    def test_detect_conflicts_cname(self, sync: DnsSync) -> None:
        """Test conflict with CNAME record."""
        desired = [
            DesiredRecord(
                hostname="server",
                fqdn="server.ts.example.com",
                record_type="A",
                ip="100.64.1.1",
            )
        ]
        unmanaged = [
            DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="CNAME",
                content="alias.example.com",
                ttl=300,
                proxied=False,
                comment=None,
            )
        ]

        conflicts = sync._detect_conflicts(desired, unmanaged)
        assert len(conflicts) == 1
        assert "CNAME" in conflicts[0].message


class TestDnsSyncCalculateChanges:
    """Tests for change calculation."""

    def test_calculate_changes_new_record(self, sync: DnsSync) -> None:
        """Test creating a new record."""
        desired = [
            DesiredRecord(
                hostname="server",
                fqdn="server.ts.example.com",
                record_type="A",
                ip="100.64.1.1",
            )
        ]
        managed: list[ManagedRecord] = []

        changes, updates, pending = sync._calculate_changes(desired, managed)

        assert len(changes) == 1
        assert changes[0].action == "create"
        assert changes[0].record_type == "A"
        assert changes[0].hostname == "server.ts.example.com"
        assert changes[0].new_ip == "100.64.1.1"

    def test_calculate_changes_existing_record_same_ip(self, sync: DnsSync) -> None:
        """Test existing record with same IP just updates last-seen."""
        today = date.today()
        desired = [
            DesiredRecord(
                hostname="server",
                fqdn="server.ts.example.com",
                record_type="A",
                ip="100.64.1.1",
            )
        ]
        managed = [
            ManagedRecord(
                record=DnsRecord(
                    id="rec1",
                    name="server.ts.example.com",
                    type="A",
                    content="100.64.1.1",
                    ttl=300,
                    proxied=False,
                    comment=f"tscf-test|{today}|{today}",
                ),
                tag="tscf-test",
                first_seen=today,
                last_seen=today,
            )
        ]

        changes, updates, pending = sync._calculate_changes(desired, managed)

        # No changes needed - record exists with same IP
        assert len(changes) == 0
        assert len(pending) == 0


class TestDnsSyncListManagedRecords:
    """Tests for list_managed_records."""

    def test_list_managed_records(
        self, sync: DnsSync, mock_cloudflare: MagicMock
    ) -> None:
        """Test listing managed records."""
        today = date.today()
        mock_cloudflare.get_dns_records.return_value = [
            DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment=f"tscf-test|{today}|{today}",
            ),
            DnsRecord(
                id="rec2",
                name="other.ts.example.com",
                type="A",
                content="100.64.1.2",
                ttl=300,
                proxied=False,
                comment="unmanaged",
            ),
        ]

        result = sync.list_managed_records()

        assert len(result) == 1
        assert result[0].record.name == "server.ts.example.com"


class TestDnsSyncListUnmanagedRecords:
    """Tests for list_unmanaged_records."""

    def test_list_unmanaged_records(
        self, sync: DnsSync, mock_cloudflare: MagicMock
    ) -> None:
        """Test listing unmanaged records."""
        today = date.today()
        mock_cloudflare.get_dns_records.return_value = [
            DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment=f"tscf-test|{today}|{today}",
            ),
            DnsRecord(
                id="rec2",
                name="manual.ts.example.com",
                type="A",
                content="192.168.1.1",
                ttl=300,
                proxied=False,
                comment="manually created",
            ),
            DnsRecord(
                id="rec3",
                name="another.ts.example.com",
                type="A",
                content="192.168.1.2",
                ttl=300,
                proxied=False,
                comment=None,
            ),
        ]

        result = sync.list_unmanaged_records()

        assert len(result) == 2
        names = {r.name for r in result}
        assert names == {"manual.ts.example.com", "another.ts.example.com"}


class TestDnsSyncGetRecordStatus:
    """Tests for get_record_status."""

    def test_status_active(self, sync: DnsSync) -> None:
        """Test active record status."""
        today = date.today()
        managed = ManagedRecord(
            record=DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment=f"tscf-test|{today}|{today}",
            ),
            tag="tscf-test",
            first_seen=today,
            last_seen=today,
        )

        status, days = sync.get_record_status(managed)
        assert status == "active"
        assert days is None  # No days remaining for active records

    def test_status_stale(self, sync: DnsSync) -> None:
        """Test stale record status."""
        today = date.today()
        old_date = today - timedelta(days=15)
        managed = ManagedRecord(
            record=DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment=f"tscf-test|{old_date}|{old_date}",
            ),
            tag="tscf-test",
            first_seen=old_date,
            last_seen=old_date,
        )

        status, days = sync.get_record_status(managed)
        assert "stale" in status
        assert days == 15

    def test_status_expired(self, sync: DnsSync) -> None:
        """Test expired record status."""
        today = date.today()
        old_date = today - timedelta(days=35)
        managed = ManagedRecord(
            record=DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment=f"tscf-test|{old_date}|{old_date}",
            ),
            tag="tscf-test",
            first_seen=old_date,
            last_seen=old_date,
        )

        status, days = sync.get_record_status(managed)
        assert status == "expired"
        assert days == 0  # Expired records return 0 days remaining


class TestDnsSyncPurgeAllRecords:
    """Tests for purge_all_records."""

    def test_purge_no_records(self, sync: DnsSync, mock_cloudflare: MagicMock) -> None:
        """Test purge with no managed records."""
        mock_cloudflare.get_dns_records.return_value = []

        result = sync.purge_all_records()

        assert result == []
        mock_cloudflare.delete_record.assert_not_called()

    def test_purge_with_records(
        self, sync: DnsSync, mock_cloudflare: MagicMock
    ) -> None:
        """Test purge deletes all managed records."""
        today = date.today()
        mock_cloudflare.get_dns_records.return_value = [
            DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment=f"tscf-test|{today}|{today}",
            ),
            DnsRecord(
                id="rec2",
                name="laptop.ts.example.com",
                type="A",
                content="100.64.1.2",
                ttl=300,
                proxied=False,
                comment=f"tscf-test|{today}|{today}",
            ),
        ]

        result = sync.purge_all_records()

        assert len(result) == 2
        assert mock_cloudflare.delete_record.call_count == 2
        mock_cloudflare.delete_record.assert_any_call("rec1")
        mock_cloudflare.delete_record.assert_any_call("rec2")

    def test_purge_dry_run(
        self, mock_config: Config, mock_tailscale: MagicMock, mock_cloudflare: MagicMock
    ) -> None:
        """Test purge in dry-run mode doesn't delete."""
        # Enable dry run
        mock_config.sync.dry_run = True
        sync = DnsSync(mock_config, mock_tailscale, mock_cloudflare)

        today = date.today()
        mock_cloudflare.get_dns_records.return_value = [
            DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment=f"tscf-test|{today}|{today}",
            ),
        ]

        result = sync.purge_all_records()

        assert len(result) == 1
        mock_cloudflare.delete_record.assert_not_called()

    def test_purge_ignores_unmanaged(
        self, sync: DnsSync, mock_cloudflare: MagicMock
    ) -> None:
        """Test purge only affects records with our tag."""
        today = date.today()
        mock_cloudflare.get_dns_records.return_value = [
            DnsRecord(
                id="rec1",
                name="server.ts.example.com",
                type="A",
                content="100.64.1.1",
                ttl=300,
                proxied=False,
                comment=f"tscf-test|{today}|{today}",  # Managed
            ),
            DnsRecord(
                id="rec2",
                name="manual.ts.example.com",
                type="A",
                content="100.64.1.2",
                ttl=300,
                proxied=False,
                comment="manually created",  # Unmanaged
            ),
        ]

        result = sync.purge_all_records()

        assert len(result) == 1
        mock_cloudflare.delete_record.assert_called_once_with("rec1")
