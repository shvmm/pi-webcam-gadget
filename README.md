# Pi Webcam Gadget

A minimal Buildroot SD-card image for the Raspberry Pi Zero 2 W with the
Camera Module 3 NoIR. It provides a USB webcam, a web camera control page, and
a system monitor.

[Setup, numbered Wi-Fi profiles, and local build instructions](minimal/README.md)

## Camera modes

Choose a mode on the Pi’s web control page.

| Mode | Output | Use |
|---|---|---|
| **Webcam** | USB webcam (UVC) | Use the Pi as a webcam on a connected computer. |
| **Camera** | MJPEG at `/stream.mjpg` | Preview in a browser or Home Assistant and take photos. Choose 2304 × 1296 or 1152 × 648 at a target of 10 fps. Both show the full field of view. |
| **Screen** | HDMI or [composite video](minimal/README.md#composite-tv-output) | Show the live camera view on a monitor or TV. Supports a 1080p preview over HDMI. |

## Wi-Fi provisioning

Configure multiple [Wi-Fi profiles](minimal/README.md#wi-fi-profiles) on the SD card, or use the web console when a saved network is unavailable.

1. Set `WIFI_SETUP_PASSWORD` in `piwebcam.txt`, or use the unique generated password in `piwebcam-setup-password.txt` on the boot partition.
2. If Wi-Fi is unavailable for about 45 seconds, join the **piwebcam-setup** hotspot.
3. Open **http://192.168.4.1/** and use the **Wi-Fi** tab to connect to a new network.

The Pi saves the new profile after a successful connection. If the attempt fails, the setup hotspot returns. [Detailed setup instructions](minimal/README.md#wi-fi-setup-hotspot)

## Build on GitHub

In **Actions**, choose **Build minimal Pi Webcam image**, then select
**Run workflow**. A successful run publishes both the image and its SHA-256
checksum under [Releases](https://github.com/shvmm/pi-webcam-gadget/releases).
The workflow run also keeps a downloadable artifact.

Edit `piwebcam.txt` on the flashed card's **PIWEBCAM** partition to set the Wi-Fi country and setup hotspot password before first boot.
