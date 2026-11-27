"""Framework 16 keyboard / macropad / numpad lighting over the QMK VIA raw-HID protocol.

Framework's input modules run QMK with VIA enabled, so lighting can be driven
offline through the raw HID interface (usage page 0xFF60, usage 0x61, 32-byte reports).
Channels: 3 = RGB Matrix (RGB keyboard / macropad), 2 = RGBLight, 1 = white backlight.
"""
import logging
import queue
import threading
import time

try:
    import hid
except ImportError:  # pragma: no cover
    hid = None

log = logging.getLogger(__name__)

FW_VID = 0x32AC
USAGE_PAGE, USAGE = 0xFF60, 0x61

ID_GET_PROTOCOL = 0x01
ID_SET_VALUE, ID_GET_VALUE, ID_SAVE = 0x07, 0x08, 0x09
ID_UNHANDLED = 0xFF
CH_BACKLIGHT, CH_RGBLIGHT, CH_RGB_MATRIX = 1, 2, 3
V_BRIGHTNESS, V_EFFECT, V_SPEED, V_COLOR = 1, 2, 3, 4

# QMK RGB Matrix effect order when all effects are compiled in. The exact list
# depends on the firmware build, so the UI shows the number alongside the name.
EFFECT_NAMES = [
    "Off", "Solid color", "Alphas / mods", "Gradient up-down", "Gradient left-right", "Breathing",
    "Band saturation", "Band value", "Pinwheel saturation", "Pinwheel value", "Spiral saturation",
    "Spiral value", "Cycle all", "Cycle left-right", "Cycle up-down", "Cycle out-in", "Cycle out-in dual",
    "Rainbow chevron", "Cycle pinwheel", "Cycle spiral", "Dual beacon", "Rainbow beacon",
    "Rainbow pinwheels", "Flower blooming", "Raindrops", "Jellybean raindrops", "Hue breathing",
    "Hue pendulum", "Hue wave", "Pixel fractal", "Pixel flow", "Pixel rain", "Typing heatmap",
    "Digital rain", "Reactive simple", "Reactive", "Reactive wide", "Reactive multi-wide",
    "Reactive cross", "Reactive multi-cross", "Reactive nexus", "Reactive multi-nexus", "Splash",
    "Multi-splash", "Solid splash", "Solid multi-splash", "Starlight", "Starlight dual hue",
    "Starlight dual sat", "Riverflow",
]


def list_devices():
    if hid is None:
        return []
    out, seen = [], set()
    try:
        for d in hid.enumerate(FW_VID, 0):
            if d.get("usage_page") == USAGE_PAGE and d.get("usage") == USAGE:
                p = d["path"]
                if p in seen:
                    continue
                seen.add(p)
                out.append({"path": p.decode() if isinstance(p, bytes) else p,
                            "raw_path": p,
                            "name": d.get("product_string") or f"Framework module {d['product_id']:04X}",
                            "pid": d["product_id"]})
    except Exception as e:
        log.warning("hid enumerate failed: %s", e)
    return out


class ViaDevice:
    def __init__(self, info):
        self.info = info
        self.dev = None
        self.channel = None
        self.protocol = None

    def open(self):
        self.dev = hid.device()
        self.dev.open_path(self.info["raw_path"])
        r = self.xfer([ID_GET_PROTOCOL])
        if r and r[0] == ID_GET_PROTOCOL:
            self.protocol = (r[1] << 8) | r[2]
        for ch in (CH_RGB_MATRIX, CH_RGBLIGHT, CH_BACKLIGHT):
            r = self.xfer([ID_GET_VALUE, ch, V_BRIGHTNESS])
            if r and r[0] != ID_UNHANDLED:
                self.channel = ch
                break

    def close(self):
        try:
            if self.dev:
                self.dev.close()
        except Exception:
            pass
        self.dev = None

    def xfer(self, data):
        pkt = bytes(data) + bytes(32 - len(data))
        self.dev.write(b"\x00" + pkt)        # report id 0 + 32 bytes
        r = self.dev.read(32, 500)
        return bytes(r) if r else b""

    @property
    def is_rgb(self):
        return self.channel in (CH_RGB_MATRIX, CH_RGBLIGHT)

    def get(self):
        ch = self.channel
        s = {}
        r = self.xfer([ID_GET_VALUE, ch, V_BRIGHTNESS]); s["brightness"] = r[3]
        if self.is_rgb:
            r = self.xfer([ID_GET_VALUE, ch, V_EFFECT]); s["effect"] = r[3]
            r = self.xfer([ID_GET_VALUE, ch, V_SPEED]); s["speed"] = r[3]
            r = self.xfer([ID_GET_VALUE, ch, V_COLOR]); s["hue"], s["sat"] = r[3], r[4]
        return s

    def set(self, s):
        ch = self.channel
        if self.is_rgb:
            self.xfer([ID_SET_VALUE, ch, V_EFFECT, int(s["effect"]) & 0xFF])
            self.xfer([ID_SET_VALUE, ch, V_SPEED, int(s["speed"]) & 0xFF])
            self.xfer([ID_SET_VALUE, ch, V_COLOR, int(s["hue"]) & 0xFF, int(s["sat"]) & 0xFF])
        self.xfer([ID_SET_VALUE, ch, V_BRIGHTNESS, int(s["brightness"]) & 0xFF])

    def save(self):
        self.xfer([ID_SAVE, self.channel])


class KeyboardService:
    """Owns the HID connection on a worker thread so the UI never blocks."""

    def __init__(self, cfg, hub, notify=None):
        self.cfg, self.hub = cfg, hub
        self.notify = notify or (lambda *a: None)
        self.q = queue.Queue()
        self.dev = None
        self.devices = []
        self.status = "Not connected" if hid else "hidapi not installed"
        self._stop = False
        self._last_plugged = None

    def start(self):
        threading.Thread(target=self._run, name="keyboard", daemon=True).start()

    def stop(self):
        self._stop = True
        self.q.put(None)

    # --- public API (thread-safe)
    def apply(self):
        self.q.put(("apply",))

    def save_to_keyboard(self):
        self.q.put(("save",))

    def read_back(self):
        self.q.put(("read",))

    def select(self, path):
        self.cfg["keyboard"]["device_path"] = path
        self.q.put(("select",))

    def effective(self):
        k = self.cfg["keyboard"]
        s = {key: k[key] for key in ("brightness", "effect", "speed", "hue", "sat")}
        if k.get("battery_limit") and self.hub.plugged is False:
            s["brightness"] = min(s["brightness"], int(k.get("battery_brightness", 40)))
        return s

    # --- worker
    def _connect(self):
        if self.dev:
            self.dev.close()
            self.dev = None
        want = self.cfg["keyboard"].get("device_path")
        cands = [d for d in self.devices if d["path"] == want] or self.devices
        # prefer an RGB-capable module
        for info in cands:
            try:
                d = ViaDevice(info)
                d.open()
            except Exception as e:
                log.info("open %s failed: %s", info["name"], e)
                continue
            if d.channel is None:
                d.close()
                continue
            self.dev = d
            kind = {3: "RGB Matrix", 2: "RGB Light", 1: "white backlight"}[d.channel]
            self.status = f"Connected: {info['name']} ({kind}, VIA protocol {d.protocol})"
            self.cfg["keyboard"]["device_path"] = info["path"]
            return True
        self.status = "No VIA-capable Framework keyboard found" if self.devices else "No Framework keyboard found"
        return False

    def _run(self):
        if hid is None:
            return
        last_enum = 0
        first = True
        while not self._stop:
            try:
                item = self.q.get(timeout=1.0)
            except queue.Empty:
                item = ("tick",)
            if item is None:
                break
            try:
                now = time.monotonic()
                if now - last_enum > 5 or item[0] == "select":
                    last_enum = now
                    self.devices = list_devices()
                    paths_now = {d["path"] for d in self.devices}
                    if item[0] == "select" or self.dev is None or self.dev.info["path"] not in paths_now:
                        # (re)connected: restore the saved look, e.g. after the module was re-seated
                        if self._connect() and (item[0] == "select" or self.cfg["keyboard"].get("apply_on_start")):
                            self.dev.set(self.effective())
                    self.notify("kb_status")
                if not self.dev:
                    continue
                plugged = self.hub.plugged
                if plugged != self._last_plugged and self.cfg["keyboard"].get("battery_limit"):
                    if self._last_plugged is not None:
                        self.dev.set(self.effective())
                self._last_plugged = plugged
                if item[0] == "apply":
                    # collapse a burst of slider moves into one write
                    while not self.q.empty():
                        nxt = self.q.queue[0]
                        if nxt and nxt[0] == "apply":
                            self.q.get_nowait()
                        else:
                            break
                    self.dev.set(self.effective())
                elif item[0] == "save":
                    self.dev.set(self.effective())
                    self.dev.save()
                    self.notify("kb_saved")
                elif item[0] == "read":
                    s = self.dev.get()
                    self.cfg["keyboard"].update(s)
                    self.notify("kb_read")
            except Exception as e:
                log.warning("keyboard error: %s", e)
                self.status = f"Keyboard error: {e}"
                if self.dev:
                    self.dev.close()
                self.dev = None
                self.notify("kb_status")
