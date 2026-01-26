#!/usr/bin/env python3
"""TailScale to CloudFlare DNS sync tool."""

import sys
from pathlib import Path

# Add the script's directory to the path so we can find the tscf_dns_sync package
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tscf_dns_sync.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
