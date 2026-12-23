# Pi Webcam (minimal image)

A purpose-built Buildroot image for the Raspberry Pi Zero 2 W with the Camera Module 3 NoIR.
It does the same job as the Raspberry Pi OS version (USB webcam, Wi-Fi control page, pause
the webcam and take full-resolution photos) without a general-purpose OS.

## What's in it

| Part | Contents |
|---|---|
| Kernel | Raspberry Pi kernel **7.4.0-rc5** (branch `rpi-7.4.y`, a release candidate), Pi config minus sound, Bluetooth, graphics, firewall and unused Wi-Fi drivers |
| Boot firmware | Raspberry Pi `start.elf` / `bootcode.bin`, device-tree overlays built from the same kernel |
| Init | BusyBox init with three scripts: storage, network, control server. No systemd, no D-Bus. |
| Camera | upstream libcamera (Raspberry Pi VC4 pipeline only) + `rpicam-vid` / `rpicam-still` |
| Webcam | `uvc-gadget` (libcamera to USB Video Class) |
| Network | `wpa_supplicant`, BusyBox DHCP client/server and `ntpd`, automatic Wi-Fi setup hotspot, `mdnsd` for `piwebcam.local`, `dropbear` SSH (off unless a password is set) |
| Control page | Python standard library only (`/opt/piwebcam/camctl.py`) |

SD card layout:

| Partition | Type | Purpose |
|---|---|---|
| p1 | FAT, 64 MB | firmware, kernel, `piwebcam.txt` settings |
| p2 | squashfs, read-only | the system. Pulling the plug can't corrupt it. |
| p3 | ext4 | `/data`: photos and settings. Grows to fill the card on first boot (one automatic restart). |

## Use

1. Flash `out/piwebcam-minimal.img.xz` with Raspberry Pi Imager (*Use custom*, no OS customisation)
   or balenaEtcher.
2. Edit `piwebcam.txt` on the **PIWEBCAM** drive and set your Wi-Fi country.
   You can enter your networks now or set `WIFI_SETUP_PASSWORD` and use the
   [setup hotspot](#wi-fi-setup-hotspot) after boot.
3. Plug the Pi's **USB** port into the computer. Open http://piwebcam.local
   once it is connected to your network.

### Wi-Fi profiles

Use one numbered set of keys per network. The Pi prefers the lowest numbered
profile when choosing among available 2.4 GHz networks.

```ini
WIFI_COUNTRY=IN
WIFI_SSID_1=SSID 1
WIFI_PASSWORD_1=first-network-password
WIFI_HIDDEN_1=no

WIFI_SSID_2=SSID 2
WIFI_PASSWORD_2=second-network-password
WIFI_HIDDEN_2=no
```

Add more profiles with matching suffixes such as `_3` and `_4`. An empty SSID
disables that profile, an empty password selects an open network, and
`WIFI_HIDDEN_2=yes` enables scanning for a hidden second network. Use the
numbered keys on this image. Edit the file on the card and restart the Pi to
apply changes.

### Wi-Fi setup hotspot

If no saved Wi-Fi profile connects and obtains an IP address within about 45
seconds, the Pi starts a password-protected setup hotspot. It also starts one
if you leave all SSIDs blank, or if Wi-Fi remains disconnected while running.

1. Join **piwebcam-setup** on a phone or computer (the name follows `HOSTNAME`).
2. Use the `WIFI_SETUP_PASSWORD` from `piwebcam.txt`, or the unique generated
   password in `piwebcam-setup-password.txt` on the **PIWEBCAM** partition.
   Set an 8–63 character hotspot password before first boot if you plan to
   provision a Pi with no saved networks. The generated password can also be
   read over SSH while the Pi is on your normal network:

   ```sh
   cat /boot/piwebcam-setup-password.txt
   ```
3. Open **http://192.168.4.1/**. The web console opens its **Wi-Fi** tab
   automatically. Enter the new network name and password. Visible networks
   detected before the hotspot started are suggested.

The Wi-Fi tab also shows the current connection and saved networks during
normal operation. A standalone setup page is available at
`http://192.168.4.1:8080/` if the camera web server is unavailable.

The Pi temporarily closes its hotspot to test the new connection. If the
connection succeeds, it saves the profile to `piwebcam.txt` and joins normal
Wi-Fi. Existing profiles retain their priority. A wrong password or an
unreachable network brings the setup hotspot back so you can try again.
Use **Retry saved networks** to reconnect without adding a profile. The Pi
also retries periodically when nobody is connected to the hotspot.

### Other settings in `piwebcam.txt`

- `HOSTNAME`: changes the address.
- `WEB_PASSWORD`: protects the control page.
- `ROOT_PASSWORD`: enables SSH as `root`.
- `START_MODE`: set to `camera` to start the MJPEG preview at `/stream.mjpg` after boot.
  The default, `webcam`, starts the USB webcam.
- `WEBCAM_NAME`: the name the computer shows.
- `USB_MAXPACKET`: USB packet size for video.

The control page has a **Log** panel at the bottom. It shows output from the webcam, the
camera tools and the kernel, which helps when something doesn't work.

In **Camera** mode with a Camera Module 3, use **Stream resolution** below the
preview to switch between 2304×1296 and 1152×648. Both sizes show the full field
of view at a target of 10 fps. The Pi saves your choice for the browser preview
and other clients using `/stream.mjpg`. **Photo resolution** controls still captures.

### Composite TV output

With the TV connected to the Zero 2 W’s composite pads, set `enable_tvout=1` and
`hdmi_ignore_hotplug=1` in `config.txt` on the **PIWEBCAM** drive and boot the Pi.
Choose **Screen** to show the full widescreen camera view on the TV, with black
bars where needed to preserve its proportions. Choose **Webcam** to stream over
USB or **Camera** for browser preview and photos.
Screen uses a 1920×1080 camera preview when the Pi is sending a 1080p HDMI signal.
Use **Device → Composite TV output → Next TV mode** to cycle through PAL, NTSC,
NTSC-J, PAL-M, progressive PAL, and progressive NTSC. The page shows the mode
reported by the Pi. The TV’s Info display shows how the TV identifies the signal.
Switching is live. The next boot uses the mode in `config.txt`.

## Differences from the Raspberry Pi OS version

- Photo mode uses `rpicam-still` for each capture. A capture takes a few seconds, including refocusing.
- There is no separate "Focus" button. In autofocus modes the camera refocuses at capture time.
- SSH logs in as `root` (set `ROOT_PASSWORD`). There is no `pi` user.
- Photos live on the `/data` partition, not on the Windows-readable boot partition. Download
  them from the control page.

## Build

Linux or WSL2, as a normal user. Needs `build-essential git rsync bc cpio unzip file wget`.

```
./build.sh                      # -> out/piwebcam-minimal.img.xz
./build.sh linux-menuconfig     # tweak the kernel
./build.sh uvc-gadget-rebuild   # rebuild one package
```

To change the kernel, edit the commit in `BR2_LINUX_KERNEL_CUSTOM_TARBALL_LOCATION`
(`configs/piwebcam_zero2w_defconfig`) and its sha256 in `board/piwebcam/patches/linux/linux.hash`.
For example, use the head of `rpi-7.3.y` for the latest stable kernel, or `rpi-6.18.y` for the
long-term kernel that Raspberry Pi OS uses.

The build happens in `~/piwebcam-mini` (override with `WORK=...`). The first build takes
1–2 hours. Later builds only rebuild what changed.

The post-build step unpacks any individually gzip- or XZ-compressed kernel modules and
regenerates their dependency and alias indexes, then checks that the USB, Wi-Fi
and camera modules are indexed. SquashFS compresses them in the final image.
This also repairs cached builds whose host `depmod` silently ignored compressed
modules; simply run `./build.sh` again to generate a corrected image.

Layout:
- `configs/piwebcam_zero2w_defconfig`: Buildroot configuration
- `board/piwebcam/`: kernel fragment, firmware `config.txt` and `cmdline.txt`, image layout, scripts
- `board/piwebcam/rootfs-overlay/`: control server, boot scripts, USB gadget setup
- `board/piwebcam/patches/`: kernel tarball hash, and a uvc-gadget patch for the libcamera 0.7 API
- `board/piwebcam/post-fakeroot.sh`: turns `/etc/shadow`, `hosts`, `hostname` and `dropbear`
  into links to `/run` and `/data` in the image only (the root filesystem is read-only)
- `package/uvc-gadget/`: Buildroot package for uvc-gadget
