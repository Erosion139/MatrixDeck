"""Framework 16 LED Matrix input module: serial protocol + stable identification.

Protocol (from Framework's open-source inputmodule-rs firmware): every command is
    0x32 0xAC <command> <params...>
written to the module's USB CDC serial port (VID 0x32AC, PID 0x0020).
The firmware parses one command per USB packet, so each command is a separate write.
"""
import collections
import logging
import sys
import threading
import time

import numpy as np

from config import MATRIX_H, MATRIX_W

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # pragma: no cover
    serial = None
    list_ports = None

log = logging.getLogger(__name__)

VID, PID = 0x32AC, 0x0020
MAGIC = bytes([0x32, 0xAC])
CMD_BRIGHTNESS = 0x00
CMD_SLEEP = 0x03
CMD_ANIMATE = 0x04
CMD_DRAW_BW = 0x06            # whole 1-bit frame in ONE command (39 bytes)
CMD_STAGE_GREY_COL = 0x07
CMD_FLUSH_COLS = 0x08

# The firmware sleeps after 60 s without a command, and every sleep/wake runs a
# fade (100 ms per brightness step, ~4 s at high brightness) during which it does
# not read USB. So: keep sending something every few seconds, and give writes
# enough time to ride out a fade before calling the module unresponsive.
KEEPALIVE_S = 5.0
WRITE_TIMEOUT_S = 6.0
STALL_S = 10.0         # a single driver call blocked this long = stuck (ignores its timeout)
HEALTHY_S = 60.0       # a module that worked this long gets a fresh retry budget
# Pauses between reconnect attempts while nobody is using the laptop (e.g. lid
# closed: the laptop then holds the modules asleep, and each attempt would only
# wake them for a few seconds). While someone is typing/moving the mouse we retry
# every ACTIVE_RETRY_S so the modules come back quickly after opening the lid.
RETRY_S = (2, 4, 8, 16, 30, 60)
ACTIVE_RETRY_S = 4.0
SLOW_WRITE_S = 1.5     # an awake module takes a write in milliseconds; seconds = it was fading

# Why two paths: the firmware handles one command per main-loop pass and redraws
# the LED driver after each one. A greyscale frame needs 10 commands (9 columns +
# flush) -> roughly 5-6 fps per module. A 1-bit frame is a single command -> 60+ fps.


def seconds_since_input():
    """Seconds since the last keyboard/mouse input (Windows), else None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
        li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
            return None
        now = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
        return ((now - li.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return None


def _norm_location(loc):
    return (loc or "").split(":")[0].strip()


def pack_bw(lit):
    """lit: bool array (34, 9) -> 39 bytes, bit i = pixel (x + 9*y)."""
    bits = lit.reshape(-1).astype(np.uint8)            # row-major == x + 9*y
    bits = np.concatenate([bits, np.zeros(39 * 8 - bits.size, np.uint8)])
    return np.packbits(bits, bitorder="little").tobytes()


class ModuleAsleep(Exception):
    pass


class MatrixDevice:
    """One module, owned by its own thread: it opens the port, writes frames and
    closes the port. Nothing here ever blocks the render loop, so a module that
    stops responding (or a USB driver call that hangs) can't freeze the app.
    The thread always sends the *newest* frame, so a slow module never lags."""

    def __init__(self, port_info):
        self.port = port_info.device
        self.serial_number = (port_info.serial_number or "").strip()
        self.location = _norm_location(getattr(port_info, "location", ""))
        self.ser = None
        self.id = None
        self.brightness = None
        self.dead = False
        self.state = "connecting"          # connecting | ok | stopped
        self.error = None
        self.opened_at = None
        self.busy_since = None             # set while a driver call is in progress
        self.aborted = False
        self.mode = "greyscale"
        self.thread = None
        self._blank_exit = False
        self._last_key = None
        self._last_job = None
        self.last_send = 0.0
        self.last_write = 0.0              # last time bytes actually went to the module
        self.slow_writes = 0
        self._pending = None
        self._cv = threading.Condition()
        self._times = collections.deque(maxlen=60)

    # ---- lifecycle (all non-blocking for the caller)
    def start(self):
        self.thread = threading.Thread(target=self._run, name=f"matrix-{self.port}", daemon=True)
        self.thread.start()

    def alive(self):
        return self.thread is not None and self.thread.is_alive()

    def close(self):
        """Ask the module's thread to stop; it closes the port itself."""
        self.dead = True
        with self._cv:
            self._cv.notify_all()

    def blank_and_close(self):
        """Shutdown: show a blank frame, then stop."""
        with self._cv:
            self._blank_exit = True
            self._cv.notify_all()

    def abort_io(self):
        """Watchdog: cancel a write the USB driver never finished (Windows)."""
        self.aborted = True
        self.dead = True
        h = getattr(self.ser, "_port_handle", None)
        if h and sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.kernel32.CancelIoEx(h, None)
            except Exception:
                pass
        with self._cv:
            self._cv.notify_all()

    def _io(self, data):
        t0 = self.busy_since = time.monotonic()
        try:
            self.ser.write(data)
            self.last_write = time.monotonic()
        finally:
            self.busy_since = None
        if self.last_write - t0 > SLOW_WRITE_S:
            # one slow write = a normal wake-up fade; two in a row = the laptop keeps
            # putting it back to sleep (lid closed / standby), so stop waking it up
            self.slow_writes += 1
            if self.slow_writes >= 2:
                raise ModuleAsleep()
        else:
            self.slow_writes = 0

    def _cmd(self, cmd, *params):
        self._io(MAGIC + bytes([cmd, *params]))

    def _run(self):
        try:
            self.busy_since = time.monotonic()
            self.ser = serial.Serial(self.port, 115200, timeout=0.3, write_timeout=WRITE_TIMEOUT_S)
            self.busy_since = None
            self._cmd(CMD_SLEEP, 0)      # wake up
            self._cmd(CMD_ANIMATE, 0)    # stop any built-in animation
            self.opened_at = time.monotonic()
            self.state = "ok"
            self._writer()
        except ModuleAsleep:
            self.error = "is being kept asleep by the laptop (lid closed or standby?)"
        except Exception as e:
            if not self.dead or self.aborted:
                self.error = "stopped responding (USB write timed out)" if self.aborted or \
                    "timeout" in str(e).lower() else str(e)
        finally:
            self.dead = True
            self.state = "stopped"
            self.busy_since = None
            try:
                if self.ser:
                    self.ser.close()
            except Exception:
                pass
            self.ser = None

    def set_brightness(self, value):
        value = int(max(0, min(255, value)))
        if self.brightness is None or abs(value - self.brightness) > 2 or (value == 0) != (self.brightness == 0):
            self._cmd(CMD_BRIGHTNESS, value)
            self.brightness = value

    # ---- called from the render loop: never blocks
    def submit(self, grey, brightness, bw=None, bw_brightness=None):
        """grey: uint8 (34, 9). bw: optional bool (34, 9) -> use the fast 1-bit path."""
        with self._cv:
            self._pending = (grey, brightness, bw, bw_brightness)
            self._cv.notify()

    def fps(self):
        t = list(self._times)
        if len(t) < 2 or time.monotonic() - t[-1] > 2.5:
            return 0.0
        return (len(t) - 1) / max(1e-3, t[-1] - t[0])

    def _backlogged(self):
        try:
            return bool(self.ser.out_waiting)
        except Exception:
            return False

    def _writer(self):
        while not self.dead:
            with self._cv:
                while self._pending is None and not self.dead and not self._blank_exit:
                    self._cv.wait(timeout=KEEPALIVE_S)
                    if self._pending is None and self._last_key is not None \
                            and time.monotonic() - self.last_write > KEEPALIVE_S:
                        break          # re-send last frame as keepalive
                if self._blank_exit:
                    break
                job, self._pending = self._pending, None
            if self.dead:
                return
            if job is None:
                if self._last_job is None:
                    continue
                job = self._last_job
                self._last_key = None
            if self._backlogged():
                # the module hasn't taken the previous frame yet: don't pile up more
                with self._cv:
                    if self._pending is None:
                        self._pending = job
                time.sleep(0.01)
                continue
            if time.monotonic() - self.last_write > KEEPALIVE_S:
                self._last_key = None          # unchanged picture: send it anyway so the module stays awake
            grey, bright, bw, bw_bright = job
            if bw is not None:
                data = pack_bw(bw)
                key = ("bw", data, bw_bright)
                if key != self._last_key:
                    self.set_brightness(bw_bright)
                    self._io(MAGIC + bytes([CMD_DRAW_BW]) + data)
                self.mode = "fast 1-bit"
            else:
                raw = grey.tobytes()
                key = ("grey", raw, bright)
                if key != self._last_key:
                    self.set_brightness(bright)
                    for x in range(MATRIX_W):
                        self._io(MAGIC + bytes([CMD_STAGE_GREY_COL, x]) + grey[:, x].tobytes())
                    self._cmd(CMD_FLUSH_COLS)
                self.mode = "greyscale"
            if key != self._last_key:
                self._times.append(time.monotonic())
            self._last_key, self._last_job = key, job
            self.last_send = time.monotonic()
        if self._blank_exit and self.ser and not self.dead:
            try:
                self._io(MAGIC + bytes([CMD_DRAW_BW]) + bytes(39))
            except Exception:
                pass
        self.dead = True

    def describe(self):
        return {"port": self.port, "serial": self.serial_number, "location": self.location}


class MatrixManager:
    """Finds modules, gives each one an ID that stays the same across boots
    (by input-deck connector), and keeps them connected: a module that stops
    responding is retried with growing pauses instead of every few seconds."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.devices = {}   # id -> MatrixDevice (connecting or running)
        self.retired = []   # stopped devices whose thread may still be finishing
        self.backoff = {}   # port -> {"fails", "next", "id", "error"}
        self._id_logged = {}
        self.available = serial is not None
        self.repair_known()

    def _known(self):
        return self.cfg["displays"]["known"]

    def _resolve_id(self, dev, present_locs):
        """Pick a stable ID for a newly seen module.

        The physical input-deck connector (USB location) is the identity. USB serial
        numbers are NOT used: the modules can share one factory serial, and Windows
        only shows a duplicate serial for whichever module enumerates first, so it
        moves between modules from boot to boot.

        1. a remembered module on this connector -> its ID
        2. connector not recognised (e.g. Windows renumbered the USB tree): reuse a
           remembered ID whose connector is not currently present
        3. only if every remembered ID is in use: a new ID
        """
        known = self._known()
        in_use = set(self.devices)
        ids = sorted(int(k) for k in known)
        match, how = None, None
        if dev.location:
            for i in ids:
                if known[str(i)].get("location") == dev.location and i not in in_use:
                    match, how = i, "connector"
                    break
        if match is None:
            for i in ids:
                loc = known[str(i)].get("location")
                if i not in in_use and (not loc or loc not in present_locs):
                    match, how = i, "reused free ID"
                    break
        if match is None:
            match = 1
            while match in in_use or str(match) in known:
                match += 1
            how = "new module"
        rec = known.setdefault(str(match), {})
        if dev.location:
            rec["location"] = dev.location
        rec["serial"] = dev.serial_number          # informational only
        rec.setdefault("flip_h", False)
        rec.setdefault("flip_v", False)
        self.cfg.save_soon()
        if self._id_logged.get(dev.port) != (match, how):
            self._id_logged[dev.port] = (match, how)
            log.info("module on %s (loc=%s sn=%s) -> ID %s [%s]", dev.port, dev.location, dev.serial_number or "-", match, how)
        return match

    def repair_known(self):
        """Fix records damaged by the old serial-first matching: two IDs claiming
        the same connector. Keeps the lowest ID and moves surplus higher IDs
        (above the module count) down into the freed slots."""
        known = self._known()
        by_loc, freed = {}, []
        for i in sorted(int(k) for k in known):
            loc = known[str(i)].get("location")
            if not loc:
                continue
            if loc in by_loc:
                del known[str(i)]
                freed.append(i)
            else:
                by_loc[loc] = i
        n = int(self.cfg["matrix_count"])
        renames = {}
        for slot in sorted(freed):
            extra = [int(k) for k in known if int(k) > max(n, slot)]
            if not extra:
                break
            hi = max(extra)
            known[str(slot)] = known.pop(str(hi))
            renames[f"M{hi}"] = f"M{slot}"
        if renames:
            self.cfg["arrangement"] = [renames.get(t, t) for t in self.cfg["arrangement"]]
        if freed:
            log.info("repaired module records: removed duplicate IDs %s, renamed %s", freed, renames)
            self.cfg.save_soon()
        return bool(freed)

    def reset_ids(self):
        """Forget all modules and number them again by connector order."""
        self.reconnect_all()
        self.devices.clear()
        self._known().clear()
        self._id_logged.clear()
        self.cfg.save_soon()
        self.scan()

    def reconnect_all(self):
        """Drop every connection and reconnect right away (clears retry pauses)."""
        for d in list(self.devices.values()):
            d.close()
            self.retired.append(d)
        self.devices.clear()
        self.backoff.clear()

    def status_text(self, dev_id):
        d = self.devices.get(dev_id)
        if d:
            if d.dead and d.error:
                return "not responding – retrying"
            return {"connecting": "connecting…", "ok": "connected"}.get(d.state, "reconnecting…")
        for port, b in self.backoff.items():
            if b.get("id") == dev_id:
                wait = max(0, int(b["next"] - time.monotonic()))
                return f"not responding – retry in {wait}s" if wait else "not responding – retrying"
        return "not connected"

    def _failed(self, d, now):
        b = self.backoff.setdefault(d.port, {"fails": 0, "next": 0.0})
        if d.opened_at and now - d.opened_at > HEALTHY_S:
            b["fails"] = 0
        b["fails"] += 1
        delay = RETRY_S[min(b["fails"], len(RETRY_S)) - 1]
        b.update(next=now + delay, last=now, id=d.id, error=d.error)
        if b["fails"] <= 3 or b["fails"] % 30 == 0:
            log.warning("matrix %s on %s %s; retry #%d in %ds%s", d.id, d.port, d.error, b["fails"], delay,
                        "" if b["fails"] < 3 else " (further retries are logged every 30th time)")

    def scan(self):
        """Called from the render loop every few seconds. Never blocks."""
        if not self.available:
            return
        now = time.monotonic()
        # watchdog: a write the driver never finished
        for d in list(self.devices.values()):
            if d.busy_since and now - d.busy_since > STALL_S and not d.aborted:
                d.error = f"stopped responding (USB call stuck for {now - d.busy_since:.0f}s)"
                d.abort_io()
        try:
            infos = [p for p in list_ports.comports() if p.vid == VID and p.pid == PID]
        except Exception as e:
            log.warning("port scan failed: %s", e)
            return
        present = {p.device for p in infos}
        for i, d in list(self.devices.items()):
            gone = d.port not in present
            if d.dead or gone:
                if gone and not d.dead:
                    log.info("matrix %s unplugged (%s)", i, d.port)
                elif d.error:
                    self._failed(d, now)
                d.close()
                self.retired.append(d)
                del self.devices[i]
            elif d.state == "ok" and d.opened_at and now - d.opened_at > HEALTHY_S and d.port in self.backoff:
                log.info("matrix %s on %s is working again", i, d.port)
                self.backoff.pop(d.port, None)
        for d in self.retired:
            if d.alive() and d.busy_since and now - d.busy_since > 30 and not getattr(d, "_stuck_logged", False):
                d._stuck_logged = True
                log.warning("%s: Windows hasn't released the port yet (driver call stuck); "
                            "waiting before reconnecting", d.port)
        self.retired = [d for d in self.retired if d.alive()]
        busy_ports = {d.port for d in self.devices.values()} | {d.port for d in self.retired}
        present_locs = {_norm_location(getattr(p, "location", "")) for p in infos} - {""}
        for p in sorted(infos, key=lambda p: _norm_location(getattr(p, "location", "")) or p.device):
            if p.device in busy_ports:
                continue
            b = self.backoff.get(p.device)
            if b and now < b["next"]:
                idle = seconds_since_input()
                if idle is None or idle > 5 or now - b.get("last", 0) < ACTIVE_RETRY_S:
                    continue          # wait; but retry soon while the laptop is in use
            dev = MatrixDevice(p)
            dev.id = self._resolve_id(dev, present_locs)
            if dev.id in self.devices:
                continue
            self.devices[dev.id] = dev
            dev.start()

    def push(self, dev_id, grey, brightness, bw=None, bw_brightness=None):
        dev = self.devices.get(dev_id)
        if dev and dev.state == "ok" and not dev.dead:
            dev.submit(grey, brightness, bw, bw_brightness)

    def blank_all(self, timeout=0.6):
        devs = list(self.devices.values())
        for d in devs:
            d.blank_and_close()
        end = time.monotonic() + timeout
        for d in devs:
            if d.thread:
                d.thread.join(max(0.0, end - time.monotonic()))

    def close_all(self):
        for d in self.devices.values():
            d.close()
        self.devices.clear()
