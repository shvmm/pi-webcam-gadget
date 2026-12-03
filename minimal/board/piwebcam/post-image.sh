#!/bin/sh
# Assembles the SD card image from the boot files, root filesystem and data partition.
set -eu
BOARD_DIR="$(dirname "$0")"

cp "$BOARD_DIR/piwebcam.txt" "$BINARIES_DIR/piwebcam.txt"
cp "$BOARD_DIR/README.txt" "$BINARIES_DIR/README.txt"

ROOTPATH_TMP="$(mktemp -d)"
trap 'rm -rf "$ROOTPATH_TMP"' EXIT
rm -rf "$BUILD_DIR/genimage.tmp"

genimage \
	--rootpath "$ROOTPATH_TMP" \
	--tmppath "$BUILD_DIR/genimage.tmp" \
	--inputpath "$BINARIES_DIR" \
	--outputpath "$BINARIES_DIR" \
	--config "$BOARD_DIR/genimage.cfg"
