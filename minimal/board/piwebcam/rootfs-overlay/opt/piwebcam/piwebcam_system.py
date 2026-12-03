"""Read-only Linux system metrics for the Pi Webcam dashboard."""

import os
import re
import shutil
import subprocess
import time
from pathlib import Path


def read(path):
    try:
        return Path(path).read_text(errors="replace").rstrip("\0\n")
    except OSError:
        return ""


def command(*args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def number(value):
    try:
        return int(value)
    except ValueError:
        return None


def counters(path):
    values = {}
    for line in read(path).splitlines():
        name, _, value = line.partition(":")
        fields = value.split()
        if fields and (amount := number(fields[0])) is not None:
            values[name] = amount * 1024 if fields[1:] == ["kB"] else amount
    return values


def cpu():
    cores = []
    for line in read("/proc/stat").splitlines():
        name, *fields = line.split()
        if not re.fullmatch(r"cpu\d*", name):
            break
        ticks = list(map(int, fields[:8]))
        cores.append({"name": name, "ticks": sum(ticks), "idle": sum(ticks[3:5])})
    frequencies = {}
    for path in sorted(Path("/sys/devices/system/cpu/cpufreq").glob("policy*")):
        frequencies[path.name] = {
            "cores": read(path / "affected_cpus"),
            "current_khz": number(read(path / "scaling_cur_freq")),
            "min_khz": number(read(path / "scaling_min_freq")),
            "max_khz": number(read(path / "scaling_max_freq")),
            "governor": read(path / "scaling_governor"),
        }
    return {"cores": cores, "frequencies": frequencies, "load": read("/proc/loadavg").split()[:3],
            "info": [line for line in read("/proc/cpuinfo").splitlines()
                     if not line.startswith("Serial")]}


def storage():
    volumes = []
    for line in read("/proc/self/mounts").splitlines():
        source, mount, kind, options, *_ = line.split()
        mount = mount.replace(r"\040", " ")
        if mount not in {"/", "/boot", "/data"} and not (
            source.startswith("/dev/") and kind not in {"devtmpfs", "tmpfs"}
        ):
            continue
        try:
            usage = shutil.disk_usage(mount)
        except OSError:
            continue
        volumes.append({"source": source, "mount": mount, "type": kind,
                        "read_only": "ro" in options.split(","), "total": usage.total,
                        "used": usage.used, "free": usage.free,
                        "options": options})
    card = Path("/sys/block/mmcblk0")
    sectors = number(read(card / "size"))
    return {"volumes": volumes, "sd": {"name": read(card / "device/name"),
            "bytes": sectors * 512 if sectors is not None else None},
            "io": [line.strip() for line in read("/proc/diskstats").splitlines()
                   if re.search(r"\bmmcblk0(?:p\d+)?\b", line)]}


def network():
    interfaces = {}
    fields = (
        "rx_bytes", "rx_packets", "rx_errors", "rx_dropped",
        "tx_bytes", "tx_packets", "tx_errors", "tx_dropped",
    )
    for path in sorted(Path("/sys/class/net").glob("*")):
        interfaces[path.name] = {"name": path.name, "state": read(path / "operstate"),
                                 "mac": read(path / "address"), "mtu": number(read(path / "mtu")),
                                 "addresses": [], **{field: number(read(path / "statistics" / field))
                                                       for field in fields}}
    for line in command("ip", "-o", "addr", "show").splitlines():
        match = re.match(r"\d+:\s+(\S+)\s+inet6?\s+(\S+)", line)
        if match and (name := match[1].split("@", 1)[0]) in interfaces:
            interfaces[name]["addresses"].append(match[2])
    for line in read("/proc/net/wireless").splitlines()[2:]:
        name, _, value = line.partition(":")
        fields = value.split()
        if name.strip() in interfaces and len(fields) >= 3:
            try:
                interfaces[name.strip()]["wireless"] = {"quality": float(fields[1]), "dbm": float(fields[2])}
            except ValueError:
                pass
    return {"interfaces": list(interfaces.values()), "routes4": command("ip", "-4", "route", "show").splitlines(),
            "routes6": command("ip", "-6", "route", "show").splitlines(),
            "dns": [fields[1] for line in read("/etc/resolv.conf").splitlines()
                    if (fields := line.split()) and len(fields) >= 2 and fields[0] == "nameserver"]}


def processes():
    rows = []
    page = os.sysconf("SC_PAGE_SIZE")
    ticks = os.sysconf("SC_CLK_TCK")
    for path in Path("/proc").glob("[0-9]*"):
        line = read(path / "stat")
        pid, sep, rest = line.partition(" (")
        name, _, fields = rest.rpartition(") ")
        fields = fields.split()
        if not sep or len(fields) < 22:
            continue
        rows.append({"pid": int(pid), "name": name, "state": fields[0],
                     "cpu_seconds": round((int(fields[11]) + int(fields[12])) / ticks, 1),
                     "rss": int(fields[21]) * page})
    return sorted(rows, key=lambda row: row["pid"])


def hardware():
    zones = []
    for path in sorted(Path("/sys/class/thermal").glob("thermal_zone*")):
        temp = number(read(path / "temp"))
        zones.append({"type": read(path / "type") or path.name, "temp": temp / 1000 if temp is not None else None})
    devices = []
    for path in sorted(Path("/sys/bus/usb/devices").glob("*")):
        vendor, product = read(path / "idVendor"), read(path / "idProduct")
        if vendor and product:
            devices.append({"name": path.name, "id": f"{vendor}:{product}", "product": read(path / "product"),
                            "manufacturer": read(path / "manufacturer"), "speed": read(path / "speed")})
    media = []
    for path in sorted(Path("/sys/class/video4linux").glob("*")):
        media.append({"node": path.name, "name": read(path / "name")})
    return {"thermal": zones, "usb": devices, "media": media,
            "modules": [line.split()[0] for line in read("/proc/modules").splitlines() if line]}


def snapshot(camera):
    uptime = read("/proc/uptime").split()
    system = os.uname()
    os_name = next((line.split("=", 1)[1].strip('"') for line in read("/etc/os-release").splitlines()
                    if line.startswith("PRETTY_NAME=")), "Linux")
    return {
        "time": time.time(),
        "uptime": float(uptime[0]) if uptime else None,
        "board": read("/proc/device-tree/model"),
        "hostname": camera["hostname"],
        "os": os_name, "kernel": system.release, "architecture": system.machine,
        "cpu": cpu(), "temperature": camera["temp"], "memory": counters("/proc/meminfo"),
        "pressure": {name: read("/proc/pressure/" + name) for name in ("cpu", "memory", "io")},
        "storage": storage(), "network": network(), "hardware": hardware(), "processes": processes(),
        "camera": {key: camera[key] for key in ("mode", "busy", "error", "model", "sensor", "usb", "uvc_service")},
    }
