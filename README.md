# Safe Ubuntu bootable USB builder for macOS

This repository builds a Ventoy USB image with an **MBR partition table**, an
active legacy-BIOS partition, and a separate x86-64 EFI partition. That layout
supports old servers such as the Dell PowerEdge R710 in both BIOS and UEFI
boot modes while allowing multiple Ubuntu ISO files on one stick.

The destructive command is deliberately difficult to run accidentally:

- dry-run is the default;
- the target must be a whole, physical, writable, removable USB device;
- every internal physical disk and every physical disk backing macOS `/` is rejected;
- the device model, size, identifier, and device-tree path are checked again
  immediately before writing;
- the generated image must be exactly the same size as the USB;
- the user must type an exact `ERASE ...` confirmation token;
- the complete device is read back and SHA-256 verified before it is ejected.

## Requirements

- macOS
- Python 3.10 or newer
- Docker Desktop running
- enough free temporary space for the ISO files plus the generated sparse image
- internet access for the pinned Ventoy and Ubuntu container downloads

The Linux build container is privileged only inside Docker's Linux VM and is
given access only to a temporary build directory. It is never given the macOS
USB device or the macOS filesystem root.

## Usage

First list safe USB candidates:

```bash
make show-usb
```

Preview a build. This does not create an image and does not write a disk:

```bash
make prepare-usb \
  USB=/dev/disk4 \
  ISO=~/Downloads/ubuntu-24.04.4-live-server-amd64.iso \
  ISOS="~/Downloads/ubuntu-26.04-live-server-amd64.iso"
```

After checking the printed model, size, and identifier, run the destructive
workflow explicitly:

```bash
make format-usb \
  USB=/dev/disk4 \
  ISO=~/Downloads/ubuntu-24.04.4-live-server-amd64.iso \
  ISOS="~/Downloads/ubuntu-26.04-live-server-amd64.iso"
```

The script builds and structurally validates the image before it asks for the
final typed confirmation. Disk identifiers can change after unplugging a
device, so always run `make show-usb` again immediately before use. `show`,
`prepare`, and `format` are available as shorter aliases. `ISOS` is a
space-separated list of additional images; use `ISO` for an image path that
contains spaces.

## Build an image without writing a USB

```bash
make build-image \
  SIZE=30752636928 \
  OUTPUT=/private/tmp/ventoy-usb.raw \
  ISO=~/Downloads/ubuntu-24.04.4-live-server-amd64.iso \
  ISOS="~/Downloads/ubuntu-26.04-live-server-amd64.iso"

make inspect-image IMAGE=/private/tmp/ventoy-usb.raw
```

The builder pins Ventoy 1.1.12 and verifies its published SHA-256 checksum
before extraction. Ventoy's default MBR layout is used intentionally; `-g`
(GPT) is never passed.

## Tests

```bash
make test
```

Tests exercise the destructive-target rejection rules and MBR parser without
opening or changing a disk.

## References

- [Ventoy getting started](https://www.ventoy.net/en/doc_start.html)
- [Ventoy MBR versus GPT notes](https://www.ventoy.net/en/doc_mbr_vs_gpt.html)
- [Ventoy releases](https://github.com/ventoy/Ventoy/releases)
