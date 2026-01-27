# tscf-dns-sync

[![Lint and Test](https://github.com/mcgroarty/tscf-dns-sync/actions/workflows/ci.yaml/badge.svg)](https://github.com/mcgroarty/tscf-dns-sync/actions/workflows/ci.yaml)

Sync your TailScale devices to CloudFlare DNS.

This tool automatically creates DNS records for all your [TailScale][ts] devices
in [CloudFlare][cf]. Instead of remembering IP addresses or relying on
TailScale's MagicDNS, you get friendly hostnames like `laptop.example.com` or
`server.example.com` that resolve to your TailScale IPs.

[ts]: https://tailscale.com
[cf]: https://cloudflare.com

## Why?

TailScale's built-in MagicDNS is great, but it doesn't work well with
DNS-over-HTTPS proxies or other custom DNS setups. This tool gives you the same
convenience using your own domain in CloudFlare.

## Features

- Creates both IPv4 (A) and IPv6 (AAAA) records for each device
- Automatically detects new devices and IP changes
- Cleans up records for devices that have been removed (after a configurable grace period)
- Tracks when each device was first and last seen
- Dry-run mode to preview changes before applying them
- Works great as a cron job or systemd timer

## Quick Start

### 1. Get your API credentials

**TailScale:** Create an OAuth client at [admin.tailscale.com][ts-oauth] with
`devices:read` scope.

**CloudFlare:** Create an API token at [dash.cloudflare.com][cf-tokens] with
`Zone:Read` and `DNS:Edit` permissions.

[ts-oauth]: https://login.tailscale.com/admin/settings/oauth
[cf-tokens]: https://dash.cloudflare.com/profile/api-tokens

### 2. Create a config file

```yaml
tailscale:
  client_id: "your-oauth-client-id"
  client_secret: "tskey-client-..."
  tailnet: "-" # "-" means auto-detect

cloudflare:
  api_token: "your-cloudflare-api-token"

dns:
  domain: "ts.example.com" # Your devices will be <hostname>.ts.example.com

sync:
  record_tag: "tscf-dns-sync" # Identifies records managed by this tool
  expiration_days: 30 # Remove records for devices not seen in 30 days
```

### 3. Run it

```bash
# Preview what would happen (no changes made)
./tscf-dns-sync.py -c config.yaml --dry-run

# Actually sync the records
./tscf-dns-sync.py -c config.yaml

# List all managed records
./tscf-dns-sync.py -c config.yaml --list
```

## Requirements

- Python 3.10+
- `requests` and `PyYAML` packages

Install dependencies:

```bash
pip install requests pyyaml
```

## Running on a Schedule

For automatic syncing, run it periodically via cron or systemd timer:

```bash
# Example cron entry (every 15 minutes)
*/15 * * * * /path/to/tscf-dns-sync.py -c /path/to/config.yaml -q
```

The `-q` (quiet) flag suppresses output unless there's an error.

## Command Line Options

```text
./tscf-dns-sync.py -c CONFIG [options]

Options:
  -c, --config FILE    Path to config file (required)
  --dry-run            Preview changes without applying them
  --list               Show all managed DNS records
  --list-unmanaged     Show A/AAAA records in the zone NOT managed by this tool
  --purge              Delete ALL managed records (use with --dry-run to preview)
  --flush              Delete stale records immediately (ignore expiration_days)
  --validate           Test API credentials and exit
  -v, --verbose        Show more details (use -vv for debug output)
  -q, --quiet          Only show errors
```

## License

Apache 2.0
