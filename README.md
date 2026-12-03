# Pi Webcam Gadget

A minimal Buildroot SD-card image for the Raspberry Pi Zero 2 W with the
Camera Module 3 NoIR. It provides a USB webcam, a web camera control page, and
a system monitor.

[Setup, numbered Wi-Fi profiles, and local build instructions](minimal/README.md)

## Build on GitHub

In **Actions**, choose **Build minimal Pi Webcam image**, then select
**Run workflow**. A successful run publishes both the image and its SHA-256
checksum under [Releases](https://github.com/shvmm/pi-webcam-gadget/releases).
The workflow run also keeps a downloadable artifact.

Set your own Wi-Fi profiles in `piwebcam.txt` on the flashed card's
**PIWEBCAM** partition.
