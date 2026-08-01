from __future__ import annotations

from pathlib import Path
import struct
import sys
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from inspect_mbr import MbrError, validate_ventoy_mbr  # noqa: E402


TOTAL_SECTORS = 100_000
EFI_SECTORS = 65_536
EFI_START = TOTAL_SECTORS - EFI_SECTORS
DATA_START = 2_048
DATA_SECTORS = EFI_START - DATA_START


def partition_entry(status: int, type_code: int, first_lba: int, sectors: int) -> bytes:
    entry = bytearray(16)
    entry[0] = status
    entry[4] = type_code
    struct.pack_into("<II", entry, 8, first_lba, sectors)
    return bytes(entry)


def valid_mbr() -> bytes:
    sector = bytearray(512)
    sector[0:4] = b"BOOT"
    sector[446:462] = partition_entry(0x80, 0x07, DATA_START, DATA_SECTORS)
    sector[462:478] = partition_entry(0x00, 0xEF, EFI_START, EFI_SECTORS)
    sector[510:512] = b"\x55\xaa"
    return bytes(sector)


class MbrTests(unittest.TestCase):
    def test_accepts_active_mbr_and_efi_partition(self) -> None:
        partitions = validate_ventoy_mbr(valid_mbr(), TOTAL_SECTORS * 512)
        self.assertEqual([item.type_code for item in partitions], [0x07, 0xEF])

    def test_rejects_missing_signature(self) -> None:
        sector = bytearray(valid_mbr())
        sector[510:512] = b"\x00\x00"
        with self.assertRaisesRegex(MbrError, "signature"):
            validate_ventoy_mbr(bytes(sector), TOTAL_SECTORS * 512)

    def test_rejects_non_active_data_partition(self) -> None:
        sector = bytearray(valid_mbr())
        sector[446] = 0
        with self.assertRaisesRegex(MbrError, "not marked active"):
            validate_ventoy_mbr(bytes(sector), TOTAL_SECTORS * 512)

    def test_rejects_protective_gpt_type(self) -> None:
        sector = bytearray(valid_mbr())
        sector[450] = 0xEE
        with self.assertRaisesRegex(MbrError, "expected 0x07"):
            validate_ventoy_mbr(bytes(sector), TOTAL_SECTORS * 512)

    def test_rejects_wrong_efi_size(self) -> None:
        sector = bytearray(valid_mbr())
        sector[462:478] = partition_entry(0x00, 0xEF, EFI_START, EFI_SECTORS - 1)
        with self.assertRaisesRegex(MbrError, "expected 65536"):
            validate_ventoy_mbr(bytes(sector), TOTAL_SECTORS * 512)


if __name__ == "__main__":
    unittest.main()
