#!/bin/sh
# Runs after packages are installed into TARGET_DIR, before the rootfs image is made.
set -eu
TARGET_DIR="$1"
cd "$TARGET_DIR"

# Buildroot's host depmod can silently skip compressed modules. Unpack gzip
# and XZ modules from cached builds before regenerating the indexes.
# SquashFS compresses the modules in the final image.
found_modules=no
for moddir in lib/modules/*; do
	[ -d "$moddir/kernel" ] || continue
	found_modules=yes
	version=${moddir##*/}
	find "$moddir/kernel" -type f -name '*.ko.gz' -exec gzip -d -f -- {} +
	find "$moddir/kernel" -type f -name '*.ko.xz' -exec xz -d -f -- {} +
	"$HOST_DIR/sbin/depmod" -a -b "$TARGET_DIR" "$version"
	if [ ! -s "$moddir/modules.dep" ] || ! grep -q '^alias ' "$moddir/modules.alias"; then
		echo "piwebcam: missing or empty module indexes for $version" >&2
		exit 1
	fi
	for module in dwc2 libcomposite usb_f_uvc brcmfmac imx708; do
		if ! grep -Eq "/${module}\.ko:" "$moddir/modules.dep" &&
		   ! grep -Eq "/${module}\.ko$" "$moddir/modules.builtin"; then
			echo "piwebcam: required kernel module $module is not indexed ($version)" >&2
			exit 1
		fi
	done
	echo "piwebcam: validated module indexes for $version"
done
if [ "$found_modules" != yes ]; then
	echo "piwebcam: no installed kernel module tree found" >&2
	exit 1
fi

# Mount points for the boot (settings) and data (photos) partitions
mkdir -p boot data

# Runtime files (/etc/shadow, hosts, hostname, dropbear keys) become symlinks into
# /run and /data in post-fakeroot.sh, on the image copy only. TARGET_DIR keeps real
# files because Buildroot writes to them on every rebuild.

# Services are started by our own scripts, in the right order and only when needed
rm -f etc/init.d/S50dropbear etc/init.d/S50mdnsd etc/init.d/S80dhcp-server \
      etc/init.d/S40network

# Our scripts must be executable whatever the source checkout's permissions were
chmod 755 etc/init.d/S15piwebcam-camera etc/init.d/S20piwebcam-storage etc/init.d/S30piwebcam-net \
	usr/sbin/piwebcam-gadget usr/sbin/piwebcam-setup usr/sbin/piwebcam-growpart \
	usr/share/udhcpc/default.script.d/piwebcam opt/piwebcam/camctl.py

# Start the control server (which also runs the webcam) once boot scripts are done,
# and restart it if it ever exits
grep -q camctl.py etc/inittab || echo '::respawn:/usr/bin/python3 /opt/piwebcam/camctl.py' >> etc/inittab

# hostname is set by S30piwebcam-net, not from /etc/hostname at sysinit
sed -i 's|^::sysinit:/bin/hostname -F /etc/hostname|::sysinit:/bin/hostname piwebcam|' etc/inittab
