#!/bin/bash
# Builds the minimal Pi Webcam SD-card image with Buildroot.
# Run as a normal user on Linux or WSL2 (needs: build-essential git rsync bc cpio unzip file wget).
#
#   ./build.sh            full build -> out/piwebcam-minimal.img.xz
#   ./build.sh <target>   any Buildroot make target (e.g. linux-menuconfig, uvc-gadget-rebuild)
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
WORK=${WORK:-$HOME/piwebcam-mini}
BR_VERSION=2026.08.2

# WSL appends Windows folders (with spaces) to PATH, which Buildroot refuses
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export BR2_DL_DIR="$WORK/dl"

mkdir -p "$WORK"
if [ ! -d "$WORK/buildroot" ]; then
	git clone --depth 1 -b "$BR_VERSION" https://gitlab.com/buildroot.org/buildroot.git "$WORK/buildroot"
fi

# Work on a Linux-side copy: Windows drives lose Unix permissions and are slow
rsync -a --delete --chmod=D755,F644 --exclude out/ "$HERE/" "$WORK/external/"
find "$WORK/external" -name '*.sh' -exec chmod 755 {} +

cd "$WORK/buildroot"
if [ ! -f "$WORK/output/.config" ] || [ "$HERE/configs/piwebcam_zero2w_defconfig" -nt "$WORK/output/.config" ]; then
	make BR2_EXTERNAL="$WORK/external" O="$WORK/output" piwebcam_zero2w_defconfig
fi

# Buildroot silently drops options whose dependencies aren't met; refuse to build if that happened
missing=$(grep -E '^BR2_[A-Z0-9_]+=y$' "$HERE/configs/piwebcam_zero2w_defconfig" | while read -r opt; do
	grep -qx "$opt" "$WORK/output/.config" || echo "  $opt"
done)
if [ -n "$missing" ]; then
	echo "These defconfig options were dropped by Buildroot (unmet dependencies):" >&2
	echo "$missing" >&2
	exit 1
fi

if [ $# -gt 0 ]; then
	make O="$WORK/output" "$@"
	exit
fi

make O="$WORK/output"

mkdir -p "$HERE/out"
xz -T0 -6 -c "$WORK/output/images/sdcard.img" > "$HERE/out/piwebcam-minimal.img.xz"
(cd "$HERE/out" && sha256sum piwebcam-minimal.img.xz > piwebcam-minimal.img.xz.sha256)
ls -lh "$WORK/output/images/sdcard.img" "$HERE/out/piwebcam-minimal.img.xz"
