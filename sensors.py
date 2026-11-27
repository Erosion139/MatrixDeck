"""System data sources: CPU, memory, GPU, temperature, battery, volume,
screen brightness, audio loopback and USB plug events.

Everything degrades gracefully: a missing library or unsupported sensor just
returns None and the widget shows a "no data" pattern.
"""
import collections
import logging
import re
import sys
import threading
import time

import numpy as np

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

IS_WIN = sys.platform == "win32"
log = logging.getLogger(__name__)

SLOT_ROWS = {"1": 5, "2": 17, "3": 29}   # rear / middle / front -> matrix row


def port_key_from_location(path):
    """Reduce a Windows USB location path to the physical root port.

    'PCIROOT(0)#PCI(0801)#PCI(0004)#USBROOT(0)#USB(2)#USB(1)' ->
    'PCIROOT(0)#PCI(0801)#PCI(0004)#USBROOT(0)#USB(2)'
    """
    segs = path.split("#")
    for i, s in enumerate(segs):
        if s.startswith("USB(") or s.startswith("USB4("):
            return "#".join(segs[: i + 1])
    return path


# --------------------------------------------------------------------------- GPU / temperature (Windows PDH)
ENGINE_GROUPS = ["3D", "Compute", "Video decode", "Video encode", "Copy", "Other"]
_ENGINE_RX = re.compile(r"luid_(0x[0-9a-f]+_0x[0-9a-f]+)_phys_(\d+)_eng_(\d+)_engtype_(.*)$", re.I)


def engine_groups(engtype):
    """Map a Windows GPU engine type name to the widget's groups."""
    e = engtype.lower().replace(" ", "").replace("_", "")
    if "cuda" in e or "compute" in e:
        return ("Compute",)
    if "videodecode" in e or "videoprocessing" in e or "nvdec" in e:
        return ("Video decode",)
    if "videoencode" in e or "nvenc" in e:
        return ("Video encode",)
    if "codec" in e:                      # shared encode/decode block (e.g. AMD VCN)
        return ("Video decode", "Video encode")
    if "copy" in e:
        return ("Copy",)
    if "3d" in e or "graphics" in e:
        return ("3D",)
    return ("Other",)


class _PdhGpu:
    """Windows 'GPU Engine' performance counters - the same data Task Manager uses.

    Per engine: sum of all processes' utilisation. Per group: busiest engine of
    that type. read() returns {adapter_luid: {group: percent}}."""

    PATH = r"\GPU Engine(*)\Utilization Percentage"

    def __init__(self):
        import win32pdh  # noqa
        self.pdh = win32pdh
        self.q = None
        self.wild = None
        self.counters = {}
        self.enum_t = 0
        self.array_ok = hasattr(win32pdh, "GetFormattedCounterArray")
        self.fails = 0

    def _add(self, q, path):
        add_en = getattr(self.pdh, "AddEnglishCounter", None)   # works on non-English Windows
        if add_en:
            try:
                return add_en(q, path)
            except Exception:
                pass
        return self.pdh.AddCounter(q, path)

    def _sample_array(self):
        pdh = self.pdh
        if self.q is None:
            self.q = pdh.OpenQuery()
            self.wild = self._add(self.q, self.PATH)
            pdh.CollectQueryData(self.q)
            time.sleep(0.25)
        pdh.CollectQueryData(self.q)
        return pdh.GetFormattedCounterArray(self.wild, pdh.PDH_FMT_DOUBLE)

    def _sample_each(self):
        """Fallback: one counter per instance, re-listed as processes come and go."""
        pdh = self.pdh
        if time.monotonic() - self.enum_t > 5 or not self.q:
            if self.q:
                try:
                    pdh.CloseQuery(self.q)
                except Exception:
                    pass
            self.q = pdh.OpenQuery()
            self.counters = {}
            for path in pdh.ExpandCounterPath(r"\GPU Engine(*)\Utilization Percentage"):
                try:
                    self.counters[path] = pdh.AddCounter(self.q, path)
                except Exception:
                    pass
            pdh.CollectQueryData(self.q)
            time.sleep(0.25)
            self.enum_t = time.monotonic()
        pdh.CollectQueryData(self.q)
        out = {}
        for path, c in self.counters.items():
            try:
                _, v = pdh.GetFormattedCounterValue(c, pdh.PDH_FMT_DOUBLE)
            except Exception:
                continue
            m = re.search(r"\((.*)\)", path)
            out[m.group(1) if m else path] = v
        return out

    def read(self):
        vals = None
        if self.array_ok:
            try:
                vals = self._sample_array()
                self.fails = 0
            except Exception as e:
                self.fails += 1
                if self.fails >= 3:            # this pywin32/Windows combo can't do it
                    log.info("GPU counter array unavailable (%s); using per-instance counters", e)
                    self.array_ok = False
                    self.q = None
                return None
        if vals is None:
            vals = self._sample_each()
        engines = collections.defaultdict(float)
        for inst, v in vals.items():
            m = _ENGINE_RX.search(inst)
            if m:
                engines[(m.group(1).lower(), m.group(2), m.group(3), m.group(4))] += max(0.0, v)
        out = {}
        for (luid, _phys, _eng, etype), v in engines.items():
            groups = out.setdefault(luid, {})
            for g in engine_groups(etype):
                groups[g] = max(groups.get(g, 0.0), min(100.0, v))
        return out


class _Temperature:
    """LibreHardwareMonitor / OpenHardwareMonitor WMI if running, else ACPI thermal zones."""

    def __init__(self):
        self.source = None
        self.pdh = None

    def read(self):
        v = self._read_lhm()
        if v is not None:
            self.source = "LibreHardwareMonitor"
            return v
        v = self._read_pdh()
        if v is not None:
            self.source = "ACPI thermal zone"
        return v

    def _read_lhm(self):
        try:
            import win32com.client
            for ns in ("root\\LibreHardwareMonitor", "root\\OpenHardwareMonitor"):
                try:
                    w = win32com.client.GetObject("winmgmts:\\\\.\\" + ns)
                    rows = w.ExecQuery("SELECT Name,Value,Identifier FROM Sensor WHERE SensorType='Temperature'")
                    vals = [(r.Name or "", float(r.Value), r.Identifier or "") for r in rows]
                except Exception:
                    continue
                if not vals:
                    continue
                for pref in ("Package", "Tctl", "Tdie", "CPU"):
                    pv = [v for n, v, i in vals if pref.lower() in n.lower() and ("cpu" in i.lower() or pref != "CPU")]
                    if pv:
                        return max(pv)
                return max(v for _, v, _ in vals)
        except Exception:
            pass
        return None

    def _read_pdh(self):
        try:
            import win32pdh as pdh
            if self.pdh is None:
                q = pdh.OpenQuery()
                cs = [pdh.AddCounter(q, p) for p in pdh.ExpandCounterPath(r"\Thermal Zone Information(*)\Temperature")]
                self.pdh = (q, cs)
            q, cs = self.pdh
            pdh.CollectQueryData(q)
            vals = []
            for c in cs:
                try:
                    _, v = pdh.GetFormattedCounterValue(c, pdh.PDH_FMT_DOUBLE)
                    if v > 200:            # Kelvin
                        vals.append(v - 273.15)
                except Exception:
                    pass
            return max(vals) if vals else None
        except Exception:
            return None


# --------------------------------------------------------------------------- fans (Framework EC)
EC_MEMMAP_FAN = 0x10            # 4 x uint16 RPM
EC_MEMMAP_ID = 0x20             # two magic bytes 'E','C'
EC_FAN_NOT_PRESENT = 0xFFFF
EC_FAN_STALLED = 0xFFFE
EC_CMD_PWM_SET_FAN_DUTY = 0x24
EC_CMD_AUTO_FAN_CTRL = 0x52


def fan_percent(rpm, max_rpm):
    return None if rpm is None else max(0.0, min(100.0, 100.0 * rpm / max(1.0, max_rpm)))


class FrameworkEC:
    r"""Reads the Framework embedded controller through the CrosEC driver that ships
    in Framework's Windows driver bundle (device \\.\GLOBALROOT\Device\CrosEC),
    the same route framework_tool uses. Read-only, except for measure_max()."""

    DEVICE = "\\\\.\\GLOBALROOT\\Device\\CrosEC"
    FILE_DEVICE_CROS_EC = 0x80EC
    MEMMAP_SIZE = 0xFF
    CMD_MAX = 0x100

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k32.DeviceIoControl.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.k32 = k32

        class ReadMem(ctypes.Structure):
            _fields_ = [("offset", ctypes.c_uint32), ("bytes", ctypes.c_uint32),
                        ("buffer", ctypes.c_uint8 * self.MEMMAP_SIZE)]

        class Command(ctypes.Structure):
            _fields_ = [("version", ctypes.c_uint32), ("command", ctypes.c_uint32),
                        ("outsize", ctypes.c_uint32), ("insize", ctypes.c_uint32),
                        ("result", ctypes.c_uint32), ("buffer", ctypes.c_uint8 * self.CMD_MAX)]
        self.ReadMem, self.Command = ReadMem, Command
        self.h = None
        self.rdmem_code = None
        self.lock = threading.Lock()

    @classmethod
    def _ctl(cls, function, access):
        return (cls.FILE_DEVICE_CROS_EC << 16) | (access << 14) | (function << 2) | 0   # METHOD_BUFFERED

    def open(self):
        GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
        INVALID = self.ct.c_void_p(-1).value
        for access in (GENERIC_READ | GENERIC_WRITE, GENERIC_READ):
            h = self.k32.CreateFileW(self.DEVICE, access, 0x3, None, 3, 0x80, None)
            if h and h != INVALID:
                self.h = h
                break
            err = self.ct.get_last_error()
        else:
            if err == 5:
                raise OSError("Framework EC driver found but access was denied (try running MatrixDeck as administrator)")
            raise OSError("Framework EC driver (CrosEC) not found - install the latest Framework 16 driver bundle and BIOS")
        # The driver's exact IOCTL access bits are matched strictly; find the one it
        # answers and confirm with the EC's 'EC' signature.
        for access in (1, 3, 0, 2):
            self.rdmem_code = self._ctl(0x802, access)
            try:
                if bytes(self.read_mem(EC_MEMMAP_ID, 2)) == b"EC":
                    return
            except OSError:
                continue
        self.close()
        raise OSError("Framework EC driver did not answer memory reads")

    def close(self):
        if self.h:
            self.k32.CloseHandle(self.h)
        self.h = None

    def read_mem(self, offset, length):
        rm = self.ReadMem(offset, length)
        n = self.wt.DWORD()
        with self.lock:
            ok = self.k32.DeviceIoControl(self.h, self.rdmem_code, self.ct.byref(rm), self.ct.sizeof(rm),
                                          self.ct.byref(rm), self.ct.sizeof(rm), self.ct.byref(n), None)
        if not ok:
            raise OSError(self.ct.get_last_error(), "EC memory read failed")
        return bytes(rm.buffer[:length])

    def command(self, cmd, version=0, data=b""):
        c = self.Command(version, cmd, len(data), self.CMD_MAX, 0xFF)
        self.ct.memmove(c.buffer, data, len(data))
        n = self.wt.DWORD()
        last = None
        for access in (3, 1, 2, 0):
            with self.lock:
                ok = self.k32.DeviceIoControl(self.h, self._ctl(0x801, access), self.ct.byref(c), self.ct.sizeof(c),
                                              self.ct.byref(c), self.ct.sizeof(c), self.ct.byref(n), None)
            if ok:
                if c.result != 0:
                    raise OSError(f"EC command 0x{cmd:02X} returned status {c.result}")
                return bytes(c.buffer[:max(0, n.value - 20)])
            last = self.ct.get_last_error()
        raise OSError(last, f"EC command 0x{cmd:02X} failed")

    def fans(self):
        """[(rpm or None if stalled)] for each fan that is present."""
        raw = self.read_mem(EC_MEMMAP_FAN, 8)
        out = []
        for i in range(4):
            v = raw[2 * i] | (raw[2 * i + 1] << 8)
            if v == EC_FAN_NOT_PRESENT:
                continue
            out.append(0 if v == EC_FAN_STALLED else v)
        return out

    def set_duty_all(self, percent):
        self.command(EC_CMD_PWM_SET_FAN_DUTY, 0, int(percent).to_bytes(4, "little"))

    def auto_fan(self):
        self.command(EC_CMD_AUTO_FAN_CTRL, 0)


# --------------------------------------------------------------------------- audio loopback
class AudioCapture:
    """Captures what the default output device is playing (WASAPI loopback)."""

    RING = 8192

    def __init__(self):
        self.wanted = False
        self.enabled = True
        self.rate = 48000
        self.ring = np.zeros(self.RING, np.float32)
        self.count = 0              # total samples ever written
        self.last_cb = 0.0
        self.lock = threading.Lock()
        self.error = None
        self._stop = False

    def start(self):
        threading.Thread(target=self._run, name="audio", daemon=True).start()

    def stop(self):
        self._stop = True

    def _push(self, mono):
        with self.lock:
            n = len(mono)
            if n >= self.RING:
                self.ring[:] = mono[-self.RING:]
            else:
                idx = self.count % self.RING
                end = idx + n
                if end <= self.RING:
                    self.ring[idx:end] = mono
                else:
                    k = self.RING - idx
                    self.ring[idx:] = mono[:k]
                    self.ring[: n - k] = mono[k:]
            self.count += n
            self.last_cb = time.monotonic()

    def latest(self, n):
        n = min(n, self.RING)
        with self.lock:
            idx = self.count % self.RING
            buf = np.roll(self.ring, -idx)[-n:].copy()
        if time.monotonic() - self.last_cb > 0.3:
            buf[:] = 0.0      # nothing playing -> loopback delivers nothing
        return buf

    def since(self, counter):
        """Samples written after `counter` (bounded by the ring)."""
        with self.lock:
            new = self.count - counter
            if new <= 0:
                return np.zeros(0, np.float32), self.count
            new = min(new, self.RING)
            idx = self.count % self.RING
            buf = np.roll(self.ring, -idx)[-new:].copy()
            return buf, self.count

    def _run(self):
        if not IS_WIN:
            self.error = "audio capture is Windows-only"
            return
        try:
            import pyaudiowpatch as pyaudio
        except ImportError:
            self.error = "PyAudioWPatch not installed"
            return
        pa = pyaudio.PyAudio()
        stream = None
        cur_name = None
        check_t = 0
        while not self._stop:
            want = self.wanted and self.enabled
            if not want:
                if stream:
                    stream.stop_stream(); stream.close(); stream = None; cur_name = None
                time.sleep(0.3)
                continue
            if time.monotonic() - check_t > 3 or stream is None:
                check_t = time.monotonic()
                try:
                    wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
                    spk = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
                    if not spk.get("isLoopbackDevice"):
                        for lb in pa.get_loopback_device_info_generator():
                            if spk["name"] in lb["name"]:
                                spk = lb
                                break
                    if spk["name"] != cur_name:
                        if stream:
                            stream.stop_stream(); stream.close()
                        ch = max(1, int(spk["maxInputChannels"]))
                        self.rate = int(spk["defaultSampleRate"])

                        def cb(data, frames, tinfo, status, ch=ch):
                            a = np.frombuffer(data, np.float32)
                            if ch > 1:
                                a = a.reshape(-1, ch).mean(axis=1)
                            self._push(a)
                            return (None, pyaudio.paContinue)

                        stream = pa.open(format=pyaudio.paFloat32, channels=ch, rate=self.rate,
                                         input=True, input_device_index=spk["index"],
                                         frames_per_buffer=512, stream_callback=cb)
                        stream.start_stream()
                        cur_name = spk["name"]
                        self.error = None
                except Exception as e:
                    self.error = str(e)
                    stream = None
                    cur_name = None
                    time.sleep(2)
            time.sleep(0.2)


# --------------------------------------------------------------------------- USB enumeration (SetupAPI)
def _enum_usb_devices():
    """Returns {instance_id: (location_path, friendly_name)} for present USB devices."""
    import ctypes
    from ctypes import wintypes

    class SP_DEVINFO_DATA(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("ClassGuid", ctypes.c_byte * 16),
                    ("DevInst", wintypes.DWORD), ("Reserved", ctypes.c_void_p)]

    sa = ctypes.WinDLL("setupapi")
    sa.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    sa.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
    sa.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)]
    sa.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
                                               wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    sa.SetupDiGetDeviceRegistryPropertyW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), wintypes.DWORD,
                                                     ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, wintypes.DWORD,
                                                     ctypes.POINTER(wintypes.DWORD)]
    sa.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

    DIGCF_PRESENT, DIGCF_ALLCLASSES = 0x2, 0x4
    SPDRP_DEVICEDESC, SPDRP_FRIENDLYNAME, SPDRP_LOCATION_PATHS = 0x0, 0xC, 0x23

    h = sa.SetupDiGetClassDevsW(None, "USB", None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
    if not h or h == ctypes.c_void_p(-1).value:
        return {}

    def prop(d, p):
        buf = ctypes.create_string_buffer(4096)
        t = wintypes.DWORD()
        req = wintypes.DWORD()
        if not sa.SetupDiGetDeviceRegistryPropertyW(h, ctypes.byref(d), p, ctypes.byref(t), buf, 4096, ctypes.byref(req)):
            return ""
        return buf.raw[: req.value].decode("utf-16-le", "ignore").split("\x00")[0]

    out = {}
    try:
        i = 0
        while True:
            d = SP_DEVINFO_DATA()
            d.cbSize = ctypes.sizeof(d)
            if not sa.SetupDiEnumDeviceInfo(h, i, ctypes.byref(d)):
                break
            i += 1
            buf = ctypes.create_unicode_buffer(512)
            if not sa.SetupDiGetDeviceInstanceIdW(h, ctypes.byref(d), buf, 512, None):
                continue
            out[buf.value] = (prop(d, SPDRP_LOCATION_PATHS),
                              prop(d, SPDRP_FRIENDLYNAME) or prop(d, SPDRP_DEVICEDESC))
    finally:
        sa.SetupDiDestroyDeviceInfoList(h)
    return out


# --------------------------------------------------------------------------- hub
class SensorHub:
    def __init__(self, cfg):
        self.cfg = cfg
        self.cpu_total = None
        self.cpu_logical = []
        self.cpu_physical = []
        self.mem = None
        self.gpu = None                 # busiest engine on any GPU (Task Manager style)
        self.gpu_by_index = []          # [{group: percent}] per adapter, "GPU 0", "GPU 1", ...
        self._gpu_luids = []
        self.temp = None
        self.temp_source = None
        self.fan_rpm = []                # per fan RPM
        self.fan_pct = []                # per fan percent of its max speed
        self.fan = None                  # busiest fan, percent
        self.fan_status = "not checked yet"
        self.fan_measuring = False
        self.ec = None
        self.battery = None
        self.plugged = None
        self.volume = None
        self.muted = False
        self.brightness = None
        far = -1e9
        self.events = {"volume": far, "brightness": far, "battery": far}
        self.usb_events = collections.deque(maxlen=16)    # (t, side, slot_index, key, name)
        self.power_events = collections.deque(maxlen=8)   # (t, plugged, sides, slot_index)
        self.usb_listeners = []                           # callables(key, name, slot)
        self.audio = AudioCapture()
        self._stop = False
        self._phys = psutil.cpu_count(logical=False) if psutil else None

    # ----- public helpers
    def start(self):
        for fn, name in ((self._slow_loop, "sensors"), (self._fast_loop, "volbright"), (self._usb_loop, "usb")):
            threading.Thread(target=fn, name=name, daemon=True).start()
        self.audio.start()

    def stop(self):
        self._stop = True
        self.audio.stop()
        if self.fan_measuring and self.ec:
            try:
                self.ec.auto_fan()
            except Exception:
                pass

    def trigger(self, name):
        """Used by the UI 'Test' buttons."""
        now = time.monotonic()
        if name in self.events:
            self.events[name] = now
        elif name == "usb":
            slot = next(iter(self.cfg["ports"]["map"].values()), "L2")
            self.usb_events.append((now, slot[0], slot[1], "test", "Test device"))
        elif name == "charging":
            self._power_event(True, now)

    def test_usb_slot(self, slot):
        self.usb_events.append((time.monotonic(), slot[0], slot[1], "test", "Test device"))

    # ----- loops
    def _slow_loop(self):
        gpu = temp = None
        fan_retry = 0.0
        if IS_WIN:
            try:
                import pythoncom
                pythoncom.CoInitialize()
            except Exception:
                pass
            try:
                gpu = _PdhGpu()
            except Exception as e:
                log.info("GPU counters unavailable: %s", e)
            temp = _Temperature()
        if psutil:
            psutil.cpu_percent(percpu=True)
        tick = 0
        while not self._stop:
            time.sleep(0.5)
            tick += 1
            if psutil:
                try:
                    per = psutil.cpu_percent(percpu=True)
                    self.cpu_logical = per
                    self.cpu_total = sum(per) / len(per) if per else None
                    if self._phys and len(per) == 2 * self._phys:
                        self.cpu_physical = [(per[i] + per[i + 1]) / 2 for i in range(0, len(per), 2)]
                    else:
                        self.cpu_physical = per
                    self.mem = psutil.virtual_memory().percent
                    b = psutil.sensors_battery()
                    if b is not None:
                        self.battery = b.percent
                        if self.plugged is not None and b.power_plugged != self.plugged:
                            self._power_event(bool(b.power_plugged), time.monotonic())
                        self.plugged = bool(b.power_plugged)
                except Exception as e:
                    log.debug("psutil: %s", e)
            if gpu and tick % 2 == 0:
                try:
                    res = gpu.read()
                    if res is not None:
                        for luid in res:
                            if luid not in self._gpu_luids:
                                self._gpu_luids = sorted(self._gpu_luids + [luid])
                        self.gpu_by_index = [res.get(l, {}) for l in self._gpu_luids]
                        allv = [v for d in self.gpu_by_index for v in d.values()]
                        self.gpu = max(allv) if allv else 0.0
                except Exception as e:
                    log.debug("gpu: %s", e)
                    self.gpu = None
                    self.gpu_by_index = []
            if IS_WIN and time.monotonic() >= fan_retry:
                fan_retry = self._read_fans()
            if temp and tick % 4 == 0:
                try:
                    self.temp = temp.read()
                    self.temp_source = temp.source
                except Exception:
                    self.temp = None

    # ----- fans
    def fan_max(self, i):
        """Max RPM used for percentages: measured/typed value, else highest seen (min 4000)."""
        f = self.cfg["fan"]
        manual = f.get("max_rpm") or []
        if i < len(manual) and manual[i]:
            return float(manual[i])
        learned = f.get("learned") or []
        return max(4000.0, float(learned[i]) if i < len(learned) else 0.0)

    def _read_fans(self):
        """Returns the time of the next attempt (retries slowly while unavailable)."""
        try:
            if self.ec is None:
                ec = FrameworkEC()
                ec.open()
                self.ec = ec
            rpm = self.ec.fans()
        except Exception as e:
            if self.ec:
                self.ec.close()
            self.ec = None
            self.fan_rpm, self.fan_pct, self.fan = [], [], None
            msg = str(e.args[-1] if isinstance(e, OSError) and e.args else e)
            if msg != self.fan_status:
                log.info("fans: %s", msg)
            self.fan_status = msg
            return time.monotonic() + 15
        f = self.cfg["fan"]
        learned = list(f.get("learned") or [])
        grew = False
        for i, r in enumerate(rpm):
            while len(learned) <= i:
                learned.append(0)
            if r > learned[i] * 1.02 and r < 20000:
                learned[i] = int(r)
                grew = True
        if grew:
            f["learned"] = learned
            self.cfg.save_soon()
        self.fan_rpm = rpm
        self.fan_pct = [fan_percent(r, self.fan_max(i)) for i, r in enumerate(rpm)]
        self.fan = max(self.fan_pct) if self.fan_pct else None
        self.fan_status = f"Framework EC: {len(rpm)} fan(s)" if rpm else "Framework EC reports no fans"
        return 0.0

    def measure_fan_max(self, done=None, seconds=8.0):
        """Run the fans at 100% briefly, record the top RPM, then give control back
        to the EC's automatic curve. done(result_list_or_None, message)."""
        def run():
            ec = self.ec
            if ec is None:
                done and done(None, "Fan readings aren't available: " + self.fan_status)
                return
            self.fan_measuring = True
            top = []
            try:
                ec.set_duty_all(100)
                t_end = time.monotonic() + seconds
                while time.monotonic() < t_end:
                    for i, r in enumerate(ec.fans()):
                        while len(top) <= i:
                            top.append(0)
                        top[i] = max(top[i], r)
                    time.sleep(0.25)
            except Exception as e:
                done and done(None, f"Couldn't set the fan speed ({e}). You can type the max RPM instead.")
                return
            finally:
                try:
                    ec.auto_fan()
                except Exception as e:
                    log.warning("could not restore automatic fan control: %s", e)
                self.fan_measuring = False
            if not top or max(top) <= 0:
                done and done(None, "The fans didn't report any speed while at 100%.")
                return
            self.cfg["fan"]["max_rpm"] = [int(r) for r in top]
            self.cfg.save_soon()
            done and done(top, "Measured: " + ", ".join(f"Fan {i + 1} {r} RPM" for i, r in enumerate(top)))
        threading.Thread(target=run, name="fan-measure", daemon=True).start()

    def _power_event(self, plugged, now):
        side_cfg = self.cfg["ports"].get("charger_side", "auto")
        slot_idx = "2"
        if side_cfg == "auto":
            sides = "LR"
            recent = [e for e in self.usb_events if now - e[0] < 4 and e[3] != "test"]
            if recent:
                sides, slot_idx = recent[-1][1], recent[-1][2]
        else:
            sides = {"left": "L", "right": "R", "both": "LR"}.get(side_cfg, "LR")
        self.power_events.append((now, plugged, sides, slot_idx))
        self.events["battery"] = now + (2.6 if plugged else 0.2)   # popup after the flow animation

    def _fast_loop(self):
        if not IS_WIN:
            return
        try:
            import pythoncom
            pythoncom.CoInitialize()
        except Exception:
            pass
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            pass
        ep = None
        ep_t = 0
        wmi = None
        bright_fail_until = 0
        tick = 0
        while not self._stop:
            time.sleep(0.1)
            tick += 1
            # --- volume
            try:
                if ep is None or time.monotonic() - ep_t > 3:
                    ep = self._endpoint()
                    ep_t = time.monotonic()
                v = round(float(ep.GetMasterVolumeLevelScalar()) * 100, 1)
                m = bool(ep.GetMute())
                if self.volume is not None and (abs(v - self.volume) > 0.05 or m != self.muted):
                    self.events["volume"] = time.monotonic()
                self.volume, self.muted = v, m
            except Exception as e:
                log.debug("volume: %s", e)
                ep = None
            # --- screen brightness (4 Hz)
            if tick % 3 == 0 and time.monotonic() > bright_fail_until:
                try:
                    if wmi is None:
                        import win32com.client
                        wmi = win32com.client.GetObject("winmgmts:\\\\.\\root\\WMI")
                    vals = [int(r.CurrentBrightness) for r in wmi.ExecQuery("SELECT CurrentBrightness FROM WmiMonitorBrightness")]
                    if vals:
                        b = vals[0]
                        if self.brightness is not None and b != self.brightness:
                            self.events["brightness"] = time.monotonic()
                        self.brightness = b
                except Exception:
                    wmi = None
                    bright_fail_until = time.monotonic() + 30

    @staticmethod
    def _endpoint():
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        dev = AudioUtilities.GetSpeakers()
        ep = getattr(dev, "EndpointVolume", None)
        if ep is not None:
            return ep
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return cast(iface, POINTER(IAudioEndpointVolume))

    def _usb_loop(self):
        if not IS_WIN:
            return
        prev = None
        recent = {}
        while not self._stop:
            try:
                cur = _enum_usb_devices()
            except Exception as e:
                log.debug("usb enum: %s", e)
                time.sleep(2)
                continue
            if prev is not None:
                now = time.monotonic()
                for iid in set(cur) - set(prev):
                    loc, name = cur[iid]
                    if not loc:
                        continue
                    key = port_key_from_location(loc)
                    if now - recent.get(key, -10) < 1.5:
                        continue        # composite device: one animation only
                    recent[key] = now
                    slot = self.cfg["ports"]["map"].get(key)
                    for cb in list(self.usb_listeners):
                        try:
                            cb(key, name, slot)
                        except Exception:
                            pass
                    if slot:
                        self.usb_events.append((now, slot[0], slot[1], key, name))
            prev = cur
            time.sleep(0.7)
