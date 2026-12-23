#!/usr/bin/python3
"""Keep Wi-Fi connected and provide a local setup hotspot when it is unavailable."""
import hmac
import html
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from piwebcam_conf import (
    CONF_PATH, load_config, profile_numbers, valid_ssid, valid_wifi_password,
    wifi_config, wifi_country,
)

STATION_CONFIG = Path("/run/wpa_supplicant.conf")
AP_CONFIG = Path("/run/piwebcam-ap.conf")
AP_PASSWORD_FILE = Path("/boot/piwebcam-setup-password.txt")
AP_ADDRESS = "192.168.4.1"
AP_PORT = 8080
CONNECT_TIMEOUT = 45
RETRY_INTERVAL = 300
APP_DIR = Path(__file__).resolve().parent
# The live-update initramfs can provide these binaries alongside the app.
AP_WPA = str(APP_DIR / "provision-bin/wpa_supplicant")
if not os.path.exists(AP_WPA):
    AP_WPA = "/usr/sbin/wpa_supplicant"
BUSYBOX = str(APP_DIR / "provision-bin/busybox")
if not os.path.exists(BUSYBOX):
    BUSYBOX = "/bin/busybox"

SERVICES = (
    ("wpa_cli.wlan0", "wpa_cli"),
    ("udhcpc.wlan0", "udhcpc"),
    ("mdnsd", "mdnsd"),
    ("piwebcam-ap-dhcp", "udhcpd"),
    ("wpa_supplicant", "wpa_supplicant"),
)


def log(message):
    print(f"piwebcam-wifi: {message}", flush=True)


def command(*args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=15).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def cli(*args):
    return command("wpa_cli", "-i", "wlan0", *args)


def status():
    return dict(line.split("=", 1) for line in cli("status").splitlines() if "=" in line)


def connected():
    return status().get("wpa_state") == "COMPLETED" and bool(
        command("ip", "-4", "-o", "addr", "show", "dev", "wlan0", "scope", "global")
    )


def stop_service(pid_name, program):
    path = Path(f"/run/{pid_name}.pid")
    try:
        pid = int(path.read_text())
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        # BusyBox applets can appear as /bin/busybox udhcpd.
        if pid > 1 and program in [os.path.basename(os.fsdecode(arg)) for arg in argv[:2]]:
            os.kill(pid, signal.SIGTERM)
            for _ in range(20):
                if not Path(f"/proc/{pid}/cmdline").read_bytes():
                    break
                time.sleep(0.1)
            else:
                if Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") == argv:
                    os.kill(pid, signal.SIGKILL)
    except (OSError, ValueError):
        pass
    path.unlink(missing_ok=True)


def write_private(path, text):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        temporary = Path(f.name)
        try:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def write_boot(path, text):
    mounts = Path("/proc/mounts").read_text().splitlines()
    options = next(fields[3].split(",") for fields in map(str.split, mounts) if fields[1] == "/boot")
    remount = "ro" in options
    if remount:
        subprocess.run(["mount", "-o", "remount,rw", "/boot"], check=True)
    try:
        write_private(path, text)
        os.sync()
    finally:
        if remount:
            subprocess.run(["mount", "-o", "remount,ro", "/boot"], check=True)


def setup_password(cfg):
    supplied = cfg.get("WIFI_SETUP_PASSWORD", "")
    if supplied and valid_wifi_password(supplied) and len(supplied.encode()) <= 63:
        return supplied
    if AP_PASSWORD_FILE.exists():
        saved = AP_PASSWORD_FILE.read_text().strip()
        if saved and valid_wifi_password(saved) and len(saved.encode()) <= 63:
            return saved
    password = secrets.token_urlsafe(12)
    write_boot(AP_PASSWORD_FILE, password + "\n")
    return password


def updated_profile_text(text, cfg, profile):
    """Update an existing SSID, or use the next available numbered slot."""
    numbers = profile_numbers(cfg)
    number = next((n for n in numbers if cfg[f"WIFI_SSID_{n}"] == profile["ssid"]), None)
    if number is None:
        number = next((n for n in numbers if not cfg[f"WIFI_SSID_{n}"]), None)
    if number is None:
        number = str(max(map(int, numbers), default=0) + 1)
    keys = {f"WIFI_{key}_{number}": value for key, value in (
        ("SSID", '"' + profile["ssid"] + '"'),
        ("PASSWORD", '"' + profile["password"] + '"'),
        ("HIDDEN", "yes" if profile["hidden"] else "no"),
    )}
    lines = []
    for line in text.splitlines():
        key = line.partition("=")[0].strip().upper()
        if key in keys:
            continue
        lines.append(line)
    lines.extend(f"{key}={value}" for key, value in keys.items())
    return "\n".join(lines) + "\n"


def scan_networks():
    networks = set()
    for row in cli("scan_results").splitlines()[1:]:
        fields = row.split("\t", 4)
        if len(fields) == 5 and fields[4]:
            networks.add(fields[4])
    return sorted(networks)


class SetupPage(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def page(self, message="", code=200):
        networks = "".join(f'<option value="{html.escape(ssid, quote=True)}"></option>' for ssid in self.server.networks)
        body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pi Webcam Wi-Fi setup</title><style>
body{{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f4f4f2;color:#222}}
main{{max-width:420px;margin:32px auto;background:white;padding:24px;border-radius:12px}}
h1{{font-size:22px;margin-top:0}}label{{display:block;margin:14px 0 4px}}
input:not([type=checkbox]),button{{box-sizing:border-box;width:100%;padding:12px;border:1px solid #ccc;border-radius:6px;font:inherit}}
button{{margin-top:16px;background:#c2410c;color:white;border:0}}button.secondary{{background:#eee;color:#222}}
p{{margin:12px 0}}.notice{{background:#fff3d8;padding:10px;border-radius:6px}}
</style></head><body><main><h1>Pi Webcam Wi-Fi setup</h1>
<p>Connect your Pi to a 2.4 GHz Wi-Fi network.</p>
{f'<p class="notice" role="status">{html.escape(message)}</p>' if message else ''}
<form method="post" action="/"><input type="hidden" name="token" value="{self.server.token}">
<label for="ssid">Network name (SSID)</label>
<input id="ssid" name="ssid" list="networks" required maxlength="32" autocomplete="off">
<datalist id="networks">{networks}</datalist>
<label for="password">Wi-Fi password</label>
<input type="password" id="password" name="password" maxlength="64" placeholder="Leave empty for open Wi-Fi">
<label><input type="checkbox" name="hidden" value="yes"> Hidden network</label>
<button name="action" value="connect">Connect and save</button></form>
<form method="post" action="/"><input type="hidden" name="token" value="{self.server.token}">
<button class="secondary" name="action" value="retry">Retry saved networks</button></form>
</main></body></html>""".encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            self.page(self.server.message)
        elif self.path == "/api/setup":
            self.send_json({"token": self.server.token, "networks": self.server.networks,
                            "message": self.server.message})
        else:
            self.send_error(404)

    def send_json(self, value, code=200):
        body = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def form_result(self, message, code=200):
        if self.path == "/api/setup":
            self.send_json({"message" if code == 200 else "error": message}, code)
        else:
            self.page(message, code)

    def do_POST(self):
        if self.path not in ("/", "/api/setup") or self.headers.get_content_type() != "application/x-www-form-urlencoded":
            return self.form_result("Expected a Wi-Fi setup form.", 400)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError
            values = parse_qs(self.rfile.read(length).decode(), keep_blank_values=True, max_num_fields=8)
            field = lambda key: values.get(key, [""])[0]
            if not hmac.compare_digest(field("token"), self.server.token):
                return self.form_result("The setup session has expired. Reload the page.", 403)
            action = field("action")
            if action == "retry":
                profile = {}
            elif action == "connect" and valid_ssid(field("ssid")) and valid_wifi_password(field("password")):
                profile = {"ssid": field("ssid"), "password": field("password"), "hidden": field("hidden") == "yes"}
            else:
                raise ValueError
        except (ValueError, TypeError, UnicodeError):
            return self.form_result("Enter a valid SSID and password (8–63 characters, a 64-digit hex key, or blank for open Wi-Fi).", 400)
        self.form_result("Trying the network. The setup hotspot will briefly disconnect. If connection fails, reconnect to the hotspot and try again.")
        self.server.profile = profile


class WifiManager:
    def __init__(self):
        self.running = True
        self.children = []
        self.time_sync = None
        self.networks = []
        self.message = ""
        self.ap_name = socket.gethostname()[:26] + "-setup"
        self.password = None

    def stop(self, *_):
        self.running = False

    def stop_radio(self):
        for name, program in SERVICES:
            stop_service(name, program)
        for process in self.children:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        self.children.clear()
        command("ip", "-4", "addr", "flush", "dev", "wlan0")
        command("ip", "-4", "route", "flush", "dev", "wlan0")

    def start_radio(self, config):
        command("ip", "link", "set", "wlan0", "up")
        program = AP_WPA if config == AP_CONFIG else "/usr/sbin/wpa_supplicant"
        subprocess.run([program, "-B", "-D", "nl80211", "-i", "wlan0", "-c", str(config),
                        "-P", "/run/wpa_supplicant.pid"], check=True, timeout=15)

    def start_station(self, config):
        write_private(STATION_CONFIG, config)
        self.start_radio(STATION_CONFIG)
        subprocess.run(["wpa_cli", "-B", "-p", "/run/wpa_supplicant", "-i", "wlan0",
                        "-P", "/run/wpa_cli.wlan0.pid", "-a", "/etc/init.d/S30piwebcam-net"],
                       check=True, timeout=15)
        self.children.append(subprocess.Popen(["udhcpc", "-f", "-S", "-i", "wlan0",
            "-x", "hostname:" + socket.gethostname(), "-p", "/run/udhcpc.wlan0.pid"]))
        cli("scan")

    def wait_connected(self, timeout):
        deadline = time.monotonic() + timeout
        while self.running and time.monotonic() < deadline:
            if connected():
                return True
            time.sleep(1)
        return False

    def watch_connection(self):
        if not command("pidof", "ntpd"):
            self.time_sync = subprocess.Popen(["ntpd", "-n", "-p", "pool.ntp.org"])
        log("Wi-Fi connected")
        while self.running:
            if not self.wait_connected(CONNECT_TIMEOUT):
                return
            time.sleep(2)

    def hotspot(self):
        cfg = load_config()
        if self.password is None:
            self.password = setup_password(cfg)
        # Keep the WPA2 passphrase in a root-only configuration file.
        write_private(AP_CONFIG, "ctrl_interface=/run/wpa_supplicant\np2p_disabled=1\ncountry=" + wifi_country(cfg) +
            f"\nnetwork={{\n ssid={self.ap_name.encode().hex()}\n mode=2\n frequency=2412\n"
            f' key_mgmt=WPA-PSK\n proto=RSN\n pairwise=CCMP\n group=CCMP\n psk="{self.password}"\n}}\n')
        self.start_radio(AP_CONFIG)
        deadline = time.monotonic() + 20
        while self.running and status().get("wpa_state") != "COMPLETED":
            if time.monotonic() >= deadline:
                raise RuntimeError("hotspot did not start")
            time.sleep(1)
        if not self.running:
            return {}
        subprocess.run(["ip", "addr", "add", AP_ADDRESS + "/24", "dev", "wlan0"], check=True)
        dhcp_conf = Path("/run/piwebcam-ap-dhcp.conf")
        dhcp_conf.write_text("start 192.168.4.20\nend 192.168.4.99\ninterface wlan0\n"
            "option subnet 255.255.255.0\noption router 192.168.4.1\noption lease 600\n"
            "max_leases 80\npidfile /run/piwebcam-ap-dhcp.pid\nlease_file /run/piwebcam-ap.leases\n")
        Path("/run/piwebcam-ap.leases").touch()
        dhcp = subprocess.Popen([BUSYBOX, "udhcpd", "-f", str(dhcp_conf)])
        self.children.append(dhcp)
        # Foreground udhcpd does not always create its own PID file.
        Path("/run/piwebcam-ap-dhcp.pid").write_text(str(dhcp.pid) + "\n")
        with HTTPServer((AP_ADDRESS, AP_PORT), SetupPage) as server:
            server.timeout = 1
            server.token = secrets.token_urlsafe(24)
            server.networks = self.networks
            server.message = self.message
            server.profile = None
            log(f"setup hotspot {self.ap_name} at http://{AP_ADDRESS}:{AP_PORT}")
            retry_at = time.monotonic() + RETRY_INTERVAL
            while self.running and server.profile is None:
                server.handle_request()
                if self.children[-1].poll() is not None:
                    raise RuntimeError("hotspot DHCP server exited")
                if time.monotonic() >= retry_at:
                    retry_at = time.monotonic() + RETRY_INTERVAL
                    if any(cfg[f"WIFI_SSID_{n}"] for n in profile_numbers(cfg)) and not cli("all_sta"):
                        return {}
            if server.profile is not None:
                time.sleep(2)
            return server.profile or {}

    def provision(self, profile):
        cfg = {"WIFI_COUNTRY": load_config()["WIFI_COUNTRY"], "WIFI_SSID_1": profile["ssid"],
               "WIFI_PASSWORD_1": profile["password"], "WIFI_HIDDEN_1": "yes" if profile["hidden"] else "no"}
        self.start_station(wifi_config(cfg, log))
        if not self.wait_connected(CONNECT_TIMEOUT):
            self.message = "Connection failed. Check the network name, password and range."
            return False
        path = Path(CONF_PATH)
        text = path.read_text(encoding="utf-8-sig")
        try:
            write_boot(path, updated_profile_text(text, load_config(), profile))
        except (OSError, subprocess.SubprocessError, StopIteration):
            self.message = "The network connected, but settings could not be saved."
            return False
        self.message = ""
        log("new Wi-Fi profile saved")
        # Load the complete saved profile list once the new credentials have been tested.
        write_private(STATION_CONFIG, wifi_config(load_config(), log))
        cli("reconfigure")
        return True

    def run(self, adopt=False):
        try:
            # Create the random setup password while the normal network is available.
            self.password = setup_password(load_config())
        except (OSError, subprocess.SubprocessError, StopIteration):
            log("could not prepare setup password; will retry when needed")
        for _ in range(20):
            if not self.running or Path("/sys/class/net/wlan0").exists():
                break
            time.sleep(1)
        profile = {}
        while self.running:
            try:
                if not adopt:
                    self.stop_radio()
                    config = wifi_config(load_config(), log)
                    if profile:
                        ready = self.provision(profile)
                    else:
                        self.start_station(config)
                        ready = self.wait_connected(CONNECT_TIMEOUT if "network={" in config else 8)
                else:
                    ready = self.wait_connected(CONNECT_TIMEOUT)
                adopt = False
                if ready:
                    self.watch_connection()
                if not self.running:
                    break
                self.networks = scan_networks()
                self.stop_radio()
                profile = self.hotspot()
            except (OSError, RuntimeError, subprocess.SubprocessError, StopIteration) as error:
                log(f"network setup failed ({type(error).__name__}); retrying saved networks")
                profile = {}
                adopt = False
                time.sleep(5)
        self.stop_radio()
        if self.time_sync is not None and self.time_sync.poll() is None:
            self.time_sync.terminate()


if __name__ == "__main__":
    manager = WifiManager()
    signal.signal(signal.SIGTERM, manager.stop)
    signal.signal(signal.SIGINT, manager.stop)
    manager.run(adopt="--adopt" in sys.argv)
