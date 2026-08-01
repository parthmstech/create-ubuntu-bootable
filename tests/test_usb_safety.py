from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from usb_safety import (  # noqa: E402
    DiskIdentity,
    SafetyError,
    confirmation_token,
    normalize_disk_path,
    require_same_identity,
    system_root_physical_disks,
    validate_disk_record,
    validate_image,
)


def valid_record() -> dict:
    return {
        "DeviceIdentifier": "disk4",
        "WholeDisk": True,
        "Internal": False,
        "Removable": True,
        "VirtualOrPhysical": "Physical",
        "BusProtocol": "USB",
        "Writable": True,
        "WritableMedia": True,
        "TotalSize": 30_752_636_928,
        "MediaName": "SanDisk 3.2Gen1",
        "DeviceTreePath": "IODeviceTree:/external-usb-test",
    }


class DiskSafetyTests(unittest.TestCase):
    def test_valid_external_usb(self) -> None:
        disk = validate_disk_record(valid_record(), "disk4", {"disk0"})
        self.assertEqual(disk.device_node, "/dev/disk4")
        self.assertEqual(disk.raw_device_node, "/dev/rdisk4")
        self.assertEqual(confirmation_token(disk), "ERASE disk4 30752636928")

    def test_rejects_internal_disk_even_if_other_flags_look_safe(self) -> None:
        with self.assertRaisesRegex(SafetyError, "protected.*physical"):
            validate_disk_record(valid_record(), "disk4", {"disk0", "disk4"})

    def test_rejects_internal_flag(self) -> None:
        record = valid_record()
        record["Internal"] = True
        with self.assertRaisesRegex(SafetyError, "external"):
            validate_disk_record(record, "disk4", {"disk0"})

    def test_rejects_nonremovable_device(self) -> None:
        record = valid_record()
        record["Removable"] = False
        with self.assertRaisesRegex(SafetyError, "removable"):
            validate_disk_record(record, "disk4", {"disk0"})

    def test_rejects_virtual_device(self) -> None:
        record = valid_record()
        record["VirtualOrPhysical"] = "Virtual"
        with self.assertRaisesRegex(SafetyError, "virtual"):
            validate_disk_record(record, "disk4", {"disk0"})

    def test_rejects_non_usb_device(self) -> None:
        record = valid_record()
        record["BusProtocol"] = "PCI"
        with self.assertRaisesRegex(SafetyError, "non-USB"):
            validate_disk_record(record, "disk4", {"disk0"})

    def test_rejects_slice_and_raw_alias(self) -> None:
        for value in ("/dev/disk4s1", "/dev/rdisk4", "disk4", "/dev/disk"):
            with self.subTest(value=value), self.assertRaises(SafetyError):
                normalize_disk_path(value)

    def test_detects_device_replacement(self) -> None:
        before = validate_disk_record(valid_record(), "disk4", {"disk0"})
        record = valid_record()
        record["DeviceTreePath"] = "IODeviceTree:/different-port"
        after = validate_disk_record(record, "disk4", {"disk0"})
        with self.assertRaisesRegex(SafetyError, "identity changed"):
            require_same_identity(before, after)

    @patch("usb_safety.run_plist")
    def test_resolves_mac_root_to_its_physical_whole_disk(self, mocked) -> None:
        mocked.side_effect = [
            {"APFSPhysicalStores": [{"APFSPhysicalStore": "disk7s2"}]},
            {"ParentWholeDisk": "disk7"},
        ]
        self.assertEqual(system_root_physical_disks(), {"disk7"})

    @patch("usb_safety.run_plist", return_value={})
    def test_fails_closed_when_mac_root_cannot_be_resolved(self, mocked) -> None:
        with self.assertRaisesRegex(SafetyError, "backing macOS root"):
            system_root_physical_disks()

    def test_image_must_exactly_match_device_size(self) -> None:
        disk = DiskIdentity(
            identifier="disk4",
            device_node="/dev/disk4",
            raw_device_node="/dev/rdisk4",
            media_name="USB",
            size=4096,
            bus_protocol="USB",
            device_tree_path="test",
        )
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "image.raw"
            image.write_bytes(b"x" * 512)
            with self.assertRaisesRegex(SafetyError, "size mismatch"):
                validate_image(image, disk)


if __name__ == "__main__":
    unittest.main()
