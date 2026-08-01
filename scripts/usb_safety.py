#!/usr/bin/env python3
"""Shared, side-effect-free disk identity and safety checks."""

from __future__ import annotations

import json
import plistlib
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


class SafetyError(RuntimeError):
    """Raised when a requested disk is not an unambiguously safe USB target."""


DISK_PATH_RE = re.compile(r"^/dev/(disk([0-9]+))$")


@dataclass(frozen=True)
class DiskIdentity:
    identifier: str
    device_node: str
    raw_device_node: str
    media_name: str
    size: int
    bus_protocol: str
    device_tree_path: str

    @property
    def fingerprint(self) -> tuple[str, str, int, str, str]:
        return (
            self.identifier,
            self.media_name,
            self.size,
            self.bus_protocol,
            self.device_tree_path,
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)


def normalize_disk_path(value: str) -> tuple[str, str]:
    """Return (/dev/diskN, diskN), rejecting slices and raw aliases."""
    match = DISK_PATH_RE.fullmatch(value)
    if not match:
        raise SafetyError(
            "target must be a whole cooked device such as /dev/disk4; "
            "partitions and /dev/rdisk aliases are rejected"
        )
    return value, match.group(1)


def run_plist(command: Sequence[str]) -> Mapping[str, Any]:
    completed = subprocess.run(
        list(command),
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        value = plistlib.loads(completed.stdout)
    except Exception as exc:  # pragma: no cover - defensive around macOS output
        raise SafetyError(f"could not parse plist output from {' '.join(command)}") from exc
    if not isinstance(value, dict):
        raise SafetyError(f"unexpected plist output from {' '.join(command)}")
    return value


def internal_physical_disks() -> set[str]:
    listing = run_plist(["diskutil", "list", "-plist", "internal", "physical"])
    return {str(item) for item in listing.get("WholeDisks", [])}


def system_root_physical_disks() -> set[str]:
    """Resolve physical whole disks backing the currently booted root volume."""
    root = run_plist(["diskutil", "info", "-plist", "/"])
    stores = []
    for item in root.get("APFSPhysicalStores", []):
        if isinstance(item, dict) and item.get("APFSPhysicalStore"):
            stores.append(str(item["APFSPhysicalStore"]))
    if not stores and root.get("ParentWholeDisk"):
        stores.append(str(root["ParentWholeDisk"]))
    if not stores:
        raise SafetyError("could not identify the physical disk backing macOS root")

    physical = set()
    for store in stores:
        record = run_plist(["diskutil", "info", "-plist", f"/dev/{store}"])
        whole = str(record.get("ParentWholeDisk") or record.get("DeviceIdentifier") or "")
        if not whole:
            raise SafetyError(f"could not resolve root physical store {store}")
        physical.add(whole)
    return physical


def external_physical_disks() -> list[str]:
    listing = run_plist(["diskutil", "list", "-plist", "external", "physical"])
    return [str(item) for item in listing.get("WholeDisks", [])]


def validate_disk_record(
    record: Mapping[str, Any],
    requested_identifier: str,
    internal_disks: Iterable[str],
) -> DiskIdentity:
    """Validate a diskutil info record and return its immutable identity."""
    identifier = str(record.get("DeviceIdentifier", ""))
    if identifier != requested_identifier:
        raise SafetyError(
            f"device identity changed: requested {requested_identifier}, got {identifier or 'nothing'}"
        )
    if identifier in set(internal_disks):
        raise SafetyError(f"refusing protected internal/system physical disk {identifier}")
    if record.get("WholeDisk") is not True:
        raise SafetyError("refusing a partition or non-whole-disk target")
    if record.get("Internal") is not False:
        raise SafetyError("refusing a device not explicitly marked external")
    if record.get("Removable") is not True:
        raise SafetyError("refusing a device not explicitly marked removable")
    if record.get("VirtualOrPhysical") != "Physical":
        raise SafetyError("refusing a virtual disk")
    if record.get("BusProtocol") != "USB":
        raise SafetyError("refusing a non-USB device")
    if record.get("Writable") is not True or record.get("WritableMedia") is not True:
        raise SafetyError("refusing a read-only device")

    size = record.get("TotalSize")
    if not isinstance(size, int) or isinstance(size, bool) or size < 4 * 1024**3:
        raise SafetyError("refusing a device smaller than 4 GiB or with an invalid size")

    media_name = str(record.get("MediaName", "")).strip()
    tree_path = str(record.get("DeviceTreePath", "")).strip()
    if not media_name:
        raise SafetyError("device has no media name")
    if not tree_path:
        raise SafetyError("device has no stable device-tree path")

    return DiskIdentity(
        identifier=identifier,
        device_node=f"/dev/{identifier}",
        raw_device_node=f"/dev/r{identifier}",
        media_name=media_name,
        size=size,
        bus_protocol="USB",
        device_tree_path=tree_path,
    )


def inspect_disk(path: str) -> DiskIdentity:
    device_node, identifier = normalize_disk_path(path)
    record = run_plist(["diskutil", "info", "-plist", device_node])
    protected = internal_physical_disks() | system_root_physical_disks()
    return validate_disk_record(record, identifier, protected)


def require_same_identity(before: DiskIdentity, after: DiskIdentity) -> None:
    if before.fingerprint != after.fingerprint:
        raise SafetyError(
            "USB identity changed after confirmation; refusing to write\n"
            f"before: {before.to_json()}\n"
            f"after:  {after.to_json()}"
        )


def validate_image(image: Path, disk: DiskIdentity) -> None:
    if not image.is_file():
        raise SafetyError(f"image does not exist or is not a regular file: {image}")
    image_size = image.stat().st_size
    if image_size != disk.size:
        raise SafetyError(
            f"image/device size mismatch: image={image_size} bytes, device={disk.size} bytes"
        )


def confirmation_token(disk: DiskIdentity) -> str:
    return f"ERASE {disk.identifier} {disk.size}"
