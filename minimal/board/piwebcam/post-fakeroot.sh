#!/bin/sh
# Runs inside fakeroot on the copy of TARGET_DIR that becomes the image,
# after users and device-table permissions have been applied.
# The root filesystem is read-only, so files that change at runtime live in /run or /data.
set -eu
cd "$1"

# piwebcam-setup writes /run/shadow at boot from shadow.default plus the
# password in piwebcam.txt, and /run/hosts and /run/hostname from HOSTNAME
mv etc/shadow etc/shadow.default
ln -s ../run/shadow etc/shadow
rm -f etc/hosts etc/hostname
ln -s ../run/hosts etc/hosts
ln -s ../run/hostname etc/hostname

# Dropbear host keys are generated on first boot and kept on the data partition
rm -rf etc/dropbear
ln -s ../data/dropbear etc/dropbear
