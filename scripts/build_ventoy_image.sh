#!/usr/bin/env bash
# Build a full-size, sparse Ventoy MBR image without opening a physical disk.
set -euo pipefail

VENTOY_VERSION="1.1.12"
VENTOY_SHA256="04620b546bcc5eeeb5971767595b3713ee3de71580a82449053c53a7cb32fcd9"
VENTOY_URL="https://github.com/ventoy/Ventoy/releases/download/v${VENTOY_VERSION}/ventoy-${VENTOY_VERSION}-linux.tar.gz"
BUILDER_IMAGE="ubuntu:24.04@sha256:4fbb8e6a8395de5a7550b33509421a2bafbc0aab6c06ba2cef9ebffbc7092d90"

usage() {
  cat <<'EOF'
Usage:
  build_ventoy_image.sh --size BYTES --output IMAGE.raw --iso FILE.iso [--iso FILE.iso ...]

Builds a sparse, whole-disk Ventoy image with a default MBR partition table.
This script never opens a physical disk.
EOF
}

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 2
}

size=""
output=""
isos=()
while (($#)); do
  case "$1" in
    --size)
      (($# >= 2)) || fail "--size requires a value"
      size="$2"
      shift 2
      ;;
    --output)
      (($# >= 2)) || fail "--output requires a value"
      output="$2"
      shift 2
      ;;
    --iso)
      (($# >= 2)) || fail "--iso requires a value"
      isos+=("$2")
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      fail "unknown argument: $1"
      ;;
  esac
done

[[ "$(uname -s)" == "Darwin" ]] || fail "this builder currently supports macOS hosts"
[[ "$size" =~ ^[0-9]+$ ]] || fail "--size must be an integer byte count"
((size >= 4 * 1024 * 1024 * 1024)) || fail "image must be at least 4 GiB"
((size % 512 == 0)) || fail "image size must be a multiple of 512 bytes"
[[ -n "$output" ]] || fail "--output is required"
((${#isos[@]} > 0)) || fail "at least one --iso is required"
command -v docker >/dev/null || fail "Docker Desktop is required"
docker info >/dev/null 2>&1 || fail "Docker Desktop is not running"
command -v curl >/dev/null || fail "curl is required"
command -v shasum >/dev/null || fail "shasum is required"
command -v python3 >/dev/null || fail "python3 is required"

output=$(python3 -c 'import pathlib,sys; print(pathlib.Path(sys.argv[1]).expanduser().resolve())' "$output")
output_parent=$(dirname "$output")
[[ -d "$output_parent" ]] || fail "output directory does not exist: $output_parent"
[[ ! -e "$output" ]] || fail "refusing to overwrite existing output: $output"

build_dir=$(mktemp -d /private/tmp/ubunut-bootable-build.XXXXXX)
cleanup() {
  case "$build_dir" in
    /private/tmp/ubunut-bootable-build.*)
      rm -rf -- "$build_dir"
      ;;
  esac
}
trap cleanup EXIT
mkdir -p "$build_dir/isos" "$build_dir/package"

for iso_arg in "${isos[@]}"; do
  iso=$(python3 -c 'import pathlib,sys; print(pathlib.Path(sys.argv[1]).expanduser().resolve())' "$iso_arg")
  [[ -f "$iso" && -r "$iso" ]] || fail "ISO is not a readable regular file: $iso"
  [[ "$iso" =~ \.[Ii][Ss][Oo]$ ]] || fail "input does not end in .iso: $iso"
  name=$(basename "$iso")
  destination="$build_dir/isos/$name"
  [[ ! -e "$destination" ]] || fail "duplicate ISO basename: $name"
  if ! cp -c -- "$iso" "$destination" 2>/dev/null; then
    rm -f -- "$destination"
    cp -- "$iso" "$destination"
  fi
done

(
  cd "$build_dir/isos"
  shopt -s nullglob nocaseglob
  : > SHA256SUMS
  for iso in ./*.iso; do
    shasum -a 256 "${iso#./}" >> SHA256SUMS
  done
)

archive="$build_dir/ventoy-${VENTOY_VERSION}-linux.tar.gz"
printf 'Downloading Ventoy %s...\n' "$VENTOY_VERSION"
curl -fL --retry 3 --output "$archive" "$VENTOY_URL"
actual_sha=$(shasum -a 256 "$archive" | awk '{print $1}')
[[ "$actual_sha" == "$VENTOY_SHA256" ]] || fail \
  "Ventoy archive checksum mismatch: expected $VENTOY_SHA256, got $actual_sha"
tar -xzf "$archive" -C "$build_dir/package"

printf 'Building isolated %s-byte MBR image...\n' "$size"
docker run --rm --privileged \
  --env "USB_SIZE=$size" \
  --env "VENTOY_VERSION=$VENTOY_VERSION" \
  --volume "$build_dir:/work" \
  "$BUILDER_IMAGE" \
  bash -lc '
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq parted fdisk bsdextrautils udev exfatprogs dosfstools >/dev/null

image=/work/ventoy-usb.raw
truncate -s "$USB_SIZE" "$image"
loopdev=$(losetup --find --show --partscan "$image")
cleanup_loop() {
  umount /mnt/ventoy 2>/dev/null || true
  losetup -d "$loopdev" 2>/dev/null || true
}
trap cleanup_loop EXIT

cd "/work/package/ventoy-${VENTOY_VERSION}"
printf "y\ny\n" | ./Ventoy2Disk.sh -I -L VENTOY "$loopdev"
partprobe "$loopdev"
udevadm settle || true
mkdir -p /mnt/ventoy
mount "${loopdev}p1" /mnt/ventoy

while IFS= read -r -d "" iso; do
  cp -- "$iso" /mnt/ventoy/
done < <(find /work/isos -maxdepth 1 -type f -iname "*.iso" -print0 | sort -z)
sync
(
  cd /mnt/ventoy
  sha256sum --check /work/isos/SHA256SUMS
)
umount /mnt/ventoy
losetup -d "$loopdev"
trap - EXIT
fdisk -l "$image"
'

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
python3 "$script_dir/inspect_mbr.py" "$build_dir/ventoy-usb.raw"
[[ "$(stat -f '%z' "$build_dir/ventoy-usb.raw")" == "$size" ]] || \
  fail "builder returned an image with the wrong logical size"

mv "$build_dir/ventoy-usb.raw" "$output"
chmod 600 "$output"
printf 'Built and validated: %s\n' "$output"
printf 'Included ISO hashes:\n'
sed 's/^/  /' "$build_dir/isos/SHA256SUMS"
