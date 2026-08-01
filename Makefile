.DEFAULT_GOAL := help

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

USB ?=
ISO ?=
ISOS ?=
SIZE ?=
OUTPUT ?=
IMAGE ?=
KEEP_WORK ?= 0

export USB ISO ISOS SIZE OUTPUT IMAGE KEEP_WORK

USB_ISO_ARGS = $(if $(strip $(ISO)),--iso "$$ISO") $(foreach file,$(ISOS),--iso "$(file)")
KEEP_WORK_ARG = $(if $(filter 1 true yes,$(KEEP_WORK)),--keep-work)

.PHONY: help show show-usb prepare prepare-usb format format-usb \
	build-image inspect-image test lint _require-usb _require-isos \
	_require-build-args _require-image

define USAGE

Create a bootable USB (destructive — erases the whole stick):

  1. Find the USB device (only safe candidates are listed):
       make show-usb

  2. Validate the inputs and preview the plan (writes nothing):
       make prepare-usb USB=/dev/disk4 ISO=<file.iso>

  3. Build, confirm, erase, write, verify, and eject:
       make format-usb USB=/dev/disk4 ISO=<file.iso>
     You must type an exact "ERASE diskN SIZE" token and approve the
     macOS administrator dialog. The full stick is read back and
     SHA-256 verified before it is ejected.

  Add more images with ISOS="<second.iso> <third.iso>". Use ISO for a path
  containing spaces. Set KEEP_WORK=1 to retain the generated raw image.

  Build an image without writing a USB:
       make build-image SIZE=<bytes> OUTPUT=<image.raw> ISO=<file.iso>
       make inspect-image IMAGE=<image.raw>

Requires: macOS, Python 3.10+, Docker Desktop running, internet access.
Disk identifiers can change after replugging; re-run make show-usb first.
endef
export USAGE

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-16s %s\n", $$1, $$2}'
	@printf '%s\n' "$$USAGE"

show-usb: ## List removable USB devices that pass the safety checks
	python3 scripts/list_usb.py

show: show-usb ## Short alias for show-usb

prepare-usb: _require-usb _require-isos ## Validate the USB and preview the operation
	python3 scripts/create_bootable_usb.py --disk "$$USB" $(USB_ISO_ARGS)

prepare: prepare-usb ## Short alias for prepare-usb

format-usb: _require-usb _require-isos ## DESTRUCTIVE: build, write, verify, and eject the USB
	@printf 'WARNING: this workflow will erase the selected USB after interactive confirmation.\n'
	python3 scripts/create_bootable_usb.py --execute --disk "$$USB" $(USB_ISO_ARGS) $(KEEP_WORK_ARG)

format: format-usb ## Short alias for format-usb

build-image: _require-build-args _require-isos ## Build a raw Ventoy image without writing a USB
	scripts/build_ventoy_image.sh --size "$$SIZE" --output "$$OUTPUT" $(USB_ISO_ARGS)

inspect-image: _require-image ## Validate a raw image's MBR and boot partitions
	python3 scripts/inspect_mbr.py "$$IMAGE"

test: lint ## Run lint checks and unit tests
	python3 -m unittest discover -s tests -v

lint: ## Check shell and Python syntax
	bash -n scripts/build_ventoy_image.sh
	python3 -m compileall -q scripts tests

_require-usb:
	@if [[ -z "$${USB:-}" ]]; then \
		printf 'ERROR: USB is required (example: USB=/dev/disk4).\n' >&2; \
		exit 2; \
	fi

_require-isos:
	@if [[ -z "$${ISO:-}" && -z "$${ISOS:-}" ]]; then \
		printf 'ERROR: ISO or ISOS is required (example: ISO=~/Downloads/ubuntu.iso).\n' >&2; \
		exit 2; \
	fi

_require-build-args:
	@if [[ -z "$${SIZE:-}" || -z "$${OUTPUT:-}" ]]; then \
		printf 'ERROR: SIZE and OUTPUT are required.\n' >&2; \
		printf 'Example: make build-image SIZE=32000000000 OUTPUT=/tmp/usb.raw ISO=ubuntu.iso\n' >&2; \
		exit 2; \
	fi

_require-image:
	@if [[ -z "$${IMAGE:-}" ]]; then \
		printf 'ERROR: IMAGE is required (example: IMAGE=/tmp/usb.raw).\n' >&2; \
		exit 2; \
	fi
