"""Reads the user-editable settings file on the SD card's boot partition."""

import re

CONF_PATH = "/boot/piwebcam.txt"

DEFAULTS = {
    "WIFI_COUNTRY": "US",
    "WIFI_SETUP_PASSWORD": "",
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


def profile_numbers(cfg):
    return sorted(
        (match[1] for key in cfg if (match := re.fullmatch(r"WIFI_SSID_([1-9][0-9]*)", key))),
        key=lambda number: (len(number), number),
    )


def valid_ssid(ssid):
    return 1 <= len(ssid.encode()) <= 32 and not re.search(r"[\x00-\x1f\x7f]", ssid)


def valid_wifi_password(password):
    return not password or bool(re.fullmatch(r"[0-9a-fA-F]{64}", password)) or (
        8 <= len(password.encode()) <= 63 and not re.search(r"[\x00-\x1f\x7f]", password)
    )


def wifi_country(cfg):
    country = cfg["WIFI_COUNTRY"].strip().upper()
    return country if re.fullmatch(r"[A-Z]{2}", country) else "US"


def wifi_config(cfg, log=print):
    """Render wpa_supplicant configuration, including a scan-only empty config."""
    networks = []
    for number in profile_numbers(cfg):
        ssid = cfg[f"WIFI_SSID_{number}"]
        if not ssid:
            continue
        if not valid_ssid(ssid):
            log(f"Wi-Fi profile {number}: invalid SSID; skipped")
            continue
        pw = cfg.get(f"WIFI_PASSWORD_{number}", "")
        if not valid_wifi_password(pw):
            log(f"Wi-Fi profile {number}: invalid WPA password; skipped")
            continue
        network = ["\tssid=" + ssid.encode().hex()]
        if is_true(cfg.get(f"WIFI_HIDDEN_{number}", "no")):
            network.append("\tscan_ssid=1")
        if pw:
            # wpa_supplicant reads the quoted string through its last quote.
            psk = pw if re.fullmatch(r"[0-9a-fA-F]{64}", pw) else '"' + pw + '"'
            network.extend(("\tkey_mgmt=WPA-PSK", "\tpsk=" + psk))
        else:
            network.append("\tkey_mgmt=NONE")
        networks.append(network)

    country = wifi_country(cfg)
    lines = ["ctrl_interface=/run/wpa_supplicant", f"country={country}"]
    for offset, network in enumerate(networks):
        lines.extend(("", "network={", f"\tpriority={len(networks) - offset}", *network, "}"))
    return "\n".join(lines) + "\n"
