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

## Build on GitHub

In **Actions**, choose **Build minimal Pi Webcam image**, then select
**Run workflow**. A successful run publishes both the image and its SHA-256
checksum under [Releases](https://github.com/shvmm/pi-webcam-gadget/releases).
The workflow run also keeps a downloadable artifact.

Set your own Wi-Fi profiles in `piwebcam.txt` on the flashed card's
**PIWEBCAM** partition.
