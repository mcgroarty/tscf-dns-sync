"""DNS sync logic."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import cast

from tscf_dns_sync.cloudflare import CloudflareClient
from tscf_dns_sync.config import Config
from tscf_dns_sync.models import (
    Conflict,
    DnsRecord,
    ManagedRecord,
    PendingExpiration,
    RecordChange,
    RecordType,
    SyncResult,
    TailscaleDevice,
)
from tscf_dns_sync.tailscale import TailscaleClient

logger = logging.getLogger(__name__)


@dataclass
class DesiredRecord:
    """A record we want to create/maintain."""

    hostname: str
    fqdn: str
    record_type: RecordType
    ip: str


class DnsSync:
    """Handles synchronization of TailScale devices to CloudFlare DNS."""

    def __init__(
        self,
        config: Config,
        tailscale: TailscaleClient,
        cloudflare: CloudflareClient,
    ):
        """Initialize the sync handler.

        Args:
            config: Application configuration.
            tailscale: TailScale API client.
            cloudflare: CloudFlare API client.
        """
        self.config = config
        self.tailscale = tailscale
        self.cloudflare = cloudflare
        self.today = date.today()

    def _build_fqdn(self, hostname: str) -> str:
        """Build a fully qualified domain name for a hostname."""
        return f"{hostname}.{self.config.dns.domain}"

    def _get_desired_records(
        self, devices: list[TailscaleDevice]
    ) -> list[DesiredRecord]:
        """Build list of desired DNS records from TailScale devices."""
        desired: list[DesiredRecord] = []

        for device in devices:
            fqdn = self._build_fqdn(device.hostname)

            for ip in device.ipv4_addresses:
                desired.append(
                    DesiredRecord(
                        hostname=device.hostname,
                        fqdn=fqdn,
                        record_type="A",
                        ip=ip,
                    )
                )

            for ip in device.ipv6_addresses:
                desired.append(
                    DesiredRecord(
                        hostname=device.hostname,
                        fqdn=fqdn,
                        record_type="AAAA",
                        ip=ip,
                    )
                )

        return desired

    def _parse_managed_records(
        self, records: list[DnsRecord]
    ) -> tuple[list[ManagedRecord], list[DnsRecord]]:
        """Separate records into managed and unmanaged.

        Returns:
            Tuple of (managed records with our tag, other records).
        """
        managed: list[ManagedRecord] = []
        unmanaged: list[DnsRecord] = []

        for record in records:
            parsed = ManagedRecord.from_dns_record(record)
            if parsed and parsed.tag == self.config.sync.record_tag:
                managed.append(parsed)
            else:
                unmanaged.append(record)

        return managed, unmanaged

    def _detect_conflicts(
        self,
        desired: list[DesiredRecord],
        unmanaged: list[DnsRecord],
    ) -> list[Conflict]:
        """Detect conflicts between desired records and existing unmanaged records."""
        conflicts: list[Conflict] = []

        # Build lookup of unmanaged records by (name, type)
        unmanaged_by_name: dict[str, list[DnsRecord]] = {}
        for record in unmanaged:
            unmanaged_by_name.setdefault(record.name, []).append(record)

        # Check for conflicts
        desired_fqdns = {d.fqdn for d in desired}

        for fqdn in desired_fqdns:
            if fqdn not in unmanaged_by_name:
                continue

            for record in unmanaged_by_name[fqdn]:
                if record.type in ("A", "AAAA"):
                    conflicts.append(
                        Conflict(
                            hostname=fqdn,
                            record_type=record.type,
                            message=f"Unmanaged {record.type} record exists "
                            f"(content: {record.content})",
                        )
                    )
                elif record.type == "CNAME":
                    conflicts.append(
                        Conflict(
                            hostname=fqdn,
                            record_type=record.type,
                            message=f"CNAME record conflicts with desired A/AAAA "
                            f"(target: {record.content})",
                        )
                    )

        return conflicts

    def _calculate_changes(
        self,
        desired: list[DesiredRecord],
        managed: list[ManagedRecord],
        flush: bool = False,
    ) -> tuple[list[RecordChange], list[DnsRecord], list[PendingExpiration]]:
        """Calculate required changes to sync desired state.

        Args:
            desired: Records we want to exist.
            managed: Records currently managed by this script.
            flush: If True, delete stale records immediately.

        Returns:
            Tuple of (changes to make, records to update last-seen only,
                      pending expirations).
        """
        changes: list[RecordChange] = []
        last_seen_updates: list[DnsRecord] = []
        pending_expirations: list[PendingExpiration] = []

        # Build lookup of existing managed records by (name, type, ip)
        managed_by_key: dict[tuple[str, str, str], ManagedRecord] = {}
        for record in managed:
            key = (record.record.name, record.record.type, record.record.content)
            managed_by_key[key] = record

        # Build lookup of existing managed records by (name, type) for IP changes
        managed_by_name_type: dict[tuple[str, str], list[ManagedRecord]] = {}
        for record in managed:
            name_type_key = (record.record.name, record.record.type)
            managed_by_name_type.setdefault(name_type_key, []).append(record)

        # Build set of desired (name, type, ip)
        desired_keys: set[tuple[str, str, str]] = set()
        for d in desired:
            desired_keys.add((d.fqdn, d.record_type, d.ip))

        # Track what we've processed
        processed_managed: set[str] = set()  # record IDs

        # Process desired records
        for d in desired:
            key = (d.fqdn, d.record_type, d.ip)

            if key in managed_by_key:
                # Record exists with same IP - just update last-seen if needed
                record = managed_by_key[key]
                processed_managed.add(record.record.id)
                if record.last_seen != self.today:
                    last_seen_updates.append(record.record)
            else:
                # Check if there's an existing record with different IP
                name_type_key = (d.fqdn, d.record_type)
                existing = managed_by_name_type.get(name_type_key, [])

                if existing:
                    # IP changed - update the record
                    old_record = existing[0]  # Take first if multiple
                    processed_managed.add(old_record.record.id)
                    changes.append(
                        RecordChange(
                            action="update",
                            record_type=d.record_type,
                            hostname=d.fqdn,
                            new_ip=d.ip,
                            old_ip=old_record.record.content,
                        )
                    )
                else:
                    # New record
                    changes.append(
                        RecordChange(
                            action="create",
                            record_type=d.record_type,
                            hostname=d.fqdn,
                            new_ip=d.ip,
                        )
                    )

        # Find stale records (managed but not in desired)
        expiration_threshold = self.today - timedelta(
            days=self.config.sync.expiration_days
        )

        for record in managed:
            if record.record.id in processed_managed:
                continue

            # Record is no longer in TailScale
            if flush or record.last_seen <= expiration_threshold:
                # Delete it
                changes.append(
                    RecordChange(
                        action="delete",
                        record_type=record.record.type,
                        hostname=record.record.name,
                        reason="expired" if not flush else "flushed",
                    )
                )
            else:
                # Pending expiration
                days_remaining = (
                    record.last_seen
                    + timedelta(days=self.config.sync.expiration_days)
                    - self.today
                ).days
                pending_expirations.append(
                    PendingExpiration(
                        hostname=record.record.name,
                        days_remaining=days_remaining,
                    )
                )

        return changes, last_seen_updates, pending_expirations

    def sync(self, flush: bool = False) -> SyncResult:
        """Perform the DNS sync.

        Args:
            flush: If True, delete stale records immediately.

        Returns:
            SyncResult with changes, conflicts, and pending expirations.
        """
        logger.info("Starting DNS sync")

        # Get devices from TailScale
        logger.debug("Fetching devices from TailScale")
        devices = self.tailscale.get_devices()
        logger.info(f"Found {len(devices)} devices in TailScale")

        # Build desired records
        desired = self._get_desired_records(devices)
        logger.debug(f"Built {len(desired)} desired DNS records")

        # Get existing records from CloudFlare
        logger.debug("Fetching DNS records from CloudFlare")
        existing = self.cloudflare.get_dns_records()

        # Parse managed vs unmanaged
        managed, unmanaged = self._parse_managed_records(existing)
        logger.info(
            f"Found {len(existing)} DNS records in zone "
            f"({len(managed)} managed, {len(unmanaged)} unmanaged)"
        )

        # Detect conflicts
        logger.debug("Checking for conflicts")
        conflicts = self._detect_conflicts(desired, unmanaged)

        if conflicts:
            logger.warning(f"Found {len(conflicts)} conflicts")
            return SyncResult(
                changes=[],
                pending_expirations=[],
                conflicts=conflicts,
            )

        # Calculate changes
        changes, last_seen_updates, pending_expirations = self._calculate_changes(
            desired, managed, flush=flush
        )

        logger.info(
            f"Calculated {len(changes)} changes, "
            f"{len(last_seen_updates)} last-seen updates, "
            f"{len(pending_expirations)} pending expirations"
        )

        # Apply changes if not dry run
        if not self.config.sync.dry_run:
            self._apply_changes(changes, last_seen_updates, managed)
        else:
            logger.info("Dry run mode - no changes applied")

        return SyncResult(
            changes=changes,
            pending_expirations=pending_expirations,
            conflicts=[],
        )

    def _apply_changes(
        self,
        changes: list[RecordChange],
        last_seen_updates: list[DnsRecord],
        managed: list[ManagedRecord],
    ) -> None:
        """Apply the calculated changes to CloudFlare."""
        # Build lookup for managed records
        managed_by_id: dict[str, ManagedRecord] = {m.record.id: m for m in managed}

        # Build lookup for records by (name, type) for updates
        managed_by_name_type: dict[tuple[str, str], ManagedRecord] = {}
        for m in managed:
            key = (m.record.name, m.record.type)
            managed_by_name_type[key] = m

        for change in changes:
            if change.action == "create":
                if change.new_ip is None:
                    continue
                comment = (
                    f"{self.config.sync.record_tag}|"
                    f"{self.today.isoformat()}|{self.today.isoformat()}"
                )
                logger.debug(f"Creating record: {change.hostname} {change.record_type}")
                self.cloudflare.create_record(
                    name=change.hostname,
                    record_type=cast(RecordType, change.record_type),
                    content=change.new_ip,
                    ttl=self.config.dns.ttl,
                    proxied=self.config.dns.proxied,
                    comment=comment,
                )

            elif change.action == "update":
                if change.new_ip is None:
                    continue
                key = (change.hostname, change.record_type)
                old = managed_by_name_type.get(key)
                if old and change.new_ip is not None:
                    # Preserve first_seen date
                    comment = (
                        f"{self.config.sync.record_tag}|"
                        f"{old.first_seen.isoformat()}|{self.today.isoformat()}"
                    )
                    logger.debug(
                        f"Updating record: {change.hostname} {change.record_type}"
                    )
                    self.cloudflare.update_record(
                        record_id=old.record.id,
                        name=change.hostname,
                        record_type=change.record_type,
                        content=change.new_ip,
                        ttl=self.config.dns.ttl,
                        proxied=self.config.dns.proxied,
                        comment=comment,
                    )

            elif change.action == "delete":
                key = (change.hostname, change.record_type)
                old = managed_by_name_type.get(key)
                if old:
                    logger.debug(
                        f"Deleting record: {change.hostname} {change.record_type}"
                    )
                    self.cloudflare.delete_record(old.record.id)

        # Update last-seen dates for unchanged records
        for record in last_seen_updates:
            parsed = managed_by_id.get(record.id)
            if parsed:
                comment = (
                    f"{self.config.sync.record_tag}|"
                    f"{parsed.first_seen.isoformat()}|{self.today.isoformat()}"
                )
                logger.debug(f"Updating last-seen: {record.name}")
                self.cloudflare.update_record(
                    record_id=record.id,
                    name=record.name,
                    record_type=record.type,
                    content=record.content,
                    ttl=record.ttl,
                    proxied=record.proxied,
                    comment=comment,
                )

    def list_managed_records(self) -> list[ManagedRecord]:
        """List all records managed by this script.

        Returns:
            List of ManagedRecord objects, sorted by hostname.
        """
        logger.debug("Fetching DNS records from CloudFlare")
        existing = self.cloudflare.get_dns_records()

        managed, _ = self._parse_managed_records(existing)

        result = []
        for record in managed:
            result.append(record)

        # Sort by hostname
        result.sort(key=lambda r: r.record.name)

        return result

    def list_unmanaged_records(self) -> list[DnsRecord]:
        """List all A/AAAA records NOT managed by this script.

        Returns:
            List of DnsRecord objects, sorted by hostname.
        """
        logger.debug("Fetching DNS records from CloudFlare")
        existing = self.cloudflare.get_dns_records()

        _, unmanaged = self._parse_managed_records(existing)

        # Sort by hostname
        unmanaged.sort(key=lambda r: r.name)

        return unmanaged

    def purge_all_records(self) -> list[ManagedRecord]:
        """Purge all records managed by this script.

        This deletes ALL records that have our tag, regardless of status.
        Respects the dry_run configuration setting.

        Returns:
            List of ManagedRecord objects that were (or would be) deleted.
        """
        managed = self.list_managed_records()

        if not managed:
            logger.info("No managed records found to purge")
            return []

        logger.info(f"Found {len(managed)} managed records to purge")

        for record in managed:
            if self.config.sync.dry_run:
                logger.info(
                    f"[DRY RUN] Would delete: {record.record.name} "
                    f"{record.record.type} -> {record.record.content}"
                )
            else:
                logger.info(
                    f"Deleting: {record.record.name} "
                    f"{record.record.type} -> {record.record.content}"
                )
                self.cloudflare.delete_record(record.record.id)

        return managed

    def get_record_status(self, record: ManagedRecord) -> tuple[str, int | None]:
        """Get the status of a managed record.

        Returns:
            Tuple of (status string, days remaining if stale).
        """
        expiration_threshold = self.today - timedelta(
            days=self.config.sync.expiration_days
        )

        if record.last_seen >= self.today - timedelta(days=1):
            return "active", None
        elif record.last_seen > expiration_threshold:
            days_remaining = (
                record.last_seen
                + timedelta(days=self.config.sync.expiration_days)
                - self.today
            ).days
            return f"stale ({days_remaining} days)", days_remaining
        else:
            return "expired", 0
