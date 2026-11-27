"""Persistent configuration (stored in %APPDATA%\\MatrixDeck\\config.json)."""
import copy
import json
import os
import threading

APP_NAME = "MatrixDeck"
APP_VERSION = "1.7.0"
MATRIX_W, MATRIX_H = 9, 34          # Framework 16 LED Matrix: 9 columns x 34 rows
KB_UNITS = 8                        # keyboard width measured in matrix-module widths
DECK_UNITS = KB_UNITS + 2           # the input deck fits the keyboard + 2 spacer slots

PORT_SLOTS = [
    ("L1", "Left - rear"), ("L2", "Left - middle"), ("L3", "Left - front"),
    ("R1", "Right - rear"), ("R2", "Right - middle"), ("R3", "Right - front"),
]


def resource_path(name):
    """File shipped next to the code (or inside the installed app's bundle)."""
    import sys
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def config_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, APP_NAME)
    os.makedirs(d, exist_ok=True)
    return d


def _w(uid, typ, name, x, y, w, h, rot=0, bright=100, opts=None, visible=True):
    return {"uid": uid, "type": typ, "name": name, "x": x, "y": y, "w": w, "h": h,
            "rotation": rot, "flip_h": False, "flip_v": False,
            "brightness": bright, "visible": visible, "opts": opts or {}}


DEFAULT_WIDGETS = [
    _w("w1", "battery", "Battery", 0, 0, 9, 1, bright=90, opts={"alert": True, "alert_threshold": 20, "alert_below": True}),
    _w("w2", "cpu", "CPU cores", 0, 2, 9, 8, bright=80, opts={"mode": "cores"}),
    _w("w3", "memory", "Memory", 0, 11, 9, 1, bright=70),
    _w("w4", "gpu", "GPU", 0, 13, 9, 5, bright=70, opts={"style": "graph"}),
    _w("w5", "temperature", "CPU temp", 0, 19, 9, 1, bright=70, opts={"alert": True, "alert_threshold": 90}),
    _w("w6", "clock", "Clock", 1, 22, 7, 11, bright=45),
    _w("w7", "spectrum", "Spectrum", 9, 0, 9, 16, bright=90),
    _w("w8", "waveform", "Waveform", 9, 17, 9, 17, rot=90, bright=80),
    _w("w9", "volume", "Volume popup", 9, 0, 9, 34, rot=270, bright=200),
    _w("w10", "brightness", "Brightness popup", 0, 0, 9, 34, rot=270, bright=200),
    _w("w11", "battery_overlay", "Battery popup", 0, 0, 9, 34, rot=270, bright=200),
    _w("w12", "usb_plug", "USB plug-in", 0, 0, 18, 34, bright=255),
    _w("w13", "charging", "Charging", 0, 0, 18, 34, bright=255),
]

DEFAULT_CONFIG = {
    "version": 1,
    "fps": 30,
    "transfer_mode": "auto",      # auto | greyscale | fast
    "bw_threshold": 24,
    "gamma": 1.8,
    "global_brightness": 160,
    "matrix_count": 2,
    "arrangement": ["M1", "KB", "M2"],
    "identify_on_displays_tab": True,
    "displays": {"known": {}},
    "widgets": DEFAULT_WIDGETS,
    "ports": {"map": {}, "charger_side": "auto"},
    "fan": {"max_rpm": [], "learned": []},
    "audio_enabled": True,
    "start_with_windows": False,
    "start_minimized": True,
    "close_to_tray": True,
    "keyboard": {
        "enabled": True,
        "device_path": "",
        "apply_on_start": True,
        "brightness": 128,
        "effect": 1,
        "speed": 128,
        "hue": 0,
        "sat": 255,
        "battery_limit": False,
        "battery_brightness": 40,
        "profiles": {},
    },
}


def _merge(defaults, data):
    out = copy.deepcopy(defaults)
    for k, v in (data or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("known", "map", "profiles", "max_rpm", "learned"):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, path=None):
        self.path = path or os.path.join(config_dir(), "config.json")
        self.lock = threading.RLock()
        self._timer = None
        data = {}
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                # keep a copy of a broken file instead of silently losing it
                try:
                    os.replace(self.path, self.path + ".broken")
                except OSError:
                    pass
        self.data = _merge(DEFAULT_CONFIG, data)

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v

    def get(self, k, d=None):
        return self.data.get(k, d)

    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
            os.replace(tmp, self.path)

    def save_soon(self, delay=0.8):
        """Debounced save so dragging sliders doesn't hammer the disk."""
        with self.lock:
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(delay, self.save)
            self._timer.daemon = True
            self._timer.start()

    def matrix_order(self):
        """Matrix IDs in physical left-to-right order, limited to matrix_count."""
        ids = [int(t[1:]) for t in self.data["arrangement"] if t.startswith("M")]
        return ids[: int(self.data["matrix_count"])]

    def canvas_width(self):
        return MATRIX_W * int(self.data["matrix_count"])
