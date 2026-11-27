"""Widget renderers.

A widget draws into a float array of its *content* size (before rotation).
Values are 0..255 intensity; the engine then rotates/flips it into place,
scales it by the widget's own brightness, and composites it.

OPTIONS entries: (key, label, kind, default, extra)
    kind: "bool" | "int" | "float" | "choice";  extra: (min, max, step) or [choices]
"""
import collections
import datetime
import math
import time

import numpy as np

from font import draw_text, text_width
from sensors import ENGINE_GROUPS, SLOT_ROWS

REGISTRY = {}


def register(cls):
    REGISTRY[cls.TYPE] = cls
    return cls


ALERT_OPTIONS = [
    ("alert", "Alert enabled", "bool", False, None),
    ("alert_threshold", "Alert threshold", "int", 90, (0, 150, 1)),
    ("alert_below", "Alert when BELOW threshold", "bool", False, None),
    ("alert_brightness", "Alert brightness", "int", 255, (0, 255, 5)),
    ("alert_blink", "Blink on alert", "bool", True, None),
]


def fill_bar(img, frac, level=255.0):
    """Fill content columns left->right, with an anti-aliased last column."""
    h, w = img.shape
    n = max(0.0, min(1.0, frac)) * w
    full = int(n)
    img[:, :full] = level
    if full < w:
        img[:, full] = max(img[0, full], level * (n - full))


def fill_col(img, x0, x1, frac, level=255.0):
    """Vertical bar growing upward between columns x0..x1 (exclusive)."""
    h = img.shape[0]
    n = max(0.0, min(1.0, frac)) * h
    full = int(n)
    if full:
        img[h - full:, x0:x1] = level
    if full < h:
        img[h - full - 1, x0:x1] = level * (n - full)


def no_data(img):
    img[:, ::2] = 0
    img[img.shape[0] // 2, ::3] = 40


class Widget:
    TYPE = "base"
    LABEL = "Widget"
    MIN = (1, 1)            # minimum content size (length, thickness)
    DEFAULT = (9, 4)
    OVERLAY = False
    CANVAS_SPACE = False    # draws in whole-canvas coordinates (ignores rotation)
    AUDIO = False
    TEST_EVENT = None
    OPTIONS = []

    def __init__(self):
        self.state = {}

    def opt(self, cfg, key):
        o = cfg.get("opts") or {}
        if key in o:
            return o[key]
        for entry in self.OPTIONS:
            if entry[0] == key:
                return entry[3]
        return None

    def alpha(self, ctx, cfg):
        return 1.0

    def level(self, ctx, cfg):
        return float(cfg.get("brightness", 100))

    def render(self, ctx, cfg, w, h):
        return np.zeros((h, w), np.float32)

    def upright(self, ctx, cfg, img, level):
        """Optional: draw on the already rotated image (for readable numbers)."""


# ======================================================================== meters
class MeterWidget(Widget):
    OPTIONS = [
        ("style", "Style", "choice", "bar", ["bar", "graph"]),
        ("interval", "Graph step (s)", "float", 0.5, (0.1, 10, 0.1)),
        ("track", "Dim background track", "bool", True, None),
    ] + ALERT_OPTIONS

    def raw(self, ctx):
        return None

    def value_for(self, ctx, cfg):
        return self.raw(ctx)

    def _render_multi(self, ctx, cfg, w, h, vals):
        """vals: [(key, percent)] -> side-by-side bars, or one scrolling strip per item
        (style 'graph'), in the given order."""
        img = np.zeros((h, w), np.float32)
        if self.opt(cfg, "style") == "graph":
            hist = self.state.setdefault("ehist", {})
            step = ctx.t - self.state.get("elast", 0) >= float(self.opt(cfg, "interval"))
            if step:
                self.state["elast"] = ctx.t
            rows = np.array_split(np.arange(h), len(vals))
            for i, ((g, v), rr) in enumerate(zip(vals, rows)):
                if not len(rr):
                    continue
                dq = hist.get(g)
                if dq is None or dq.maxlen != w:
                    dq = hist[g] = collections.deque(dq or [], maxlen=w)
                if step or not dq:
                    dq.append(v / 100.0)
                strip = img[rr[0]:rr[-1] + 1]
                gap = self.opt(cfg, "gap") and len(rr) >= 2 and i < len(vals) - 1
                if gap:
                    strip = strip[:-1]
                level = 140.0 if self.opt(cfg, "alternate") and i % 2 else 255.0
                off = w - len(dq)
                for k, f in enumerate(dq):
                    fill_col(strip, off + k, off + k + 1, f, level)
        else:
            draw_columns(img, [v / 100.0 for _, v in vals], self.opt(cfg, "gap"),
                         self.opt(cfg, "track"), self.opt(cfg, "alternate"))
        return img

    def frac(self, ctx, cfg, v):
        return v / 100.0

    def _alert(self, ctx, cfg):
        if not self.opt(cfg, "alert"):
            return False
        v = self.value_for(ctx, cfg)
        if v is None:
            return False
        thr = self.opt(cfg, "alert_threshold")
        return v < thr if self.opt(cfg, "alert_below") else v > thr

    def level(self, ctx, cfg):
        base = float(cfg.get("brightness", 100))
        if self._alert(ctx, cfg):
            hi = float(self.opt(cfg, "alert_brightness"))
            if self.opt(cfg, "alert_blink") and int(ctx.t * 2.5) % 2:
                return base * 0.35
            return hi
        return base

    def render(self, ctx, cfg, w, h):
        img = np.zeros((h, w), np.float32)
        v = self.value_for(ctx, cfg)
        if v is None:
            no_data(img)
            return img
        f = self.frac(ctx, cfg, v)
        if self.opt(cfg, "style") == "graph":
            hist = self.state.get("hist")
            if hist is None or hist.maxlen != w:
                hist = collections.deque(hist or [], maxlen=w)
                self.state["hist"] = hist
            if ctx.t - self.state.get("last", 0) >= float(self.opt(cfg, "interval")) or not hist:
                hist.append(f)
                self.state["last"] = ctx.t
            off = w - len(hist)
            for i, val in enumerate(hist):
                fill_col(img, off + i, off + i + 1, val)
        else:
            if self.opt(cfg, "track"):
                img[:] = 22
            fill_bar(img, f)
        return img


@register
class BatteryWidget(MeterWidget):
    TYPE, LABEL, MIN, DEFAULT = "battery", "Battery level", (6, 1), (9, 1)

    def raw(self, ctx):
        return ctx.hub.battery

    def render(self, ctx, cfg, w, h):
        img = super().render(ctx, cfg, w, h)
        if ctx.hub.plugged and ctx.hub.battery is not None and self.opt(cfg, "style") == "bar":
            # charging shimmer travelling along the filled part
            n = int(ctx.hub.battery / 100 * w)
            if n > 0:
                p = int(ctx.t * 8) % (n + 3)
                if p < n:
                    img[:, p] *= 0.35
        return img


@register
class CpuWidget(MeterWidget):
    TYPE, LABEL, MIN, DEFAULT = "cpu", "CPU load", (1, 3), (9, 8)
    OPTIONS = [("mode", "Show", "choice", "total", ["total", "cores", "threads"]),
               ("gap", "Gap between bars", "bool", True, None)] + MeterWidget.OPTIONS

    def raw(self, ctx):
        return ctx.hub.cpu_total

    def render(self, ctx, cfg, w, h):
        mode = self.opt(cfg, "mode")
        if mode == "total":
            return super().render(ctx, cfg, w, h)
        vals = ctx.hub.cpu_physical if mode == "cores" else ctx.hub.cpu_logical
        img = np.zeros((h, w), np.float32)
        if not vals:
            no_data(img)
            return img
        vals = list(vals)
        if len(vals) > w:     # more cores than columns: average groups
            groups = np.array_split(np.array(vals), w)
            vals = [g.mean() for g in groups]
        n = len(vals)
        slot = w / n
        for i, v in enumerate(vals):
            x0, x1 = int(round(i * slot)), int(round((i + 1) * slot))
            if self.opt(cfg, "gap") and x1 - x0 >= 2:
                x1 -= 1
            if self.opt(cfg, "track"):
                img[:, x0:x1] = 14
            fill_col(img, x0, x1, v / 100.0)
        return img


@register
class MemoryWidget(MeterWidget):
    TYPE, LABEL, MIN, DEFAULT = "memory", "Memory usage", (3, 1), (9, 1)

    def raw(self, ctx):
        return ctx.hub.mem


def draw_columns(img, vals, gap=True, track=True, alternate=False):
    """Side-by-side vertical bars (fractions 0..1) filling the content width."""
    h, w = img.shape
    vals = list(vals)
    if len(vals) > w:
        vals = [g.mean() for g in np.array_split(np.array(vals, float), w)]
    n = len(vals)
    slot = w / n
    for i, v in enumerate(vals):
        x0, x1 = int(round(i * slot)), int(round((i + 1) * slot))
        if gap and x1 - x0 >= 2:
            x1 -= 1
        level = 140.0 if alternate and i % 2 else 255.0
        if track:
            img[:, x0:x1] = 14
        fill_col(img, x0, x1, v, level)


@register
class GpuWidget(MeterWidget):
    TYPE, LABEL, MIN, DEFAULT = "gpu", "GPU usage", (3, 1), (9, 4)
    OPTIONS = [
        ("mode", "Show", "choice", "combined", ["combined", "per engine"]),
        ("engines", "Engine types (order)", "order", ["3D", "Compute", "Video decode", "Video encode", "Copy"],
         ENGINE_GROUPS),
        ("adapter", "GPU", "choice", "busiest", ["busiest", "GPU 0", "GPU 1", "GPU 2"]),
        ("gap", "Gap between bars", "bool", True, None),
        ("alternate", "Dim every other bar", "bool", False, None),
    ] + MeterWidget.OPTIONS

    def engine_values(self, ctx, cfg):
        ads = ctx.hub.gpu_by_index
        if not ads:
            return None
        sel = self.opt(cfg, "adapter")
        if sel == "busiest":
            src = {g: max(a.get(g, 0.0) for a in ads) for g in ENGINE_GROUPS}
        else:
            i = int(str(sel).split()[-1])
            if i >= len(ads):
                return None
            src = ads[i]
        order = [g for g in (self.opt(cfg, "engines") or []) if g in ENGINE_GROUPS]
        return [(g, src.get(g, 0.0)) for g in order]

    def value_for(self, ctx, cfg):
        vals = self.engine_values(ctx, cfg)
        if not vals:
            return None
        return max(v for _, v in vals)     # combined = busiest selected engine

    def render(self, ctx, cfg, w, h):
        if self.opt(cfg, "mode") != "per engine":
            return super().render(ctx, cfg, w, h)
        vals = self.engine_values(ctx, cfg)
        if not vals:
            img = np.zeros((h, w), np.float32)
            no_data(img)
            return img
        return self._render_multi(ctx, cfg, w, h, vals)


@register
class FanWidget(MeterWidget):
    TYPE, LABEL, MIN, DEFAULT = "fan", "Fan speed", (3, 1), (9, 5)
    OPTIONS = [
        ("mode", "Show", "choice", "combined", ["combined", "per fan"]),
        ("fans", "Fans", "choice", "all", ["all", "Fan 1", "Fan 2"]),
        ("style", "Style", "choice", "bar", ["bar", "graph", "spin"]),
        ("interval", "Graph step (s)", "float", 0.5, (0.1, 10, 0.1)),
        ("track", "Dim background track", "bool", True, None),
        ("number", "Show percentage (bar/graph)", "bool", False, None),
        ("spin_speed", "Spin at 100% (turns/s)", "float", 1.5, (0.2, 4, 0.1)),
        ("blades", "Fan blades", "int", 3, (2, 6, 1)),
        ("gap", "Gap between fans", "bool", True, None),
        ("alternate", "Dim every other fan", "bool", False, None),
    ] + ALERT_OPTIONS

    def fan_values(self, ctx, cfg):
        pcts = ctx.hub.fan_pct
        if not pcts:
            return None
        sel = self.opt(cfg, "fans")
        vals = [(f"Fan {i + 1}", p) for i, p in enumerate(pcts) if p is not None]
        if sel != "all":
            vals = [v for v in vals if v[0] == sel]
        return vals or None

    def value_for(self, ctx, cfg):
        vals = self.fan_values(ctx, cfg)
        return max(v for _, v in vals) if vals else None

    def render(self, ctx, cfg, w, h):
        vals = self.fan_values(ctx, cfg)
        if not vals:
            img = np.zeros((h, w), np.float32)
            no_data(img)
            return img
        per = self.opt(cfg, "mode") == "per fan"
        if self.opt(cfg, "style") == "spin":
            return self._render_spin(ctx, cfg, w, h, vals if per else [("all", max(v for _, v in vals))])
        if per:
            return self._render_multi(ctx, cfg, w, h, vals)
        return super().render(ctx, cfg, w, h)

    def _render_spin(self, ctx, cfg, w, h, vals):
        img = np.zeros((h, w), np.float32)
        last = self.state.get("t")
        dt = 0.0 if last is None else min(0.2, max(0.0, ctx.t - last))
        self.state["t"] = ctx.t
        angles = self.state.setdefault("ang", {})
        blades = max(2, int(self.opt(cfg, "blades")))
        sector = 2 * math.pi / blades
        n = len(vals)
        vertical = h > w                       # several fans: split along the longer side
        parts = np.array_split(np.arange(h if vertical else w), n)
        for i, ((key, pct), pp) in enumerate(zip(vals, parts)):
            if not len(pp):
                continue
            a0, a1 = pp[0], pp[-1] + 1
            if self.opt(cfg, "gap") and n > 1 and i < n - 1 and a1 - a0 >= 4:
                a1 -= 1
            ph, pw = (a1 - a0, w) if vertical else (h, a1 - a0)
            th = angles.get(key, 0.0) + dt * 2 * math.pi * float(self.opt(cfg, "spin_speed")) * pct / 100.0
            angles[key] = th % (2 * math.pi)
            yy, xx = np.mgrid[0:ph, 0:pw]
            dx, dy = xx - (pw - 1) / 2.0, yy - (ph - 1) / 2.0
            r = np.hypot(dx, dy)
            radius = min(pw, ph) / 2.0
            phase = np.mod(np.arctan2(dy, dx) - th + r * 0.35, sector)      # slightly swept blades
            blade = (phase < sector * 0.42) & (r <= radius) & (r >= 0.7)
            level = 140.0 if self.opt(cfg, "alternate") and i % 2 else 255.0
            panel = np.where(blade, level * np.clip(radius + 0.5 - r, 0.35, 1.0), 0.0)
            panel[r < 0.75] = level                                          # hub
            if self.opt(cfg, "track"):
                ring = (np.abs(r - radius) < 0.5) & ~blade
                panel[ring] = np.maximum(panel[ring], 18)
            if vertical:
                img[a0:a1, :] = panel
            else:
                img[:, a0:a1] = panel
        return img

    def upright(self, ctx, cfg, img, level):
        if not self.opt(cfg, "number") or self.opt(cfg, "style") == "spin" or self.opt(cfg, "mode") == "per fan":
            return
        v = self.value_for(ctx, cfg)
        if v is None:
            return
        txt = str(int(round(v)))
        h, w = img.shape
        tw = text_width(txt)
        if tw <= w and h >= 5:
            draw_text(img, txt, (w - tw) // 2, (h - 5) // 2, level, mode="invert")


@register
class TempWidget(MeterWidget):
    TYPE, LABEL, MIN, DEFAULT = "temperature", "Temperature", (3, 1), (9, 1)
    OPTIONS = [("t_min", "Scale min (°C)", "int", 35, (0, 120, 1)),
               ("t_max", "Scale max (°C)", "int", 100, (10, 130, 1))] + MeterWidget.OPTIONS

    def raw(self, ctx):
        return ctx.hub.temp

    def frac(self, ctx, cfg, v):
        lo, hi = self.opt(cfg, "t_min"), self.opt(cfg, "t_max")
        return (v - lo) / max(1, hi - lo)


# ======================================================================== audio
@register
class WaveformWidget(Widget):
    TYPE, LABEL, MIN, DEFAULT, AUDIO = "waveform", "Audio waveform", (4, 3), (9, 9), True
    OPTIONS = [
        ("mode", "Mode", "choice", "scroll", ["scroll", "scope"]),
        ("gain", "Gain", "float", 2.5, (0.5, 20, 0.5)),
        ("rate", "Scroll speed (columns/s)", "int", 25, (2, 60, 1)),
        ("mirror", "Mirror around centre", "bool", True, None),
    ]

    def render(self, ctx, cfg, w, h):
        img = np.zeros((h, w), np.float32)
        audio = ctx.hub.audio
        gain = float(self.opt(cfg, "gain"))
        if self.opt(cfg, "mode") == "scope":
            s = audio.latest(w * 16).reshape(w, 16).mean(axis=1) * gain
            prev = None
            for x, v in enumerate(s):
                y = int(round((h - 1) / 2 - np.clip(v, -1, 1) * (h - 1) / 2))
                lo, hi = (y, y) if prev is None else (min(y, prev), max(y, prev))
                img[lo:hi + 1, x] = 255
                prev = y
            return img
        hist = self.state.get("hist")
        if hist is None or hist.maxlen != w:
            hist = collections.deque([0.0] * w, maxlen=w)
            self.state["hist"] = hist
            self.state["ctr"] = audio.count
            self.state["last"] = ctx.t
        rate = int(self.opt(cfg, "rate"))
        due = int((ctx.t - self.state["last"]) * rate)
        if due > 0:
            self.state["last"] += due / rate
            samples, self.state["ctr"] = audio.since(self.state["ctr"])
            if time.monotonic() - audio.last_cb > 0.3:
                samples = np.zeros(0, np.float32)
            chunks = np.array_split(samples, due) if len(samples) else [np.zeros(1)] * due
            for c in chunks[-w:]:
                hist.append(float(np.abs(c).max()) if len(c) else 0.0)
        mirror = self.opt(cfg, "mirror")
        for x, a in enumerate(hist):
            a = min(1.0, a * gain)
            if mirror:
                half = a * h / 2
                c = h / 2
                for y in range(h):
                    d = abs(y + 0.5 - c)
                    if d <= half:
                        img[y, x] = 255
                    elif d - half < 1:
                        img[y, x] = 255 * (1 - (d - half))
            else:
                fill_col(img, x, x + 1, a)
        return img


@register
class SpectrumWidget(Widget):
    TYPE, LABEL, MIN, DEFAULT, AUDIO = "spectrum", "Audio spectrum", (3, 3), (9, 12), True
    OPTIONS = [
        ("gain", "Gain (dB)", "int", 6, (-20, 40, 1)),
        ("floor", "Floor (dB)", "int", -60, (-100, -20, 1)),
        ("fall", "Fall speed", "float", 2.5, (0.2, 10, 0.1)),
        ("peaks", "Peak dots", "bool", True, None),
        ("f_min", "Lowest frequency (Hz)", "int", 40, (20, 1000, 10)),
        ("f_max", "Highest frequency (Hz)", "int", 16000, (2000, 22000, 500)),
        ("center", "Centered bars", "bool", False, None),
    ]

    def render(self, ctx, cfg, w, h):
        img = np.zeros((h, w), np.float32)
        audio = ctx.hub.audio
        n = 2048
        x = audio.latest(n)
        win = np.hanning(n)
        mag = np.abs(np.fft.rfft(x * win)) * 2 / win.sum()
        freqs = np.fft.rfftfreq(n, 1.0 / max(1, audio.rate))
        edges = np.geomspace(float(self.opt(cfg, "f_min")), float(self.opt(cfg, "f_max")), w + 1)
        floor = float(self.opt(cfg, "floor"))
        gain = float(self.opt(cfg, "gain"))
        bands = np.zeros(w)
        for i in range(w):
            sel = mag[(freqs >= edges[i]) & (freqs < edges[i + 1])]
            if not len(sel):   # band narrower than a bin: nearest bin
                sel = mag[[min(len(mag) - 1, int(np.searchsorted(freqs, edges[i])))]]
            db = 20 * np.log10(sel.max() + 1e-9) + gain
            bands[i] = np.clip((db - floor) / -floor, 0, 1)
        dt = ctx.dt
        val = self.state.get("val")
        peak = self.state.get("peak")
        if val is None or len(val) != w:
            val, peak = np.zeros(w), np.zeros(w)
        fall = float(self.opt(cfg, "fall"))
        val = np.maximum(bands, val - fall * dt)
        peak = np.maximum(val, peak - fall * 0.3 * dt)
        self.state["val"], self.state["peak"] = val, peak
        for i in range(w):
            if self.opt(cfg, "center"):
                half = val[i] * h / 2
                c = h / 2
                lo, hi = int(c - half), int(math.ceil(c + half))
                img[max(0, lo):min(h, hi), i] = 255
            else:
                fill_col(img, i, i + 1, val[i])
                if self.opt(cfg, "peaks") and peak[i] > 0.05:
                    py = h - 1 - int(peak[i] * (h - 1))
                    img[py, i] = max(img[py, i], 160)
        return img


# ======================================================================== clock
@register
class ClockWidget(Widget):
    TYPE, LABEL, MIN, DEFAULT = "clock", "Clock", (7, 5), (7, 11)
    OPTIONS = [("h24", "24-hour", "bool", True, None), ("blink", "Blink colon", "bool", True, None)]

    def render(self, ctx, cfg, w, h):
        img = np.zeros((h, w), np.float32)
        now = datetime.datetime.now()
        hh = now.hour if self.opt(cfg, "h24") else (now.hour % 12 or 12)
        H, M = f"{hh:02d}", f"{now.minute:02d}"
        colon = ":" if (not self.opt(cfg, "blink") or now.second % 2 == 0) else " "
        one = H + colon + M
        if text_width(one) <= w:
            draw_text(img, one, (w - text_width(one)) // 2, (h - 5) // 2, 255)
        elif h >= 11:
            draw_text(img, H, (w - text_width(H)) // 2, (h - 11) // 2, 255)
            draw_text(img, M, (w - text_width(M)) // 2, (h - 11) // 2 + 6, 255)
        else:
            draw_text(img, H, (w - text_width(H)) // 2, (h - 5) // 2, 255)
        return img


# ======================================================================== pop-up overlays
class OverlayWidget(Widget):
    OVERLAY = True
    MIN, DEFAULT = (6, 1), (34, 9)
    EVENT = None
    OPTIONS = [
        ("fade_in", "Fade in (s)", "float", 0.25, (0.0, 5, 0.05)),
        ("hold", "Visible for (s)", "float", 2.0, (0.2, 20, 0.1)),
        ("fade", "Fade out (s)", "float", 1.0, (0.0, 10, 0.1)),
        ("number", "Show number", "bool", True, None),
        ("track", "Dim background track", "bool", True, None),
        ("always", "Always visible", "bool", False, None),
    ]

    def value(self, ctx):
        return None

    def alpha(self, ctx, cfg):
        """Persistent fade level (called once per frame by the engine).

        A new event never restarts the animation: it only pushes back the moment
        the pop-up starts fading out. While shown it ramps up towards fully
        visible; after the hold time it ramps down from wherever it currently is,
        and a new event during the fade-out ramps it back up smoothly."""
        if self.opt(cfg, "always"):
            self.state["a"] = 1.0
            return 1.0
        a = self.state.get("a", 0.0)
        last_t = self.state.get("t")
        self.state["t"] = ctx.t
        step = 0.0 if last_t is None else min(0.1, max(0.0, ctx.t - last_t))
        ev = ctx.hub.events.get(self.EVENT, -1e9)
        hold = float(self.opt(cfg, "hold"))
        # the visible window only ever grows: a re-scheduled (future) event can't cut short
        # a pop-up that is already showing
        until = self.state.get("until", -1e9)
        if ev <= ctx.t:
            until = max(until, ev + hold)
        self.state["until"] = until
        showing = ctx.t < until
        if showing:
            fi = float(self.opt(cfg, "fade_in"))
            a = 1.0 if fi <= 0 else min(1.0, a + step / fi)
        else:
            fo = float(self.opt(cfg, "fade"))
            a = 0.0 if fo <= 0 else max(0.0, a - step / fo)
        self.state["a"] = a
        # ease so the ends of the fade look soft on the LEDs
        return a * a * (3 - 2 * a)

    def render(self, ctx, cfg, w, h):
        img = np.zeros((h, w), np.float32)
        v = self.value(ctx)
        if v is None:
            no_data(img)
            return img
        if self.opt(cfg, "track"):
            img[:] = 25
        fill_bar(img, v / 100.0, 90 if self.dimmed(ctx) else 255)
        return img

    def dimmed(self, ctx):
        return False

    def label(self, ctx):
        v = self.value(ctx)
        return None if v is None else str(int(round(v)))

    def upright(self, ctx, cfg, img, level):
        if not self.opt(cfg, "number"):
            return
        txt = self.label(ctx)
        if not txt:
            return
        h, w = img.shape
        tw = text_width(txt)
        if tw <= w and h >= 5:
            draw_text(img, txt, (w - tw) // 2, (h - 5) // 2, level, mode="invert")


@register
class VolumeOverlay(OverlayWidget):
    TYPE, LABEL, EVENT, TEST_EVENT = "volume", "Volume pop-up", "volume", "volume"

    def value(self, ctx):
        return ctx.hub.volume

    def dimmed(self, ctx):
        return ctx.hub.muted

    def label(self, ctx):
        return "X" if ctx.hub.muted else super().label(ctx)


@register
class BrightnessOverlay(OverlayWidget):
    TYPE, LABEL, EVENT, TEST_EVENT = "brightness", "Brightness pop-up", "brightness", "brightness"

    def value(self, ctx):
        return ctx.hub.brightness


@register
class BatteryOverlay(OverlayWidget):
    TYPE, LABEL, EVENT, TEST_EVENT = "battery_overlay", "Battery pop-up", "battery", "battery"
    OPTIONS = [(k, l, t, (4.0 if k == "hold" else d), e) for k, l, t, d, e in OverlayWidget.OPTIONS]

    def value(self, ctx):
        return ctx.hub.battery

    def render(self, ctx, cfg, w, h):
        img = super().render(ctx, cfg, w, h)
        b = ctx.hub.battery
        if b is not None and ctx.hub.plugged:
            n = int(b / 100 * w)
            if n < w and int(ctx.t * 3) % 2:
                img[:, n] = 255   # blinking charge front
        return img


# ======================================================================== event animations (canvas space)
def _ease(p):
    return 1 - (1 - min(1, max(0, p))) ** 3


@register
class UsbPlugWidget(Widget):
    TYPE, LABEL, MIN, DEFAULT = "usb_plug", "USB plug-in animation", (3, 3), (18, 34)
    CANVAS_SPACE = OVERLAY = True
    TEST_EVENT = "usb"
    OPTIONS = [("duration", "Duration (s)", "float", 1.8, (0.5, 6, 0.1)),
               ("depth", "Plug depth (px)", "int", 4, (1, 8, 1)),
               ("ripple", "Ripple", "bool", True, None)]

    def alpha(self, ctx, cfg):
        dur = float(self.opt(cfg, "duration"))
        return 1.0 if any(0 <= ctx.t - e[0] < dur for e in ctx.hub.usb_events) else 0.0

    def render_canvas(self, ctx, cfg):
        W, H = ctx.W, ctx.H
        img = np.zeros((H, W), np.float32)
        dur = float(self.opt(cfg, "duration"))
        depth = int(self.opt(cfg, "depth"))
        yy, xx = np.mgrid[0:H, 0:W]
        for (t0, side, slot, _key, _name) in list(ctx.hub.usb_events):
            p = (ctx.t - t0) / dur
            if not 0 <= p < 1:
                continue
            row = SLOT_ROWS.get(str(slot), 17)
            edge, d = (0, 1) if side == "L" else (W - 1, -1)
            fade = 1.0 if p < 0.75 else 1 - (p - 0.75) / 0.25
            ins = _ease(p / 0.3) * depth
            # cable + plug head
            tip = edge + d * int(round(ins))
            for x in range(min(edge, tip), max(edge, tip) + 1):
                img[row, x] = 120 * fade
            for k in range(2):
                hx = tip + d * k
                if 0 <= hx < W:
                    img[max(0, row - 1):row + 2, hx] = 255 * fade
            if p > 0.3 and self.opt(cfg, "ripple"):
                r = (p - 0.3) / 0.7 * 16
                cx = edge + d * (depth + 1)
                dist = np.sqrt((xx - cx) ** 2 + ((yy - row) * 1.0) ** 2)
                ring = np.clip(1 - np.abs(dist - r) / 1.2, 0, 1) * 255 * (1 - (p - 0.3) / 0.7)
                img = np.maximum(img, ring)
        return img


@register
class ChargingWidget(Widget):
    TYPE, LABEL, MIN, DEFAULT = "charging", "Charging power-flow animation", (3, 3), (18, 34)
    CANVAS_SPACE = OVERLAY = True
    TEST_EVENT = "charging"
    OPTIONS = [("duration", "Duration (s)", "float", 2.6, (1, 8, 0.1)),
               ("particles", "Particles", "int", 7, (1, 20, 1)),
               ("fill", "Show fill-up sweep", "bool", True, None)]

    def alpha(self, ctx, cfg):
        dur = float(self.opt(cfg, "duration"))
        return 1.0 if any(0 <= ctx.t - e[0] < dur for e in ctx.hub.power_events) else 0.0

    def render_canvas(self, ctx, cfg):
        W, H = ctx.W, ctx.H
        img = np.zeros((H, W), np.float32)
        dur = float(self.opt(cfg, "duration"))
        for (t0, plugged, sides, slot) in list(ctx.hub.power_events):
            el = ctx.t - t0
            if not 0 <= el < dur:
                continue
            p = el / dur
            fade = 1.0 if p < 0.8 else 1 - (p - 0.8) / 0.2
            row = SLOT_ROWS.get(str(slot), 17)
            for side in sides:
                edge, d = (0, 1) if side == "L" else (W - 1, -1)
                mx0 = 0 if side == "L" else W - 9          # the matrix nearest that side
                n = int(self.opt(cfg, "particles"))
                for k in range(n):
                    s = el - k * 0.11
                    if s < 0:
                        continue
                    pos = s * 16 if plugged else 8 - s * 16
                    if not 0 <= pos < 9:
                        continue
                    for tail in range(4):
                        x = edge + d * int(pos - tail * (1 if plugged else -1))
                        if mx0 <= x < mx0 + 9:
                            for dy in (-1, 0, 1):
                                v = (255 if dy == 0 else 70) * (1 - tail / 4) * fade
                                yy = row + dy
                                if 0 <= yy < H:
                                    img[yy, x] = max(img[yy, x], v)
                if plugged and self.opt(cfg, "fill") and p > 0.35:
                    q = _ease((p - 0.35) / 0.4)
                    level = (ctx.hub.battery or 100) / 100.0
                    top = H - int(q * level * H)
                    img[top:, mx0:mx0 + 9] = np.maximum(img[top:, mx0:mx0 + 9], 60 * fade)
                    if top < H:
                        img[top, mx0:mx0 + 9] = 220 * fade
        return img


def type_choices():
    return [(cls.TYPE, cls.LABEL) for cls in REGISTRY.values()]
