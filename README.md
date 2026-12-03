# Pi Webcam Gadget

A minimal Buildroot SD-card image for the Raspberry Pi Zero 2 W with the
Camera Module 3 NoIR. It provides a USB webcam, a web camera control page, and
a system monitor.

[Setup, numbered Wi-Fi profiles, and local build instructions](minimal/README.md)

## Build on GitHub

In **Actions**, choose **Build minimal Pi Webcam image**, then select
**Run workflow**. When the run completes, download the **piwebcam-minimal**
artifact. It contains `piwebcam-minimal.img.xz` and its SHA-256 checksum.

Set your own Wi-Fi profiles in `piwebcam.txt` on the flashed card's
**PIWEBCAM** partition.
