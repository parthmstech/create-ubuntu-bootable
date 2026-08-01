#!/usr/bin/env python3
"""Safely write and read-back-verify a full-disk image on macOS."""

from __future__ import annotations

import argparse
import array
import fcntl
import hashlib
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import time

from usb_safety import (
    DiskIdentity,
    SafetyError,
    confirmation_token,
    inspect_disk,
    require_same_identity,
    validate_image,
)


CHUNK_SIZE = 8 * 1024 * 1024
REPORT_STEP = 512 * 1024 * 1024
F_NOCACHE_DARWIN = 48


def human_bytes(value: int) -> str:
    return f"{value / 1_000_000_000:.2f} GB"


def check_expected_identity(
    disk: DiskIdentity,
    expected_media_name: str,
    expected_size: int,
    expected_device_tree_path: str,
) -> None:
    if disk.media_name != expected_media_name:
        raise SafetyError(
            f"media name changed: expected {expected_media_name!r}, got {disk.media_name!r}"
        )
    if disk.size != expected_size:
        raise SafetyError(
            f"device size changed: expected {expected_size}, got {disk.size} bytes"
        )
    if disk.device_tree_path != expected_device_tree_path:
        raise SafetyError("device-tree path changed; the USB may have been replaced")


def authorized_open_for_write(raw_device_node: str) -> int:
    """Use Apple's authopen to receive an authorized descriptor via SCM_RIGHTS."""
    parent, child = socket.socketpair()
    process: subprocess.Popen[bytes] | None = None
    try:
        process = subprocess.Popen(
            [
                "/usr/libexec/authopen",
                "-stdoutpipe",
                "-w",
                raw_device_node,
            ],
            stdin=subprocess.DEVNULL,
            stdout=child.fileno(),
            close_fds=True,
        )
        child.close()
        parent.settimeout(180)
        _, ancillary, _, _ = parent.recvmsg(
            1, socket.CMSG_SPACE(array.array("i").itemsize)
        )
        descriptors = array.array("i")
        for level, kind, data in ancillary:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                usable = len(data) - (len(data) % descriptors.itemsize)
                descriptors.frombytes(data[:usable])
        return_code = process.wait()
        if return_code != 0 or not descriptors:
            for descriptor in descriptors:
                os.close(descriptor)
            raise SafetyError("administrator authorization was denied or authopen failed")
        descriptor = descriptors[0]
        for extra in descriptors[1:]:
            os.close(extra)
        return descriptor
    except BaseException:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        raise
    finally:
        parent.close()
        child.close()


def report_progress(label: str, completed: int, total: int, started: float) -> None:
    elapsed = max(time.monotonic() - started, 0.001)
    speed = completed / elapsed / 1_000_000
    print(
        f"{label}: {human_bytes(completed)} / {human_bytes(total)} "
        f"({completed * 100 / total:.1f}%) at {speed:.1f} MB/s",
        flush=True,
    )


def write_and_hash(image: Path, target_fd: int, total: int) -> str:
    digest = hashlib.sha256()
    written = 0
    next_report = REPORT_STEP
    started = time.monotonic()
    os.lseek(target_fd, 0, os.SEEK_SET)

    with image.open("rb", buffering=0) as source:
        while True:
            chunk = source.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
            view = memoryview(chunk)
            while view:
                count = os.write(target_fd, view)
                if count <= 0:
                    raise OSError("short write to USB")
                written += count
                view = view[count:]
            if written >= next_report or written == total:
                report_progress("write", written, total, started)
                while next_report <= written:
                    next_report += REPORT_STEP

    if written != total:
        raise OSError(f"write length mismatch: {written} != {total}")
    os.fsync(target_fd)
    return digest.hexdigest()


def read_and_hash(target_fd: int, total: int) -> str:
    digest = hashlib.sha256()
    read_bytes = 0
    next_report = REPORT_STEP
    started = time.monotonic()
    os.lseek(target_fd, 0, os.SEEK_SET)
    while read_bytes < total:
        chunk = os.read(target_fd, min(CHUNK_SIZE, total - read_bytes))
        if not chunk:
            raise OSError(f"unexpected end of USB at byte {read_bytes}")
        digest.update(chunk)
        read_bytes += len(chunk)
        if read_bytes >= next_report or read_bytes == total:
            report_progress("verify", read_bytes, total, started)
            while next_report <= read_bytes:
                next_report += REPORT_STEP
    return digest.hexdigest()


def write_image(args: argparse.Namespace) -> None:
    image = args.image.expanduser().resolve(strict=True)
    before = inspect_disk(args.disk)
    check_expected_identity(
        before,
        args.expected_media_name,
        args.expected_size,
        args.expected_device_tree_path,
    )
    validate_image(image, before)

    print("\nDESTRUCTIVE USB WRITE")
    print(f"  target:     {before.device_node}")
    print(f"  raw target: {before.raw_device_node}")
    print(f"  media:      {before.media_name}")
    print(f"  size:       {before.size} bytes ({human_bytes(before.size)})")
    print(f"  image:      {image}")
    print("  internal and macOS-root physical disks are rejected by the safety layer")

    required = confirmation_token(before)
    if not sys.stdin.isatty():
        raise SafetyError("refusing a destructive write without an interactive terminal")
    print(f"\nType exactly: {required}")
    supplied = input("> ")
    if supplied != required:
        raise SafetyError("confirmation did not match; nothing was written")

    after_confirmation = inspect_disk(args.disk)
    require_same_identity(before, after_confirmation)
    check_expected_identity(
        after_confirmation,
        args.expected_media_name,
        args.expected_size,
        args.expected_device_tree_path,
    )

    subprocess.run(
        ["diskutil", "unmountDisk", after_confirmation.device_node], check=True
    )
    print("Approve the macOS administrator dialog to open only the raw USB device.")
    target_fd = authorized_open_for_write(after_confirmation.raw_device_node)
    try:
        mode = os.fstat(target_fd).st_mode
        if not (stat.S_ISCHR(mode) or stat.S_ISBLK(mode)):
            raise SafetyError("authorized target is not a character or block device")

        after_authorization = inspect_disk(args.disk)
        require_same_identity(after_confirmation, after_authorization)
        check_expected_identity(
            after_authorization,
            args.expected_media_name,
            args.expected_size,
            args.expected_device_tree_path,
        )
        try:
            fcntl.fcntl(target_fd, F_NOCACHE_DARWIN, 1)
        except OSError:
            pass

        source_hash = write_and_hash(image, target_fd, before.size)
        print(f"image SHA-256:    {source_hash}")
        device_hash = read_and_hash(target_fd, before.size)
        print(f"read-back SHA-256: {device_hash}")
        if source_hash != device_hash:
            raise SafetyError("raw read-back hash mismatch; USB verification failed")
    except BaseException:
        print(
            "WARNING: the USB may be incomplete. Do not boot it until a full run succeeds.",
            file=sys.stderr,
        )
        raise
    finally:
        os.close(target_fd)

    subprocess.run(["diskutil", "eject", before.device_node], check=True)
    print("USB write and complete raw read-back verification succeeded; device ejected.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk", required=True, help="whole cooked device, e.g. /dev/disk4")
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--expected-media-name", required=True)
    parser.add_argument("--expected-size", required=True, type=int)
    parser.add_argument("--expected-device-tree-path", required=True)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    write_image(args)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nInterrupted; the USB may be incomplete.", file=sys.stderr)
        raise SystemExit(130)
    except (SafetyError, OSError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
