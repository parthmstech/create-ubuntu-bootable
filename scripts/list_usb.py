#!/usr/bin/env python3
"""List external physical disks that pass all destructive-target checks."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

from usb_safety import SafetyError, external_physical_disks, inspect_disk


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit JSON records")
    args = parser.parse_args()

    safe = []
    rejected = []
    for identifier in external_physical_disks():
        try:
            safe.append(inspect_disk(f"/dev/{identifier}"))
        except SafetyError as exc:
            rejected.append((identifier, str(exc)))

    if args.json:
        print(
            json.dumps(
                {
                    "safe": [json.loads(item.to_json()) for item in safe],
                    "rejected": [
                        {"identifier": identifier, "reason": reason}
                        for identifier, reason in rejected
                    ],
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        if safe:
            print("Safe removable USB candidates:")
            for disk in safe:
                print(
                    f"  {disk.device_node:<12} {disk.size:>12} bytes  "
                    f"{disk.media_name}"
                )
        else:
            print("No external physical removable USB disks passed the safety checks.")
        for identifier, reason in rejected:
            print(f"Rejected /dev/{identifier}: {reason}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (SafetyError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
