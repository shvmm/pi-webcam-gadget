#!/usr/bin/python3
"""Pi Webcam control server (minimal image).

Owns the camera and switches it between three uses:
  webcam mode  -> the USB gadget is bound and `uvc-gadget` streams to the computer
  camera mode  -> browser preview and full-resolution photos
  screen mode  -> live preview on the Pi's display output
Only the Python standard library is used.
"""
import base64
import collections
import hmac
import json
import logging
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlencode, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from piwebcam_conf import load_config, profile_numbers  # noqa: E402
from piwebcam_system import snapshot  # noqa: E402
from piwebcam_wifi import AP_ADDRESS, AP_PORT, status as wifi_status  # noqa: E402

DATA_DIR = os.environ.get("PIWEBCAM_DATA", "/data")
PHOTO_DIR = os.path.join(DATA_DIR, "photos")
THUMB_DIR = os.path.join(DATA_DIR, "thumbs")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
PORT = int(os.environ.get("PIWEBCAM_PORT", "80"))
GADGET = "/usr/sbin/piwebcam-gadget"
UVC_GADGET = "/usr/bin/uvc-gadget"
RPICAM_VID = "/usr/bin/rpicam-vid"
RPICAM_STILL = "/usr/bin/rpicam-still"
TV_CONTROL = "/usr/sbin/piwebcam-tv"
SCREEN_RENDERER = "/usr/sbin/piwebcam-screen"
TV_MODES = {
    2: "PAL (576i)",
    0: "NTSC (480i)",
    1: "NTSC-J (480i)",
    3: "PAL-M (480i)",
    18: "PAL progressive (288p)",
    16: "NTSC progressive (240p)",
}
TV_LOCK = threading.Lock()
PREVIEW = (1024, 576)
IMX708_SENSOR_MODE = "2304:1296:10:P"
STREAM_RESOLUTIONS = {"2304x1296": (2304, 1296), "1152x648": (1152, 648)}
SCREEN_PREVIEW = (640, 360, 25)
HDMI_PREVIEW = (1920, 1080, 15)
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+\.(jpg|dng)$")

# ---------------------------------------------------------------- logging
LOG_LINES = collections.deque(maxlen=1000)


class RingHandler(logging.Handler):
    def emit(self, record):
        LOG_LINES.append(time.strftime("%H:%M:%S ") + self.format(record))


log = logging.getLogger("camctl")


def pump(stream, tag):
    """Copy a child process's output into the log ring."""
    for raw in iter(stream.readline, b""):
        line = raw.decode(errors="replace").rstrip()
        if line:
            LOG_LINES.append(time.strftime("%H:%M:%S ") + f"[{tag}] {line}")
    stream.close()


def run(cmd, timeout=60, tag=None):
    tag = tag or os.path.basename(cmd[0])
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        for line in r.stdout.decode(errors="replace").splitlines():
            if line.strip():
                LOG_LINES.append(time.strftime("%H:%M:%S ") + f"[{tag}] {line}")
        return r.returncode
    except subprocess.TimeoutExpired:
        log.error("%s timed out", tag)
        return -1
    except OSError as e:
        log.error("%s: %s", tag, e)
        return -1


def stop_process(p, timeout=5):
    if p is None or p.poll() is not None:
        return
    p.send_signal(signal.SIGINT)
    try:
        p.wait(timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()


# ---------------------------------------------------------------- settings
DEFAULT_SETTINGS = {
    "af_mode": "continuous",   # continuous | auto | manual
    "lens_position": 1.0,      # dioptres for manual focus; 0 = infinity
    "ev": 0.0,
    "awb": "auto",
    "saturation": 1.0,         # 0 = black & white (handy for NoIR)
    "sharpness": 1.0,
    "contrast": 1.0,
    "rotate180": False,
    "webcam_orientation": "normal",
    "stream_resolution": "2304x1296",
    "resolution": "full",      # full | half
    "raw": False,
    "quality": 93,
}
WEBCAM_ORIENTATIONS = ("normal", "horizontal", "vertical", "rotate180")
AWB_MODES = ["auto", "incandescent", "tungsten", "fluorescent", "indoor", "daylight", "cloudy"]


def clamp_settings(s):
    s["ev"] = max(-4.0, min(4.0, s["ev"]))
    s["lens_position"] = max(0.0, min(15.0, s["lens_position"]))
    s["saturation"] = max(0.0, min(2.0, s["saturation"]))
    s["sharpness"] = max(0.0, min(4.0, s["sharpness"]))
    s["contrast"] = max(0.0, min(2.0, s["contrast"]))
    s["quality"] = max(50, min(100, s["quality"]))
    if s["af_mode"] not in ("continuous", "auto", "manual"):
        s["af_mode"] = "continuous"
    if s["awb"] not in AWB_MODES:
        s["awb"] = "auto"
    if s["resolution"] not in ("full", "half"):
        s["resolution"] = "full"


# ---------------------------------------------------------------- webcam (uvc-gadget)
class Webcam:
    """Runs the USB gadget + uvc-gadget, restarting it with back-off if it dies."""

    def __init__(self):
        self.process_lock = threading.Lock()
        self.want = False
        self.proc = None
        self.thread = None
        self.state = "stopped"     # stopped | starting | active | restarting | failed

    def start(self, orientation):
        self.orientation = orientation
        if self.thread and self.thread.is_alive():
            self.want = True
            return
        self.want = True
        self.thread = threading.Thread(target=self._supervise, daemon=True)
        self.thread.start()

    def stop(self):
        with self.process_lock:
            self.want = False
            proc = self.proc
        stop_process(proc)
        if self.thread:
            self.thread.join(15)
        self.state = "stopped"

    def _supervise(self):
        failures = 0
        while self.want:
            self.state = "starting" if failures == 0 else "restarting"
            started = time.monotonic()
            if run([GADGET, "start"], timeout=30) != 0:
                log.error("USB gadget setup failed (see lines above)")
            else:
                try:
                    with self.process_lock:
                        if self.want:
                            env = {**os.environ, "PIWEBCAM_UVC_ORIENTATION": self.orientation}
                            self.proc = subprocess.Popen(
                                [UVC_GADGET, "-c", "0", "uvc.0"], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            )
                    if self.proc is not None:
                        threading.Thread(target=pump, args=(self.proc.stdout, "uvc-gadget"), daemon=True).start()
                        self.state = "active"
                        log.info("webcam started")
                        rc = self.proc.wait()
                        if self.want:
                            log.error("uvc-gadget exited with status %s", rc)
                except OSError as e:
                    log.error("cannot run uvc-gadget: %s", e)
                self.proc = None
            run([GADGET, "stop"], timeout=30)
            if not self.want:
                break
            failures = 0 if time.monotonic() - started > 60 else failures + 1
            delay = min(30, 2 ** min(failures, 5))
            self.state = "failed" if failures >= 5 else "restarting"
            log.info("restarting webcam in %ss", delay)
            for _ in range(delay * 10):
                if not self.want:
                    break
                time.sleep(0.1)
        self.state = "stopped"


# ---------------------------------------------------------------- photo mode (rpicam)
class FrameBuffer:
    def __init__(self):
        self.frame = None
        self.seq = 0
        self.cond = threading.Condition()

    def put(self, data):
        with self.cond:
            self.frame = data
            self.seq += 1
            self.cond.notify_all()

    def wake(self):
        with self.cond:
            self.cond.notify_all()


class Camera:
    def __init__(self):
        self.lock = threading.RLock()
        self.mode = "webcam"     # webcam | photo | screen | switching
        self.busy = ""
        self.error = ""
        self.webcam = Webcam()
        self.preview = None
        self.preview_reader = None
        self.screen_renderer = None
        self.screen_capture = None
        self.frames = FrameBuffer()
        self.model = ""
        self.sensor = None
        self.settings = dict(DEFAULT_SETTINGS)
        try:
            with open(SETTINGS_FILE) as f:
                self.settings.update({k: v for k, v in json.load(f).items() if k in DEFAULT_SETTINGS})
        except (OSError, ValueError):
            pass
        if self.settings["webcam_orientation"] not in WEBCAM_ORIENTATIONS:
            self.settings["webcam_orientation"] = DEFAULT_SETTINGS["webcam_orientation"]
        size = self.settings["stream_resolution"]
        if not isinstance(size, str) or size not in STREAM_RESOLUTIONS:
            self.settings["stream_resolution"] = DEFAULT_SETTINGS["stream_resolution"]

    @property
    def has_af(self):
        return self.model.startswith("imx708")

    # ----- settings
    def update_settings(self, new):
        with self.lock:
            old = self.settings
            updated = dict(old)
            for k, v in new.items():
                if k not in DEFAULT_SETTINGS:
                    continue
                d = DEFAULT_SETTINGS[k]
                try:
                    v = bool(v) if isinstance(d, bool) else type(d)(v)
                except (TypeError, ValueError):
                    continue
                updated[k] = v
            clamp_settings(updated)
            orientation_changed = updated["webcam_orientation"] != old["webcam_orientation"]
            stream_changed = updated["stream_resolution"] != old["stream_resolution"]
            restart_stream = stream_changed and self.mode == "photo" and self.model.startswith("imx708")
            if restart_stream:
                self._stop_preview()
                if not self._start_preview(updated):
                    self._restore_preview()
                    raise RuntimeError("Could not start the stream at that resolution.")
            try:
                tmp = SETTINGS_FILE + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(updated, f)
                os.replace(tmp, SETTINGS_FILE)
            except OSError as e:
                if restart_stream:
                    self._restore_preview()
                if stream_changed:
                    raise RuntimeError("Could not save stream resolution") from e
                if orientation_changed:
                    raise RuntimeError("Could not save webcam orientation") from e
                log.error("saving settings: %s", e)
            self.settings = updated
            preview_keys = set(DEFAULT_SETTINGS) - {
                "resolution", "raw", "quality", "webcam_orientation", "stream_resolution"
            }
            preview_changed = any(old[k] != updated[k] for k in preview_keys)
            if restart_stream:
                self.error = ""
            elif self.mode == "photo" and preview_changed:
                self._stop_preview()
                self._start_preview()
            elif self.mode == "screen" and preview_changed:
                self._stop_screen()
                if not self._start_screen():
                    self._screen_failed("Screen preview could not restart. See the log.")
            elif self.mode == "webcam" and orientation_changed:
                self.webcam.stop()
                self.webcam.start(updated["webcam_orientation"])
            return dict(updated)

    def _camera_args(self, still, settings=None):
        s = self.settings if settings is None else settings
        a = ["--ev", str(s["ev"]), "--awb", s["awb"],
             "--saturation", str(s["saturation"]), "--contrast", str(s["contrast"]),
             "--sharpness", str(s["sharpness"])]
        if s["rotate180"]:
            a += ["--hflip", "--vflip"]
        if self.has_af:
            if s["af_mode"] == "manual":
                a += ["--autofocus-mode", "manual", "--lens-position", str(s["lens_position"])]
            elif still:
                a += ["--autofocus-mode", "auto" if s["af_mode"] == "auto" else "continuous",
                      "--autofocus-on-capture"]
            else:
                a += ["--autofocus-mode", "continuous"]
        return a

    # ----- modes
    def set_mode(self, mode):
        if mode not in ("webcam", "photo", "screen"):
            raise ValueError("mode must be 'webcam', 'photo', or 'screen'")
        with self.lock:
            if self.mode == mode:
                return
            previous = self.mode
            self.mode = "switching"
            self.error = ""
            if previous == "webcam":
                self.webcam.stop()
                time.sleep(0.3)
            elif previous == "photo":
                self._stop_preview()
            elif previous == "screen":
                self._stop_screen()

            if mode != "webcam" and not self.sensor:
                self._detect_camera()
            if mode == "photo" and not self._start_preview():
                self.error = "Camera preview could not start. See the log."
                self._stop_preview()
                mode = "webcam"
            if mode == "screen" and not self._start_screen():
                self._screen_failed("Screen preview could not start. See the log.")
                return
            if mode == "webcam":
                self.webcam.start(self.settings["webcam_orientation"])
            self.mode = mode
            self.frames.wake()

    def _detect_camera(self):
        try:
            out = subprocess.run([RPICAM_STILL, "--list-cameras"], capture_output=True,
                                 timeout=20).stdout.decode(errors="replace")
        except (OSError, subprocess.TimeoutExpired) as e:
            log.error("camera detection failed: %s", e)
            return
        m = re.search(r"^\s*0\s*:\s*(\S+)\s*\[(\d+)x(\d+)", out, re.M)
        if m:
            self.model = m.group(1)
            self.sensor = (int(m.group(2)), int(m.group(3)))
            log.info("camera: %s %sx%s", self.model, *self.sensor)
        else:
            log.error("no camera found: %s", out.strip()[:300])

    def _preview_sensor_args(self):
        # The IMX708's 1536x864 mode crops the sensor.
        return ["--mode", IMX708_SENSOR_MODE] if self.model.startswith("imx708") else []

    def _start_preview(self, settings=None):
        s = self.settings if settings is None else settings
        w, h = STREAM_RESOLUTIONS[s["stream_resolution"]] if self.model.startswith("imx708") else PREVIEW
        cmd = [RPICAM_VID, "-n", "-t", "0", "--codec", "mjpeg", "-q", "70",
               "--width", str(w), "--height", str(h), "--framerate", "10",
               *self._preview_sensor_args(), *self._camera_args(still=False, settings=s), "-o", "-"]
        seq = self.frames.seq
        try:
            self.preview = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as e:
            log.error("cannot run rpicam-vid: %s", e)
            return False
        threading.Thread(target=pump, args=(self.preview.stderr, "rpicam-vid"), daemon=True).start()
        self.preview_reader = threading.Thread(target=self._read_frames, args=(self.preview,), daemon=True)
        self.preview_reader.start()
        # Wait for the first frame so failures are reported right away
        deadline = time.monotonic() + 15
        with self.frames.cond:
            while self.frames.seq == seq and self.preview.poll() is None and time.monotonic() < deadline:
                self.frames.cond.wait(0.5)
        return self.preview.poll() is None and self.frames.seq != seq

    def _read_frames(self, proc):
        buf = b""
        out = proc.stdout
        while True:
            chunk = out.read1(65536) if hasattr(out, "read1") else out.read(65536)
            if not chunk:
                break
            buf += chunk
            while True:
                start = buf.find(b"\xff\xd8")
                if start < 0:
                    buf = b""
                    break
                end = buf.find(b"\xff\xd9", start + 2)
                if end < 0:
                    buf = buf[start:]
                    break
                self.frames.put(buf[start:end + 2])
                buf = buf[end + 2:]
            if len(buf) > 8 * 1024 * 1024:
                buf = b""
        self.frames.wake()

    def _stop_preview(self):
        stop_process(self.preview)
        if self.preview_reader is not None:
            self.preview_reader.join()
            self.preview_reader = None
        self.preview = None
        with self.frames.cond:
            self.frames.frame = None

    def _restore_preview(self):
        self._stop_preview()
        if not self._start_preview():
            self.error = "Camera preview could not restart. See the log."

    def _start_screen(self):
        display_width, display_height, aspect = screen_format()
        width, height, fps = HDMI_PREVIEW if display_width >= 1920 and display_height >= 1080 else SCREEN_PREVIEW
        command = [RPICAM_VID, "-n", "-t", "0", "--codec", "yuv420",
                   "--width", str(width), "--height", str(height), "--framerate", str(fps),
                   *self._preview_sensor_args(), *self._camera_args(still=False), "-o", "-"]
        display_command = [SCREEN_RENDERER, aspect, f"{width}x{height}"]
        try:
            capture = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.screen_capture = capture
            threading.Thread(target=pump, args=(capture.stderr, "screen camera"), daemon=True).start()
            with capture.stdout:
                renderer = subprocess.Popen(display_command, stdin=capture.stdout,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.screen_renderer = renderer
            threading.Thread(target=pump, args=(renderer.stderr, "screen display"), daemon=True).start()
            with renderer.stdout as ready:
                if not select.select([ready], [], [], 15)[0] or ready.read(6) != b"ready\n":
                    log.error("screen display did not receive a camera frame")
                    return False
        except OSError as e:
            log.error("cannot start screen preview: %s", e)
            return False
        if capture.poll() is not None or renderer.poll() is not None:
            return False
        threading.Thread(target=self._watch_screen, args=(renderer,), daemon=True).start()
        return True

    def _watch_screen(self, renderer):
        code = renderer.wait()
        with self.lock:
            if self.mode == "screen" and self.screen_renderer is renderer:
                log.error("screen display exited with status %s", code)
                self._screen_failed("Screen preview stopped. See the log.")

    def _stop_screen(self):
        renderer, capture = self.screen_renderer, self.screen_capture
        self.screen_renderer = self.screen_capture = None
        stop_process(renderer)
        stop_process(capture)

    def _screen_failed(self, message):
        self._stop_screen()
        self.error = message
        self.webcam.start(self.settings["webcam_orientation"])
        self.mode = "webcam"
        self.frames.wake()

    def switch_tv_mode(self, requested):
        with self.lock:
            if self.mode != "screen":
                return tv_mode(requested)
            try:
                result = tv_mode(requested)
            finally:
                # Reopen the framebuffer and unblank the new composite output.
                self._stop_screen()
                restarted = self._start_screen()
                if not restarted:
                    self._screen_failed("Screen preview could not restart after the TV mode change. See the log.")
            if not restarted:
                raise RuntimeError(self.error)
            return result

    def capture(self):
        with self.lock:
            if self.mode != "photo":
                raise RuntimeError("Switch to Camera mode first.")
            s = self.settings
            self.busy = "capturing"
            try:
                self._stop_preview()
                w, h = self.sensor or (4608, 2592)
                if s["resolution"] == "half":
                    w, h = w // 2, h // 2
                base = time.strftime("IMG_%Y%m%d_%H%M%S")
                name, n = base + ".jpg", 1
                while os.path.exists(os.path.join(PHOTO_DIR, name)):
                    name, n = f"{base}_{n}.jpg", n + 1
                path = os.path.join(PHOTO_DIR, name)
                cmd = [RPICAM_STILL, "-n", "-t", "1000", "-o", path, "-q", str(s["quality"]),
                       "--width", str(w), "--height", str(h), *self._camera_args(still=True)]
                if s["raw"]:
                    cmd.append("--raw")
                rc = run(cmd, timeout=90, tag="rpicam-still")
                if rc != 0 or not os.path.exists(path):
                    raise RuntimeError("capture failed - see the log")
                save_thumb(name)
                log.info("captured %s (%dx%d)", name, w, h)
                return {"file": name, "size": [w, h]}
            finally:
                self.busy = ""
                if self.mode == "photo" and not self._start_preview():
                    self.error = "camera preview failed to restart - see the log"

    def status(self):
        return {
            "mode": self.mode,
            "busy": self.busy,
            "error": self.error,
            "model": self.model,
            "sensor": list(self.sensor) if self.sensor else None,
            "settings": self.settings,
            "usb": usb_state(),
            "uvc_service": self.webcam.state,
            "disk_free": shutil.disk_usage(PHOTO_DIR).free,
            "hostname": socket.gethostname(),
            "ip": wlan_ip(),
            "temp": cpu_temp(),
        }


# ---------------------------------------------------------------- helpers
def usb_state():
    try:
        for udc in os.listdir("/sys/class/udc"):
            with open(f"/sys/class/udc/{udc}/state") as f:
                return f.read().strip()
    except OSError:
        pass
    return "no gadget"


def wlan_ip():
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "wlan0"], capture_output=True,
                             timeout=5).stdout.decode()
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", out)
        return m.group(1) if m else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def cpu_temp():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return round(int(f.read()) / 1000, 1)
    except (OSError, ValueError):
        return None


def save_thumb(name):
    """rpicam-still embeds a small JPEG thumbnail in the EXIF block; pull it out."""
    try:
        with open(os.path.join(PHOTO_DIR, name), "rb") as f:
            head = f.read(256 * 1024)
        app1 = head.find(b"\xff\xe1")
        if app1 < 0:
            return
        seg_len = int.from_bytes(head[app1 + 2:app1 + 4], "big")
        seg = head[app1 + 4:app1 + 2 + seg_len]
        start = seg.find(b"\xff\xd8")
        end = seg.rfind(b"\xff\xd9")
        if start >= 0 and end > start:
            with open(os.path.join(THUMB_DIR, name), "wb") as f:
                f.write(seg[start:end + 2])
    except OSError as e:
        log.error("thumbnail for %s: %s", name, e)


def list_photos():
    out = []
    for name in sorted(os.listdir(PHOTO_DIR), reverse=True):
        if not name.endswith(".jpg") or not NAME_RE.match(name):
            continue
        st = os.stat(os.path.join(PHOTO_DIR, name))
        dng = name[:-4] + ".dng"
        out.append({"name": name, "bytes": st.st_size, "time": int(st.st_mtime),
                    "dng": dng if os.path.exists(os.path.join(PHOTO_DIR, dng)) else None})
    return out


CAM = Camera()
WEB_PASSWORD = ""


def tv_mode(requested=None):
    command = [TV_CONTROL]
    if requested is not None:
        command.append(str(requested))
    try:
        with TV_LOCK:
            result = subprocess.run(command, capture_output=True, text=True,
                                    errors="replace", timeout=5)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("Composite TV control: %s", e)
        raise RuntimeError("Composite TV control is unavailable") from e
    if result.returncode == 2:
        raise RuntimeError("Enable composite output in config.txt and reboot the Pi.")
    if result.returncode != 0:
        log.warning("Composite TV control: %s", result.stderr.strip())
        raise RuntimeError("The Pi firmware could not confirm the composite TV mode.")

    try:
        mode = int(result.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError) as e:
        raise RuntimeError("The Pi firmware did not report a composite TV mode.") from e
    modes = list(TV_MODES)
    next_mode = modes[(modes.index(mode) + 1) % len(modes)] if mode in TV_MODES else modes[0]
    return {
        "mode": TV_MODES.get(mode, f"Mode {mode}"),
        "next": {"id": next_mode, "name": TV_MODES[next_mode]},
    }


def screen_format():
    try:
        with TV_LOCK:
            result = subprocess.run([TV_CONTROL, "--screen-format"], capture_output=True,
                                    text=True, errors="replace", timeout=2)
        match = re.fullmatch(r"(\d{1,4}) (\d{1,4}) ([1-9][0-9]{0,3}:[1-9][0-9]{0,3})",
                             result.stdout.strip())
        if result.returncode == 0 and match:
            return int(match[1]), int(match[2]), match[3]
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("Screen display format: %s", e)
    return 0, 0, "1:1"


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "piwebcam/2.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def authorized(self):
        if not WEB_PASSWORD:
            return True
        hdr = self.headers.get("Authorization", "")
        if hdr.startswith("Basic "):
            try:
                pw = base64.b64decode(hdr[6:]).decode().partition(":")[2]
                if hmac.compare_digest(pw.encode(), WEB_PASSWORD.encode()):
                    return True
            except (ValueError, UnicodeDecodeError):
                pass
        self.send_response(HTTPStatus.UNAUTHORIZED)
        self.send_header("WWW-Authenticate", 'Basic realm="Pi Webcam"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def send_bytes(self, body, ctype, code=200, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, code=200):
        self.send_bytes(json.dumps(obj).encode(), "application/json", code)

    def send_file(self, path, ctype, download_name=None):
        try:
            size = os.path.getsize(path)
            f = open(path, "rb")
        except OSError:
            return self.send_json({"error": "not found"}, 404)
        with f:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            if download_name:
                self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
            self.end_headers()
            shutil.copyfileobj(f, self.wfile, 256 * 1024)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        if n > 65536:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def send_tv_mode(self, requested=None):
        try:
            result = tv_mode() if requested is None else CAM.switch_tv_mode(requested)
        except RuntimeError as e:
            return self.send_json({"error": str(e)}, 503)
        return self.send_json(result)

    def send_wifi(self, body=None):
        state = wifi_status()
        setup = state.get("mode") == "AP" and self.connection.getsockname()[0] == AP_ADDRESS
        if body is not None and not setup:
            return self.send_json({"error": "Join the Pi's setup hotspot to configure Wi-Fi."}, 409)
        if body is not None and (not isinstance(body, dict) or
                                 any(not isinstance(value, str) for value in body.values())):
            return self.send_json({"error": "Invalid Wi-Fi setup form."}, 400)
        cfg = load_config()
        result = {
            "setup": setup,
            "connected": (state.get("wpa_state") == "COMPLETED" and state.get("mode") != "AP"
                          and bool(state.get("ip_address"))),
            "ssid": state.get("ssid"),
            "ip": state.get("ip_address"),
            "hotspot": socket.gethostname()[:26] + "-setup",
            "saved": [cfg[f"WIFI_SSID_{n}"] for n in profile_numbers(cfg) if cfg[f"WIFI_SSID_{n}"]],
        }
        if not setup:
            return self.send_json(result)
        # Keep credential submission with the hotspot manager. The camera server
        # exposes it only to requests arriving through the hotspot address.
        connection = HTTPConnection(AP_ADDRESS, AP_PORT, timeout=6)
        try:
            if body is None:
                connection.request("GET", "/api/setup")
            else:
                connection.request("POST", "/api/setup", urlencode(body),
                                   {"Content-Type": "application/x-www-form-urlencoded"})
            response = connection.getresponse()
            result.update(json.loads(response.read()))
            return self.send_json(result, response.status)
        except (OSError, HTTPException, ValueError):
            return self.send_json({"error": "The Wi-Fi setup service is starting. Try again shortly."}, 503)
        finally:
            connection.close()

    def do_GET(self):
        if not self.authorized():
            return
        url = urlparse(self.path)
        path = url.path
        if path in ("/", "/index.html"):
            return self.send_file(os.path.join(STATIC_DIR, "index.html"), "text/html; charset=utf-8")
        if path == "/system.js":
            return self.send_file(os.path.join(STATIC_DIR, "system.js"), "text/javascript; charset=utf-8")
        if path == "/api/monitor":
            return self.send_json(snapshot(CAM.status()))
        if path == "/api/status":
            return self.send_json(CAM.status())
        if path == "/api/tv":
            return self.send_tv_mode()
        if path == "/api/wifi":
            return self.send_wifi()
        if path == "/api/photos":
            return self.send_json(list_photos())
        if path == "/api/log":
            text = "\n".join(LOG_LINES)
            try:
                dmesg = subprocess.run(["dmesg"], capture_output=True, timeout=5).stdout.decode(errors="replace")
                text += "\n\n--- kernel log (last 60 lines) ---\n" + "\n".join(dmesg.splitlines()[-60:])
            except (OSError, subprocess.TimeoutExpired):
                pass
            return self.send_bytes(text.encode(), "text/plain; charset=utf-8")
        if path == "/stream.mjpg":
            return self.stream()
        m = re.fullmatch(r"/(photos|thumbs)/([^/]+)", path)
        if m:
            name = unquote(m.group(2))
            if not NAME_RE.match(name):
                return self.send_json({"error": "bad name"}, 400)
            if m.group(1) == "thumbs":
                p = os.path.join(THUMB_DIR, name)
                if not os.path.exists(p):
                    save_thumb(name)
                if not os.path.exists(p):
                    p = os.path.join(PHOTO_DIR, name)
                return self.send_file(p, "image/jpeg")
            dl = "download" in parse_qs(url.query)
            ctype = "image/jpeg" if name.endswith(".jpg") else "image/x-adobe-dng"
            return self.send_file(os.path.join(PHOTO_DIR, name), ctype,
                                  name if dl or name.endswith(".dng") else None)
        self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        if not self.authorized():
            return
        path = urlparse(self.path).path
        if path == "/api/wifi":
            if self.headers.get_content_type() != "application/json":
                return self.send_json({"error": "Expected application/json"}, 415)
            try:
                body = self.read_json()
            except (ValueError, OverflowError):
                return self.send_json({"error": "Invalid JSON"}, 400)
            if body is None:
                return self.send_json({"error": "Invalid Wi-Fi setup form."}, 400)
            return self.send_wifi(body)
        if path == "/api/tv":
            if self.headers.get_content_type() != "application/json":
                return self.send_json({"error": "Expected application/json"}, 415)
            try:
                body = self.read_json()
            except (ValueError, OverflowError):
                return self.send_json({"error": "Invalid JSON"}, 400)
            requested = body.get("mode") if isinstance(body, dict) else None
            if type(requested) is not int or requested not in TV_MODES:
                return self.send_json({"error": "Invalid composite TV mode"}, 400)
            return self.send_tv_mode(requested)
        try:
            body = self.read_json()
            if path == "/api/mode":
                CAM.set_mode(body.get("mode"))
                st = CAM.status()
                return self.send_json(st, 500 if st["error"] else 200)
            if path == "/api/capture":
                return self.send_json(CAM.capture())
            if path == "/api/settings":
                if "webcam_orientation" in body and body["webcam_orientation"] not in WEBCAM_ORIENTATIONS:
                    return self.send_json({"error": "Invalid webcam orientation"}, 400)
                if "stream_resolution" in body:
                    size = body["stream_resolution"]
                    if not isinstance(size, str) or size not in STREAM_RESOLUTIONS:
                        return self.send_json({"error": "Invalid stream resolution"}, 400)
                return self.send_json(CAM.update_settings(body))
            if path == "/api/system":
                action = body.get("action")
                if action not in ("reboot", "poweroff"):
                    return self.send_json({"error": "bad action"}, 400)
                self.send_json({"ok": True})
                threading.Timer(1.0, lambda: subprocess.run([action])).start()
                return
        except Exception as e:  # noqa: BLE001
            log.exception("POST %s", path)
            return self.send_json({"error": str(e)}, 500)
        self.send_json({"error": "not found"}, 404)

    def do_DELETE(self):
        if not self.authorized():
            return
        m = re.fullmatch(r"/api/photos/([^/]+)", urlparse(self.path).path)
        if not m or not NAME_RE.match(unquote(m.group(1))):
            return self.send_json({"error": "bad name"}, 400)
        stem = unquote(m.group(1))[:-4]
        for p in (os.path.join(PHOTO_DIR, stem + ".jpg"), os.path.join(PHOTO_DIR, stem + ".dng"),
                  os.path.join(THUMB_DIR, stem + ".jpg")):
            try:
                os.remove(p)
            except FileNotFoundError:
                pass
        self.send_json({"ok": True})

    def stream(self):
        if CAM.mode != "photo":
            return self.send_json({"error": "Browser preview is available in Camera mode."}, 409)
        self.send_response(200)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=FRAME")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        fb = CAM.frames
        last = -1
        try:
            while CAM.mode in ("photo", "switching"):
                with fb.cond:
                    fb.cond.wait_for(lambda: fb.seq != last or CAM.mode not in ("photo", "switching"), timeout=5)
                    if CAM.mode not in ("photo", "switching"):
                        break
                    if fb.seq == last or fb.frame is None:
                        continue
                    frame, last = fb.frame, fb.seq
                self.wfile.write(b"--FRAME\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(frame))
                self.wfile.write(frame)
                self.wfile.write(b"\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    global WEB_PASSWORD
    handler = RingHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler, logging.StreamHandler()])
    os.makedirs(PHOTO_DIR, exist_ok=True)
    os.makedirs(THUMB_DIR, exist_ok=True)
    config = load_config()
    WEB_PASSWORD = config.get("WEB_PASSWORD", "")
    if config.get("START_MODE", "webcam").lower() == "camera":
        CAM.set_mode("photo")
    else:
        CAM.webcam.start(CAM.settings["webcam_orientation"])
    server = ThreadingHTTPServer(("", PORT), Handler)
    server.daemon_threads = True
    log.info("control page listening on port %d", PORT)
    def terminate(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate)
    try:
        server.serve_forever()
    finally:
        with CAM.lock:
            CAM._stop_preview()
            CAM._stop_screen()


if __name__ == "__main__":
    main()
