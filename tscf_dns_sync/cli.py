"""Command-line interface for tscf-dns-sync."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from tscf_dns_sync import __version__
from tscf_dns_sync.cloudflare import CloudflareClient, CloudflareError
from tscf_dns_sync.config import ConfigError, apply_overrides, load_config
from tscf_dns_sync.models import Conflict, ExitCode, SyncResult
from tscf_dns_sync.sync import DnsSync
from tscf_dns_sync.tailscale import TailscaleClient, TailscaleError

logger = logging.getLogger(__name__)


def setup_logging(level: str, format_type: str, verbose: int, quiet: bool) -> None:
    """Configure logging based on settings and CLI flags."""
    # Adjust level based on verbose/quiet flags
    if quiet:
        log_level = logging.ERROR
    elif verbose >= 1:
        log_level = logging.DEBUG
    else:
        log_level = getattr(logging, level.upper(), logging.INFO)

    if format_type == "json":
        import json

        class JsonFormatter(logging.Formatter):
            def format(self, record: logging.LogRecord) -> str:
                return json.dumps(
                    {
                        "timestamp": self.formatTime(record),
                        "level": record.levelname,
                        "message": record.getMessage(),
                        "logger": record.name,
                    }
                )

        formatter: logging.Formatter = JsonFormatter()
    else:
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

    handler = logging.StreamHandler()
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    root_logger.addHandler(handler)

    # Set third-party loggers to WARNING unless very verbose
    if verbose < 2:
        logging.getLogger("urllib3").setLevel(logging.WARNING)
        logging.getLogger("requests").setLevel(logging.WARNING)


def print_list_output(sync: DnsSync) -> None:
    """Print the --list output table."""
    records = sync.list_managed_records()

    if not records:
        print(f"No managed DNS records found (tag: {sync.config.sync.record_tag})")
        return

    print(f"\nManaged DNS Records (tag: {sync.config.sync.record_tag})\n")

    # Header
    header = (
        f"{'Hostname':<35} {'Type':<5} {'IP Address':<20} "
        f"{'First Seen':<12} {'Last Seen':<12} {'Status':<15}"
    )
    print(header)
    print("─" * len(header))

    # Count stats
    active_count = 0
    stale_count = 0

    for managed in records:
        status, days = sync.get_record_status(managed)

        if "stale" in status or status == "expired":
            stale_count += 1
        else:
            active_count += 1

        print(
            f"{managed.record.name:<35} "
            f"{managed.record.type:<5} "
            f"{managed.record.content:<20} "
            f"{managed.first_seen.isoformat():<12} "
            f"{managed.last_seen.isoformat():<12} "
            f"{status:<15}"
        )

    # Summary
    print(
        f"\nTotal: {len(records)} records ({active_count} active, {stale_count} stale)"
    )


def print_list_unmanaged_output(sync: DnsSync) -> None:
    """Print the --list-unmanaged output table."""
    records = sync.list_unmanaged_records()

    if not records:
        print("No unmanaged A/AAAA records found in zone")
        return

    print("\nUnmanaged A/AAAA Records in Zone\n")

    # Header
    header = f"{'Hostname':<40} {'Type':<5} {'Content':<40} {'Comment':<30}"
    print(header)
    print("─" * len(header))

    for record in records:
        comment = record.comment or ""
        if len(comment) > 27:
            comment = comment[:27] + "..."
        print(
            f"{record.name:<40} "
            f"{record.type:<5} "
            f"{record.content:<40} "
            f"{comment:<30}"
        )

    print(f"\nTotal: {len(records)} unmanaged records")


def print_sync_output(result: SyncResult, quiet: bool) -> None:
    """Print sync results."""
    if quiet:
        return

    # Print changes
    for change in result.changes:
        print(change.format())

    # Print pending expirations
    if result.pending_expirations:
        print("\nPending expiration:")
        for pending in sorted(
            result.pending_expirations, key=lambda p: p.days_remaining
        ):
            print(pending.format())


def print_conflicts(conflicts: list[Conflict]) -> None:
    """Print conflict errors."""
    print("\nConflicts detected - cannot sync:\n", file=sys.stderr)
    for conflict in conflicts:
        print(conflict.format(), file=sys.stderr)


def create_parser() -> argparse.ArgumentParser:
    """Create the argument parser."""
    parser = argparse.ArgumentParser(
        prog="tscf-dns-sync",
        description="Sync TailScale devices to CloudFlare DNS",
    )

    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=Path("./config.yaml"),
        help="Path to config file (default: ./config.yaml)",
    )

    parser.add_argument(
        "--tailscale-client-secret",
        dest="tailscale_client_secret",
        help="TailScale OAuth client secret (overrides config)",
    )

    parser.add_argument(
        "--cloudflare-api-token",
        dest="cloudflare_api_token",
        help="CloudFlare API token (overrides config)",
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without applying them",
    )

    parser.add_argument(
        "--flush",
        action="store_true",
        help="Remove all stale records immediately, ignoring expiration_days",
    )

    parser.add_argument(
        "--purge",
        action="store_true",
        help="Delete ALL managed records (identified by tag) and exit",
    )

    parser.add_argument(
        "--list",
        action="store_true",
        dest="list_records",
        help="List all managed records and exit",
    )

    parser.add_argument(
        "--list-unmanaged",
        action="store_true",
        dest="list_unmanaged",
        help="List all unmanaged A/AAAA records in the zone and exit",
    )

    parser.add_argument(
        "--validate",
        action="store_true",
        help="Validate config file and API credentials, then exit",
    )

    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="Increase log verbosity (can be repeated)",
    )

    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress non-error output",
    )

    return parser


def main() -> int:
    """Main entry point."""
    parser = create_parser()
    args = parser.parse_args()

    # Load configuration
    try:
        config = load_config(args.config)
    except ConfigError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return e.exit_code

    # Apply CLI overrides
    config = apply_overrides(
        config,
        tailscale_client_secret=args.tailscale_client_secret,
        cloudflare_api_token=args.cloudflare_api_token,
        dry_run=args.dry_run if args.dry_run else None,
    )

    # Setup logging
    setup_logging(
        config.logging.level,
        config.logging.format,
        args.verbose,
        args.quiet,
    )

    # Create clients
    try:
        tailscale = TailscaleClient(config.tailscale)
        cloudflare = CloudflareClient(config.cloudflare, config.dns.domain)
    except (TailscaleError, CloudflareError) as e:
        logger.error(f"Failed to initialize API client: {e}")
        return e.exit_code

    # Handle --validate
    if args.validate:
        try:
            logger.info("Validating TailScale credentials...")
            tailscale.validate_credentials()
            logger.info("TailScale credentials: OK")

            logger.info("Validating CloudFlare credentials...")
            cloudflare.validate_credentials()
            logger.info("CloudFlare credentials: OK")

            print("Configuration and credentials are valid.")
            return ExitCode.SUCCESS

        except TailscaleError as e:
            logger.error(f"TailScale validation failed: {e}")
            return e.exit_code
        except CloudflareError as e:
            logger.error(f"CloudFlare validation failed: {e}")
            return e.exit_code

    # Create sync handler
    sync = DnsSync(config, tailscale, cloudflare)

    # Handle --list
    if args.list_records:
        try:
            print_list_output(sync)
            return ExitCode.SUCCESS
        except CloudflareError as e:
            logger.error(f"CloudFlare error: {e}")
            return e.exit_code

    # Handle --list-unmanaged
    if args.list_unmanaged:
        try:
            print_list_unmanaged_output(sync)
            return ExitCode.SUCCESS
        except CloudflareError as e:
            logger.error(f"CloudFlare error: {e}")
            return e.exit_code

    # Handle --purge
    if args.purge:
        try:
            purged = sync.purge_all_records()
            if not purged:
                print("No managed records found to purge.")
            elif config.sync.dry_run:
                print(f"\n[DRY RUN] Would delete {len(purged)} records.")
            else:
                print(f"\nDeleted {len(purged)} records.")
            return ExitCode.SUCCESS
        except CloudflareError as e:
            logger.error(f"CloudFlare error: {e}")
            return e.exit_code

    # Perform sync
    try:
        result = sync.sync(flush=args.flush)

        if result.has_conflicts:
            print_conflicts(result.conflicts)
            return ExitCode.CONFLICT_ERROR

        print_sync_output(result, args.quiet)

        if not result.has_changes and not args.quiet:
            logger.info("No changes required")

        return ExitCode.SUCCESS

    except TailscaleError as e:
        logger.error(f"TailScale error: {e}")
        return e.exit_code
    except CloudflareError as e:
        logger.error(f"CloudFlare error: {e}")
        return e.exit_code
    except Exception as e:
        logger.exception(f"Unexpected error: {e}")
        return ExitCode.GENERAL_ERROR


if __name__ == "__main__":
    sys.exit(main())
