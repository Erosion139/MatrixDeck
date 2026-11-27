"""System-tray icon (pystray). Menu actions are posted to the UI queue."""
import logging

log = logging.getLogger(__name__)


def make_icon_image(size=64):
    """An LED-matrix tile: 5x7 dots showing a little bar meter."""
    from PIL import Image, ImageDraw
    ss = 4                                         # draw large, then downsample for smooth edges
    S = size * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = S * 0.06
    d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=S * 0.16, fill=(22, 23, 28, 255),
                        outline=(255, 122, 47, 255), width=max(1, int(S * 0.035)))
    cols, rows = 5, 7
    inner = S - 2 * pad - S * 0.16
    cell = min(inner / cols, inner / rows)
    x0 = (S - cell * cols) / 2
    y0 = (S - cell * rows) / 2
    heights = [3, 5, 7, 4, 6]                      # lit dots per column, from the bottom
    for c in range(cols):
        for r in range(rows):
            on = (rows - r) <= heights[c]
            col = (255, 236, 214, 255) if on else (58, 60, 68, 255)
            m = cell * 0.16
            x, y = x0 + c * cell, y0 + r * cell
            d.ellipse([x + m, y + m, x + cell - m, y + cell - m], fill=col)
    return img.resize((size, size), Image.LANCZOS)


def start_tray(app):
    try:
        import pystray
    except Exception as e:
        log.info("tray unavailable: %s", e)
        return None
    try:
        menu = pystray.Menu(
            pystray.MenuItem("Open MatrixDeck", lambda i, it: app.ui_queue.put(("show",)), default=True),
            pystray.MenuItem("Pause LED matrices", lambda i, it: app.ui_queue.put(("pause",)),
                             checked=lambda it: app.engine.paused),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda i, it: app.ui_queue.put(("quit",))),
        )
        icon = pystray.Icon("MatrixDeck", make_icon_image(), "MatrixDeck", menu)
        icon.run_detached()
        return icon
    except Exception as e:
        log.info("tray failed: %s", e)
        return None
