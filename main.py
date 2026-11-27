"""MatrixDeck – Framework Laptop 16 LED Matrix + RGB keyboard controller.

Run:  pythonw main.py            (window)
      pythonw main.py --minimized (tray only, used by "Start with Windows")
"""
import argparse
import logging
import logging.handlers
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import Config, config_dir  # noqa: E402


def single_instance():
    if sys.platform != "win32":
        return True
    import ctypes
    k32 = ctypes.windll.kernel32
    single_instance.handle = k32.CreateMutexW(None, False, "Local\\MatrixDeckSingleInstance")
    return k32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minimized", action="store_true")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()

    handler = logging.handlers.RotatingFileHandler(os.path.join(config_dir(), "matrixdeck.log"),
                                                   maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # pythonw has no console: make sure crashes in any thread end up in the log
    crash = logging.getLogger("crash")
    sys.excepthook = lambda t, v, tb: crash.critical("unhandled error", exc_info=(t, v, tb))
    threading.excepthook = lambda a: crash.critical("thread %s crashed", a.thread.name if a.thread else "?",
                                                    exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    from config import APP_VERSION
    logging.getLogger("main").info("MatrixDeck %s starting", APP_VERSION)

    if not single_instance():
        return
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    from engine import Engine
    from keyboard_rgb import KeyboardService
    from ledmatrix import MatrixManager
    from sensors import SensorHub
    from tray import start_tray
    from ui import App

    cfg = Config()
    hub = SensorHub(cfg)
    matrices = MatrixManager(cfg)
    engine = Engine(cfg, hub, matrices)
    kb = KeyboardService(cfg, hub)

    hub.start()
    engine.start()
    if cfg["keyboard"].get("enabled", True):
        kb.start()

    app = App(cfg, engine, hub, matrices, kb)
    app.tray = start_tray(app)
    if args.minimized and cfg["start_minimized"] and app.tray is not None:
        app.withdraw()
    try:
        app.mainloop()
    finally:
        kb.stop()
        hub.stop()
        engine.stop()
        cfg.save()
        try:
            app.destroy()
        except Exception:
            pass


if __name__ == "__main__":
    main()
