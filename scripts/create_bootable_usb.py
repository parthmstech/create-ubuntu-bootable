#!/usr/bin/env python3
"""Plan or execute a guarded multi-ISO Ventoy USB build on macOS."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from usb_safety import DiskIdentity, SafetyError, inspect_disk


MINIMUM_FREE_OVERHEAD = 256 * 1024 * 1024


def resolve_isos(values: list[str], disk: DiskIdentity) -> list[Path]:
    if not values:
        raise SafetyError("at least one --iso is required")
    resolved = []
    basenames = set()
    total = 0
    for value in values:
        path = Path(value).expanduser().resolve(strict=True)
        if not path.is_file() or path.suffix.lower() != ".iso":
            raise SafetyError(f"not an ISO file: {path}")
        if path.name in basenames:
            raise SafetyError(f"duplicate ISO basename: {path.name}")
        basenames.add(path.name)
        total += path.stat().st_size
        resolved.append(path)
    usable = disk.size - 33 * 1024 * 1024
    if total + MINIMUM_FREE_OVERHEAD > usable:
        raise SafetyError(
            f"ISO files need {total} bytes plus safety overhead, but the USB has "
            f"only {usable} usable bytes"
        )
    return resolved


def print_plan(disk: DiskIdentity, isos: list[Path], execute: bool) -> None:
    print("Bootable USB plan")
    print(f"  mode:       {'EXECUTE (destructive)' if execute else 'DRY RUN'}")
    print(f"  target:     {disk.device_node}")
    print(f"  media:      {disk.media_name}")
    print(f"  size:       {disk.size} bytes")
    print(f"  transport:  {disk.bus_protocol}, external/removable/physical")
    print("  layout:     MBR + active BIOS partition + x86-64 EFI partition")
    print("  ISO files:")
    for iso in isos:
        print(f"    - {iso} ({iso.stat().st_size} bytes)")
    if not execute:
        print("\nDry run only: no image was built and no disk was opened for writing.")


def safe_remove_workdir(path: Path) -> None:
    private_tmp = Path("/private/tmp").resolve()
    resolved = path.resolve()
    if resolved.parent != private_tmp or not resolved.name.startswith(
        "ubunut-bootable-run."
    ):
        raise SafetyError(f"refusing to clean unexpected work directory: {resolved}")
    shutil.rmtree(resolved)


def execute(disk: DiskIdentity, isos: list[Path], keep_work: bool) -> None:
    script_dir = Path(__file__).resolve().parent
    workspace = Path(
        tempfile.mkdtemp(prefix="ubunut-bootable-run.", dir="/private/tmp")
    )
    image = workspace / "ventoy-usb.raw"
    succeeded = False
    try:
        build_command = [
            str(script_dir / "build_ventoy_image.sh"),
            "--size",
            str(disk.size),
            "--output",
            str(image),
        ]
        for iso in isos:
            build_command.extend(["--iso", str(iso)])
        subprocess.run(build_command, check=True)

        writer_command = [
            sys.executable,
            str(script_dir / "write_image.py"),
            "--disk",
            disk.device_node,
            "--image",
            str(image),
            "--expected-media-name",
            disk.media_name,
            "--expected-size",
            str(disk.size),
            "--expected-device-tree-path",
            disk.device_tree_path,
        ]
        subprocess.run(writer_command, check=True)
        succeeded = True
    finally:
        if keep_work:
            print(f"Build workspace retained: {workspace}")
        else:
            safe_remove_workdir(workspace)
            if not succeeded:
                print("Temporary build workspace removed after failure.", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk", required=True, help="whole cooked device, e.g. /dev/disk4")
    parser.add_argument(
        "--iso", action="append", default=[], metavar="FILE", help="repeat for each ISO"
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="build, confirm, erase, write, verify, and eject the selected USB",
    )
    parser.add_argument(
        "--keep-work",
        action="store_true",
        help="retain the temporary raw image and build files",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    disk = inspect_disk(args.disk)
    isos = resolve_isos(args.iso, disk)
    print_plan(disk, isos, args.execute)
    if args.execute:
        execute(disk, isos, args.keep_work)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nInterrupted. If writing had started, the USB may be incomplete.", file=sys.stderr)
        raise SystemExit(130)
    except (SafetyError, OSError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
