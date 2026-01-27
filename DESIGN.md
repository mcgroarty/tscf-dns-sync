# TailScale to CloudFlare DNS Sync (tscf-dns-sync)

## What

Given a TailScale account, mirror the DNS records from the TailScale account into
a CloudFlare DNS zone. This includes both A (IPv4) and AAAA (IPv6) records,
using TailScale's disambiguated hostnames (e.g., if two devices are named
"server", TailScale provides "server" and "server-1").

## Why

This facilitates accessing TailScale hosts without turning on "Magic DNS," which
may be incompatible with some network configurations. e.g., DNS-over-HTTP
network proxies like Little Snitch.

## Requirements

- Python
- Strict pre-commit checks for all applicable project file types
- Keep requirements file up to date with any python modules required
- Driven by a YAML configuration file that includes:
  - `tailscale.client_id` - TailScale OAuth client ID
  - `tailscale.client_secret` - TailScale OAuth client secret (requires `devices:read` scope)
  - `tailscale.tailnet` - TailScale tailnet name (e.g., "example.com" or org name)
  - `tailscale.api_base_url` - (optional) TailScale API base URL, defaults to `https://api.tailscale.com`
  - `cloudflare.api_token` - CloudFlare API token with DNS edit permissions (requires Zone:Read and DNS:Edit)
  - `cloudflare.zone_id` - (optional) CloudFlare zone ID; if omitted, auto-detected
    from `dns.domain` by selecting the zone with the longest matching suffix
  - `dns.domain` - Base domain for DNS records (e.g., "ts.example.com")
  - `dns.proxied` - (optional) Whether CloudFlare proxy is enabled, defaults to `false`
  - `dns.ttl` - (optional) TTL for DNS records in seconds, defaults to `300`
  - `sync.record_tag` - Tag/comment prefix for records created by this script (e.g., "tscf-dns-sync")
  - `sync.expiration_days` - Number of days after which stale records are removed
  - `sync.dry_run` - (optional) If `true`, report changes without applying them, defaults to `false`
  - `logging.level` - (optional) Log level (DEBUG, INFO, WARNING, ERROR), defaults to `INFO`
  - `logging.format` - (optional) Log output format (text, json), defaults to `text`
- Configuration is validated on startup; malformed YAML or missing mandatory settings result in exit code 2
- API rate limits are handled with exponential backoff and retry
- Runs once per invocation, then exits (suitable for cron or systemd timers)
- Sync process adds any missing A (IPv4) and AAAA (IPv6) records
  - All records created by this script have a comment in the format: `tag|first|last` (e.g., `tscf|2026-01-26|2026-01-26`)
  - `tag` is the configured `sync.record_tag` value
  - `first` is the date the record was first created (YYYY-MM-DD)
  - `last` is the date the record was last seen (YYYY-MM-DD)
- Existing records managed by this script have their `last` date updated if not already current
- If a managed record's IP address changes, the IP is updated without altering the `first` date
- Records managed by this script are removed if `last` date is more than `sync.expiration_days` old
- Before making any changes, the script performs a full conflict scan:
  - Records that do not have this script's tag are never overwritten
  - CNAME records that conflict with intended A/AAAA records are flagged
  - All conflicts are reported, then the script exits with an error if any conflicts exist

## Example Configuration

```yaml
tailscale:
  client_id: "k123abc" # OAuth client ID
  client_secret: "tskey-client-xxx" # OAuth client secret (or use --tailscale-client-secret)
  tailnet: "example.com"
  # api_base_url: "https://api.tailscale.com"  # optional

cloudflare:
  api_token: "cf-xxxx" # or use --cloudflare-api-token CLI option
  # zone_id: "abc123"             # optional, auto-detected from dns.domain

dns:
  domain: "ts.example.com" # records created as <hostname>.ts.example.com
  proxied: false # CloudFlare proxy disabled for Tailscale IPs
  ttl: 300 # 5 minutes

sync:
  record_tag: "tscf-dns-sync" # identifies records managed by this tool
  expiration_days: 30 # remove records not seen for 30 days
  dry_run: false # set to true for preview mode

logging:
  level: "INFO"
  format: "text" # or "json" for structured logging
```

## Command Line Options

```text
tscf-dns-sync [OPTIONS]

Options:
  -c, --config PATH              Path to config file (default: ./config.yaml)
  --tailscale-client-secret KEY  TailScale OAuth client secret (overrides config)
  --cloudflare-api-token KEY     CloudFlare API token (overrides config)
  --dry-run                   Preview changes without applying them
  --flush                     Remove all stale records immediately, ignoring expiration_days
                              (combine with --dry-run to preview deletions)
  --purge                     Delete ALL managed records (combine with --dry-run to preview)
  --list                      List all managed records and exit (requires config file)
  --list-unmanaged            List A/AAAA records NOT managed by this tool and exit
  --validate                  Validate config file and API credentials, then exit
  --verbose, -v               Increase log verbosity (can be repeated)
  --quiet, -q                 Suppress non-error output
  --version                   Show version and exit
  --help                      Show help message and exit
```

## Output Format

### --list Output

The `--list` option displays all records managed by this script, sorted alphabetically by hostname:

```text
Managed DNS Records (tag: tscf-dns-sync)

Hostname                      Type  IP Address          First Seen  Last Seen   Status
────────────────────────────────────────────────────────────────────────────────────────
fileserver.ts.example.com     A     100.64.1.5          2026-01-10  2026-01-26  active
fileserver.ts.example.com     AAAA  fd7a:115c:a1e0::5   2026-01-10  2026-01-26  active
laptop.ts.example.com         A     100.64.1.2          2026-01-15  2026-01-26  active
oldbox.ts.example.com         A     100.64.1.99         2025-12-01  2026-01-14  stale (12 days)
workstation.ts.example.com    A     100.64.1.1          2026-01-01  2026-01-26  active

Total: 5 records (4 active, 1 stale)
```

### --list-unmanaged Output

The `--list-unmanaged` option displays A/AAAA records in the zone that are NOT
managed by this script (i.e., manually created or managed by other tools):

```text
Unmanaged A/AAAA Records in Zone

Hostname                              Type  Content                       Comment
───────────────────────────────────────────────────────────────────────────────────────
k3s-node01.ts.example.com             A     192.168.1.10                  k3s cluster
k3s-node02.ts.example.com             A     192.168.1.11                  k3s cluster
proxy.ts.example.com                  A     10.0.0.1

Total: 3 unmanaged records
```

### Sync Output

During execution, each record change (except last-seen date updates) is printed one per line:

```text
+ A     myhost.ts.example.com -> 100.64.1.1
+ AAAA  myhost.ts.example.com -> fd7a:115c:a1e0::1
~ A     oldhost.ts.example.com -> 100.64.1.2 (IP changed from 100.64.1.3)
- A     removed.ts.example.com (expired)
```

Line prefixes:

- `+` record created
- `~` record updated (IP change)
- `-` record deleted

At the end, records pending expiration are listed with days remaining:

```text
Pending expiration:
  stalehost.ts.example.com  (12 days remaining)
  oldserver.ts.example.com  (3 days remaining)
```

## Exit Codes

| Code | Meaning                                               |
| ---- | ----------------------------------------------------- |
| 0    | Success - sync completed without errors               |
| 1    | General error - unexpected failure                    |
| 2    | Configuration error - invalid or missing config       |
| 3    | Authentication error - invalid API credentials        |
| 4    | Conflict error - unmanaged records conflict with sync |
| 5    | Network error - API communication failure             |

## Future Considerations

The following features are out of scope for the initial implementation but may be added later:

- **Device filtering**: Filter which TailScale devices are synced by:
  - TailScale tags (e.g., only sync devices tagged `tag:server`)
  - Online/offline status
  - OS type
  - User/owner
  - Hostname pattern (glob or regex)
- **Multiple domain targets**: Sync different device subsets to different DNS subdomains
- **Webhook/callback support**: Notify external systems on sync completion
- **Daemon mode**: Run continuously with configurable sync interval
