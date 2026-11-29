#!/usr/bin/env python3
"""Check the lab workspace the live tests read, and write scratch/seed.json.

The live tests read the SeedAuth_CL table (placeholder sign-in rows, seeded through the lab's data collection
rule by the Microsoft Sentinel connector's `make seed`). This script does not ingest anything. It:

- checks that the table has the seed rows (exit 1 with a hint to run microsoft-sentinel-v2 `make seed` if not),
- writes scratch/seed.json (gitignored) with the ARM path of the workspace and the connector configuration
  name, which the live.yaml placeholders read.

Environment (an envrun file or the shell; no value is stored in this repository):
    LA_SUBSCRIPTION_ID, LA_RESOURCE_GROUP, LA_WORKSPACE_NAME   the workspace
    LA_CONFIG_NAME                                            the box configuration that points at it

Usage:  python3 tools/seed_log_analytics.py      (make seed)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SEED = REPO / "scratch" / "seed.json"
SEED_HOST = "seed-host.example.com"
SEED_ROWS = 20


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"seed_log_analytics: set {name} (see the header of tools/seed_log_analytics.py)")
    return value


def _az(*args: str) -> str:
    proc = subprocess.run(["az", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        sys.exit("seed_log_analytics: az failed: " + proc.stderr.strip()[-300:])
    return proc.stdout.strip()


def main() -> int:
    sub = _env("LA_SUBSCRIPTION_ID")
    rg = _env("LA_RESOURCE_GROUP")
    ws = _env("LA_WORKSPACE_NAME")
    config = _env("LA_CONFIG_NAME")
    customer = _az("monitor", "log-analytics", "workspace", "show", "-g", rg, "-n", ws,
                   "--query", "customerId", "-o", "tsv")
    count = _az("monitor", "log-analytics", "query", "-w", customer,
                "--analytics-query", f"SeedAuth_CL | where Host == '{SEED_HOST}' | count",
                "--query", "[0].Count", "-o", "tsv")
    if int(count or 0) < SEED_ROWS:
        sys.exit("seed_log_analytics: SeedAuth_CL has no seed rows; run `make seed` in microsoft-sentinel-v2 first")
    path = f"/subscriptions/{sub}/resourceGroups/{rg}/providers/Microsoft.OperationalInsights/workspaces/{ws}"
    seed = json.loads(SEED.read_text(encoding="utf-8")) if SEED.is_file() else {}
    seed.update({"la_workspace_path": path, "la_config": config})
    SEED.parent.mkdir(parents=True, exist_ok=True)
    SEED.write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
    print(f"seed_log_analytics: SeedAuth_CL has {count} seed rows; wrote la_workspace_path and la_config to {SEED}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
