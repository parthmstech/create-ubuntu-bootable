#!/usr/bin/env python3
"""Validate the legacy-BIOS and EFI partition metadata in a Ventoy image."""

from __future__ import annotations

import argparse
import struct
import sys
from dataclasses import dataclass
from pathlib import Path


class MbrError(RuntimeError):
    pass


@dataclass(frozen=True)
class Partition:
    number: int
    status: int
    type_code: int
    first_lba: int
    sectors: int

    @property
    def last_lba(self) -> int:
        return self.first_lba + self.sectors - 1


def parse_partitions(sector: bytes) -> list[Partition]:
    if len(sector) != 512:
        raise MbrError("could not read a complete 512-byte MBR")
    if sector[510:512] != b"\x55\xaa":
        raise MbrError("missing MBR 0x55AA signature")
    if not any(sector[:446]):
        raise MbrError("MBR boot code is empty")

    partitions = []
    for index in range(4):
        entry = sector[446 + index * 16 : 446 + (index + 1) * 16]
        status = entry[0]
        type_code = entry[4]
        first_lba, sectors = struct.unpack_from("<II", entry, 8)
        if type_code or first_lba or sectors or status:
            partitions.append(
                Partition(index + 1, status, type_code, first_lba, sectors)
            )
    return partitions


def validate_ventoy_mbr(sector: bytes, total_bytes: int) -> list[Partition]:
    if total_bytes <= 0 or total_bytes % 512:
        raise MbrError("image size must be a positive multiple of 512 bytes")
    total_sectors = total_bytes // 512
    partitions = parse_partitions(sector)
    if len(partitions) != 2:
        raise MbrError(f"expected exactly 2 MBR partitions, found {len(partitions)}")
    data, efi = partitions

    if data.number != 1 or data.status != 0x80:
        raise MbrError("partition 1 is not marked active for legacy BIOS boot")
    if data.type_code != 0x07:
        raise MbrError(f"partition 1 has type 0x{data.type_code:02X}, expected 0x07")
    if data.first_lba < 2048 or data.sectors <= 0:
        raise MbrError("partition 1 has an invalid start or length")

    if efi.number != 2 or efi.status != 0x00:
        raise MbrError("partition 2 has an invalid status")
    if efi.type_code != 0xEF:
        raise MbrError(f"partition 2 has type 0x{efi.type_code:02X}, expected 0xEF")
    if efi.sectors != 65536:
        raise MbrError(
            f"EFI partition has {efi.sectors} sectors, expected 65536 (32 MiB)"
        )
    if data.last_lba + 1 != efi.first_lba:
        raise MbrError("partitions are not contiguous")
    if efi.last_lba != total_sectors - 1:
        raise MbrError("EFI partition does not end at the final image sector")
    return partitions


def inspect(path: Path) -> list[Partition]:
    size = path.stat().st_size
    with path.open("rb") as handle:
        sector = handle.read(512)
    return validate_ventoy_mbr(sector, size)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    partitions = inspect(args.image)
    print(f"Valid Ventoy MBR: {args.image} ({args.image.stat().st_size} bytes)")
    for partition in partitions:
        print(
            f"  partition {partition.number}: active=0x{partition.status:02X} "
            f"type=0x{partition.type_code:02X} start={partition.first_lba} "
            f"sectors={partition.sectors}"
        )
    print("  legacy BIOS: active MBR boot partition present")
    print("  UEFI x86-64: EFI system partition present")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (MbrError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
