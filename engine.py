"""Render loop: composites widgets into one canvas spanning all matrices
(in physical left-to-right order) and sends each slice to its module."""
import collections
import logging
import sys
import threading
import time
import traceback

import numpy as np

from config import MATRIX_H, MATRIX_W
from font import WIDE, draw_text
from widgets import REGISTRY

log = logging.getLogger(__name__)


class Ctx:
    __slots__ = ("t", "dt", "hub", "cfg", "W", "H", "order")


def content_size(wcfg):
    w, h = int(wcfg["w"]), int(wcfg["h"])
    return (h, w) if int(wcfg.get("rotation", 0)) in (90, 270) else (w, h)


LAYER_MODES = [
    ("blend", "Blend with widgets below"),
    ("area", "Hide widgets in its area"),
    ("pixels", "Hide only under its pixels"),
]


def layer_mode(inst, wcfg):
    """Per-widget layering. Older configs used the overlay-only 'opaque' option."""
    mode = wcfg.get("layer")
    if mode in ("blend", "area", "pixels"):
        return mode
    if inst.OVERLAY and not inst.CANVAS_SPACE:
        return "blend" if (wcfg.get("opts") or {}).get("opaque") is False else "area"
    return "blend"


def dilate(mask):
    """Grow a boolean mask by one pixel (8-neighbourhood) for a dark outline."""
    out = mask.copy()
    out[1:, :] |= mask[:-1, :]; out[:-1, :] |= mask[1:, :]
    out[:, 1:] |= mask[:, :-1]; out[:, :-1] |= mask[:, 1:]
    out[1:, 1:] |= mask[:-1, :-1]; out[:-1, :-1] |= mask[1:, 1:]
    out[1:, :-1] |= mask[:-1, 1:]; out[:-1, 1:] |= mask[1:, :-1]
    return out


def identify_frame(dev_id):
    f = np.zeros((MATRIX_H, MATRIX_W), np.float32)
    f[0, :] = f[-1, :] = 70          # frame top and bottom
    txt = str(dev_id)[-1]
    draw_text(f, txt, 0, (MATRIX_H - 15) // 2, 255, scale=3, glyphs=WIDE)
    return f


class Engine:
    def __init__(self, cfg, hub, matrices):
        self.cfg, self.hub, self.matrices = cfg, hub, matrices
        self.identify = False
        self.paused = False
        self.instances = {}
        self.last_layout = np.zeros((MATRIX_H, cfg.canvas_width()), np.uint8)
        self._stop = False
        self._thread = None
        self._last_t = time.monotonic()
        self._last_scan = 0.0
        self._link = {}
        self.beat = time.monotonic()        # last completed loop pass (for the watchdog / UI)
        self._err_count = 0

    def start(self):
        self._thread = threading.Thread(target=self._loop, name="engine", daemon=True)
        self._thread.start()
        threading.Thread(target=self._watchdog, name="engine-watchdog", daemon=True).start()

    def stalled_for(self):
        return max(0.0, time.monotonic() - self.beat)

    def _watchdog(self):
        """If the display loop ever stops, log where it is stuck so it can be fixed."""
        reported = False
        while not self._stop:
            time.sleep(5)
            stuck = self.stalled_for()
            if stuck > 15 and not reported:
                reported = True
                frame = sys._current_frames().get(self._thread.ident) if self._thread else None
                where = "".join(traceback.format_stack(frame)) if frame else "(thread not running)"
                log.error("display loop has not advanced for %.0f s; it is at:\n%s", stuck, where)
            elif stuck < 5 and reported:
                reported = False
                log.info("display loop is running again")

    def stop(self):
        self._stop = True
        if self._thread:
            self._thread.join(timeout=2)
        self.matrices.blank_all()
        self.matrices.close_all()

    def instance(self, wcfg):
        inst = self.instances.get(wcfg["uid"])
        cls = REGISTRY.get(wcfg["type"])
        if cls is None:
            return None
        if inst is None or type(inst) is not cls:
            inst = cls()
            self.instances[wcfg["uid"]] = inst
        return inst

    # ------------------------------------------------------------------ compose
    def compose(self, t):
        cfg = self.cfg
        W, H = cfg.canvas_width(), MATRIX_H
        ctx = Ctx()
        ctx.t, ctx.dt, ctx.hub, ctx.cfg, ctx.W, ctx.H = t, max(0.001, t - self._last_t), self.hub, cfg, W, H
        ctx.order = cfg.matrix_order()
        self._last_t = t
        canvas = np.zeros((H, W), np.float32)
        audio_wanted = False
        for wcfg in list(cfg["widgets"]):
            if not wcfg.get("visible", True):
                continue
            inst = self.instance(wcfg)
            if inst is None:
                continue
            x, y = int(wcfg["x"]), int(wcfg["y"])
            if x >= W or y >= H:
                continue
            w, h = min(int(wcfg["w"]), W - x), min(int(wcfg["h"]), H - y)
            if w <= 0 or h <= 0:
                continue
            audio_wanted |= inst.AUDIO
            try:
                a = inst.alpha(ctx, wcfg)
                if a <= 0:
                    continue
                level = inst.level(ctx, wcfg)
                if inst.CANVAS_SPACE:
                    img = inst.render_canvas(ctx, wcfg)[y:y + h, x:x + w]
                else:
                    cw, ch = content_size(wcfg)
                    img = inst.render(ctx, wcfg, cw, ch)
                    rot = int(wcfg.get("rotation", 0)) % 360
                    if rot:
                        img = np.rot90(img, -rot // 90)   # clockwise
                    img = img[:h, :w]
                if wcfg.get("flip_h"):
                    img = img[:, ::-1]
                if wcfg.get("flip_v"):
                    img = img[::-1, :]
                img = np.ascontiguousarray(img, dtype=np.float32) * (level / 255.0)
                inst.upright(ctx, wcfg, img, level)
            except Exception as e:  # one broken widget must not stop the display
                log.debug("widget %s failed: %s", wcfg.get("name"), e, exc_info=True)
                continue
            region = canvas[y:y + h, x:x + w]
            layer = layer_mode(inst, wcfg)
            if layer == "area":
                region *= (1 - a)
            elif layer == "pixels":
                mask = img > 1.0
                if wcfg.get("layer_outline", True):
                    mask = dilate(mask)
                region *= (1 - a * mask)
            np.maximum(region, img * a, out=region)
        self.hub.audio.wanted = audio_wanted and cfg.get("audio_enabled", True)
        return np.clip(canvas, 0, 255).astype(np.uint8)

    def _gamma(self, frame):
        g = float(self.cfg.get("gamma", 1.8))
        f = frame.astype(np.float32) / 255.0
        out = np.power(f, g) * 255.0
        out = np.where(frame > 0, np.maximum(out, 1), 0)
        return out.astype(np.uint8)

    # ------------------------------------------------------------------ loop
    def _loop(self):
        prev = time.monotonic()
        while not self._stop:
            t0 = time.monotonic()
            if t0 - prev > 10:
                log.info("display loop resumed after %.0f s (sleep, hibernate or a stall)", t0 - prev)
            prev = t0
            try:
                if t0 - self._last_scan > 3:
                    self._last_scan = t0
                    self.matrices.scan()
                frame = self.compose(t0)
                self.last_layout = frame
                self._output(frame)
                self._err_count = 0
            except Exception as e:
                # keep going no matter what; log the first few of a burst
                self._err_count += 1
                if self._err_count <= 3 or self._err_count % 500 == 0:
                    log.warning("render error (#%d): %s", self._err_count, e, exc_info=True)
                time.sleep(0.2)
            self.beat = time.monotonic()
            fps = max(1, int(self.cfg.get("fps", 25)))
            time.sleep(max(0.0, 1.0 / fps - (time.monotonic() - t0)))

    def _choose_fast(self, dev_id, raw, now):
        """Auto mode: a module goes to the fast 1-bit path while its picture changes
        faster than greyscale can keep up, and returns to greyscale once it settles."""
        st = self._link.setdefault(dev_id, {"prev": None, "changes": collections.deque(maxlen=120), "fast": False})
        if st["prev"] is None or not np.array_equal(raw, st["prev"]):
            st["changes"].append(now)
            st["prev"] = raw.copy()
        recent = sum(1 for t in st["changes"] if now - t < 1.0)
        if not st["fast"] and recent >= 8:
            st["fast"] = True
        elif st["fast"] and sum(1 for t in st["changes"] if now - t < 1.5) <= 3:
            st["fast"] = False
        return st["fast"]

    def _output(self, frame):
        cfg = self.cfg
        order = cfg.matrix_order()
        master = int(cfg.get("global_brightness", 160))
        mode = cfg.get("transfer_mode", "auto")
        thr = int(cfg.get("bw_threshold", 24))
        g = float(cfg.get("gamma", 1.8))
        known = cfg["displays"]["known"]
        now = time.monotonic()
        for dev_id in list(self.matrices.devices):
            animated = True
            if self.paused:
                raw = np.zeros((MATRIX_H, MATRIX_W), np.uint8)
                animated = False
            elif self.identify:
                raw = identify_frame(dev_id).astype(np.uint8)
                animated = False
            elif dev_id in order:
                i = order.index(dev_id)
                raw = frame[:, i * MATRIX_W:(i + 1) * MATRIX_W]
            else:
                raw = np.zeros((MATRIX_H, MATRIX_W), np.uint8)
                animated = False
            rec = known.get(str(dev_id), {})
            if rec.get("flip_h"):
                raw = raw[:, ::-1]
            if rec.get("flip_v"):
                raw = raw[::-1, :]
            raw = np.ascontiguousarray(raw)
            fast = animated and (mode == "fast" or (mode == "auto" and self._choose_fast(dev_id, raw, now)))
            if fast:
                lit = raw >= thr
                if lit.any():
                    # match perceived brightness of the greyscale picture
                    level = float(np.mean(np.power(raw[lit] / 255.0, g)))
                    st = self._link.setdefault(dev_id, {"prev": None, "changes": collections.deque(maxlen=120), "fast": False})
                    st["lvl"] = level if st.get("lvl") is None else st["lvl"] * 0.9 + level * 0.1
                    # coarse steps: every brightness change costs the firmware a loop pass
                    bw_bright = max(1, int(round(master * st["lvl"] / 4)) * 4)
                else:
                    bw_bright = self.matrices.devices[dev_id].brightness or master
                self.matrices.push(dev_id, None, master, bw=lit, bw_brightness=bw_bright)
            else:
                self.matrices.push(dev_id, self._gamma(raw), master)
