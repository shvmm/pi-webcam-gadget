"""Reads the user-editable settings file on the SD card's boot partition."""

CONF_PATH = "/boot/piwebcam.txt"

DEFAULTS = {
    "WIFI_COUNTRY": "US",
    "HOSTNAME": "piwebcam",
    "ROOT_PASSWORD": "",
    "WEB_PASSWORD": "",
    "WEBCAM_NAME": "Pi Zero NoIR Webcam",
    "USB_MAXPACKET": "1024",
}


def load_config(path=CONF_PATH):
    """Parse KEY=VALUE lines. Tolerates a BOM, CRLF line endings, comments and
    optional matching quotes around values (files are often edited on Windows)."""
    cfg = dict(DEFAULTS)
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return cfg
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().upper()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        cfg[key] = value
    return cfg


def is_true(value):
    return str(value).strip().lower() in ("1", "y", "yes", "true", "on")
