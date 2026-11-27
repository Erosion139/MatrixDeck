"""tkinter user interface."""
import colorsys
import os
import queue
import subprocess
import sys
import time
import tkinter as tk
from tkinter import colorchooser, messagebox, simpledialog, ttk

import numpy as np

import autostart
from config import APP_VERSION, DECK_UNITS, KB_UNITS, MATRIX_H, MATRIX_W, PORT_SLOTS, config_dir, resource_path
from engine import LAYER_MODES, content_size, layer_mode
from keyboard_rgb import EFFECT_NAMES
from widgets import REGISTRY

BG = "#101114"
PANEL = "#17181c"
GRID = "#24262c"
ACCENT = "#ff7a2f"
TYPE_COLORS = {
    "battery": "#7bd88f", "cpu": "#5ab0ff", "memory": "#c792ea", "gpu": "#ff9e64",
    "temperature": "#ff6b6b", "waveform": "#4fd6be", "spectrum": "#41a6b5", "clock": "#e0af68",
    "volume": "#f7f7f7", "brightness": "#ffd966", "battery_overlay": "#9ece6a",
    "usb_plug": "#7aa2f7", "charging": "#b4f9f8", "fan": "#73daca",
}


def _palette():
    out = []
    for v in range(256):
        f = (v / 255) ** 0.6
        r = int(28 + (255 - 28) * f)
        g = int(29 + (236 - 29) * f)
        b = int(34 + (214 - 34) * f)
        out.append(f"#{r:02x}{g:02x}{b:02x}")
    return out


PAL = _palette()


class App(tk.Tk):
    S = 15          # pixels per LED in the layout editor
    MX, MY = 16, 34

    def __init__(self, cfg, engine, hub, matrices, keyboard):
        super().__init__()
        self.cfg, self.engine, self.hub, self.matrices, self.kb = cfg, engine, hub, matrices, keyboard
        self.ui_queue = queue.Queue()
        self.tray = None
        self.title(f"MatrixDeck {APP_VERSION} – Framework 16 LED Matrix & Keyboard")
        try:
            self.iconbitmap(resource_path("matrixdeck.ico"))
        except Exception:
            pass
        self.geometry("1060x720")
        self.minsize(940, 640)
        self.configure(bg=BG)
        self._style()
        self._build_menu()

        self.sel_uid = None
        self.drag = None
        self._loading = False
        self.prev_preview = None
        self.learning_slot = None

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=6, pady=6)
        self.tab_layout = ttk.Frame(self.nb)
        self.tab_displays = ttk.Frame(self.nb)
        self.tab_kb = ttk.Frame(self.nb)
        self.tab_ports = ttk.Frame(self.nb)
        self.tab_settings = ttk.Frame(self.nb)
        self.nb.add(self.tab_layout, text="  Widgets & layout  ")
        self.nb.add(self.tab_displays, text="  Displays  ")
        self.nb.add(self.tab_kb, text="  Keyboard RGB  ")
        self.nb.add(self.tab_ports, text="  USB ports & charging  ")
        self.nb.add(self.tab_settings, text="  Settings  ")
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self._tab_changed())

        self._build_layout(self.tab_layout)
        self._build_displays(self.tab_displays)
        self._build_keyboard(self.tab_kb)
        self._build_ports(self.tab_ports)
        self._build_settings(self.tab_settings)

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        hub.usb_listeners.append(lambda key, name, slot: self.ui_queue.put(("usb", key, name, slot)))
        keyboard.notify = lambda what: self.ui_queue.put((what,))
        self.after(100, self._tick)

    # ================================================================== styling
    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        fg = "#e6e6e6"
        st.configure(".", background=PANEL, foreground=fg, fieldbackground="#202227", bordercolor="#2c2e35",
                     lightcolor=PANEL, darkcolor=PANEL, troughcolor="#202227", font=("Segoe UI", 9))
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background="#1b1c21", foreground="#aab", padding=(10, 5))
        st.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", "#fff")])
        st.configure("TButton", background="#25272d", padding=(8, 4))
        st.map("TButton", background=[("active", "#30333a")])
        st.configure("Accent.TButton", background=ACCENT, foreground="#111")
        st.configure("Small.TButton", padding=(4, 1))
        st.map("Accent.TButton", background=[("active", "#ff9a5c")])
        st.configure("Head.TLabel", font=("Segoe UI Semibold", 11))
        st.configure("Dim.TLabel", foreground="#8a8d96")
        st.configure("TLabelframe", background=PANEL)
        st.configure("TLabelframe.Label", background=PANEL, foreground="#cfd2da")
        st.configure("Treeview", background="#1d1f24", fieldbackground="#1d1f24", foreground=fg, rowheight=22)
        st.configure("TCheckbutton", background=PANEL)
        st.map("TCheckbutton", background=[("disabled", PANEL), ("active", PANEL)], foreground=[("disabled", "#5c5f68")])
        st.map("TCombobox", fieldbackground=[("readonly", "#202227"), ("disabled", "#1a1b1f")],
               foreground=[("readonly", fg), ("disabled", "#666")],
               selectbackground=[("readonly", "#202227")], selectforeground=[("readonly", fg)])
        st.configure("TSpinbox", arrowcolor=fg)
        st.configure("TCombobox", arrowcolor=fg)
        st.configure("TRadiobutton", background=PANEL)
        self.option_add("*TCombobox*Listbox.background", "#202227")
        self.option_add("*TCombobox*Listbox.foreground", fg)

    def _build_menu(self):
        bar = tk.Menu(self)
        fm = tk.Menu(bar, tearoff=0)
        fm.add_command(label="Hide to tray", command=self.on_close)
        fm.add_separator()
        fm.add_command(label="Quit MatrixDeck", command=self.quit_app)
        bar.add_cascade(label="File", menu=fm)
        self.help_menu = tk.Menu(bar, tearoff=0)
        self.help_menu.add_command(label="About MatrixDeck", command=lambda: messagebox.showinfo(
            "About MatrixDeck", f"MatrixDeck {APP_VERSION}\nLED Matrix and RGB keyboard control for the "
            "Framework Laptop 16.", parent=self))
        bar.add_cascade(label="Help", menu=self.help_menu)
        self.config(menu=bar)

    # ================================================================== main loop glue
    def _tick(self):
        try:
            while True:
                self._handle(self.ui_queue.get_nowait())
        except queue.Empty:
            pass
        if self.state() != "withdrawn":
            tab = self.nb.index(self.nb.select())
            if tab == 0:
                self._update_preview()
            elif tab == 1 and time.monotonic() - getattr(self, "_disp_t", 0) > 2 and not self.arr_drag:
                self._disp_t = time.monotonic()
                self._refresh_display_table()
                self._arr_draw()
        self.after(80, self._tick)

    def _handle(self, msg):
        kind = msg[0]
        if kind == "show":
            self.show()
        elif kind == "quit":
            self.quit_app()
        elif kind == "pause":
            self.engine.paused = not self.engine.paused
            self.pause_var.set(self.engine.paused)
        elif kind == "usb":
            _, key, name, slot = msg
            self._usb_event(key, name, slot)
        elif kind == "kb_status":
            self._kb_refresh_devices()
        elif kind == "fan_measured":
            _, res, text = msg
            self.fan_btn.state(["!disabled"])
            self.fan_msg.set(text)
            if res:
                for var, r in zip(self.v_fanmax, res):
                    var.set(str(int(r)))
        elif kind == "kb_read":
            self._kb_load_vars()
            self.kb_status.set(self.kb.status + " – read from keyboard")
        elif kind == "kb_saved":
            self.kb_status.set(self.kb.status + " – saved to keyboard memory")

    def _tab_changed(self):
        idx = self.nb.index(self.nb.select())
        self.engine.identify = idx == 1 and self.cfg.get("identify_on_displays_tab", True)
        if idx == 0:
            self._rebuild_layout_canvas()
        elif idx == 1:
            self._arr_draw()
            self._refresh_display_table()
        elif idx == 2:
            self._kb_refresh_devices()

    def show(self):
        self.deiconify()
        self.lift()
        self.focus_force()
        self._tab_changed()

    def on_close(self):
        if self.cfg.get("close_to_tray", True) and self.tray is not None:
            self.withdraw()
            self.engine.identify = False
        else:
            self.quit_app()

    def quit_app(self):
        try:
            self.cfg.save()
        except Exception:
            pass
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.quit()

    # ================================================================== LAYOUT TAB
    def _build_layout(self, f):
        left = ttk.Frame(f)
        left.pack(side="left", fill="y", padx=(10, 6), pady=10)
        ttk.Label(left, text="Widgets", style="Head.TLabel").pack(anchor="w")
        ttk.Label(left, text="Top of the list is drawn on top", style="Dim.TLabel").pack(anchor="w", pady=(0, 4))
        self.wlist = tk.Listbox(left, width=28, height=22, exportselection=False, bg="#1d1f24", fg="#e6e6e6",
                                selectbackground=ACCENT, selectforeground="#111", highlightthickness=0,
                                borderwidth=0, activestyle="none", font=("Segoe UI", 9))
        self.wlist.pack(fill="both", expand=True)
        self.wlist.bind("<<ListboxSelect>>", self._on_list_select)
        row = ttk.Frame(left)
        row.pack(fill="x", pady=(6, 0))
        add = ttk.Menubutton(row, text="＋ Add")
        menu = tk.Menu(add, tearoff=0)
        for t, cls in REGISTRY.items():
            menu.add_command(label=cls.LABEL, command=lambda t=t: self._add_widget(t))
        add["menu"] = menu
        add.pack(side="left")
        ttk.Button(row, text="Duplicate", command=self._dup_widget).pack(side="left", padx=4)
        ttk.Button(row, text="Delete", command=self._del_widget).pack(side="left")
        row2 = ttk.Frame(left)
        row2.pack(fill="x", pady=4)
        ttk.Button(row2, text="▲ Bring forward", command=lambda: self._move_z(1)).pack(side="left")
        ttk.Button(row2, text="▼ Send back", command=lambda: self._move_z(-1)).pack(side="left", padx=4)

        center = ttk.Frame(f)
        center.pack(side="left", fill="y", padx=6, pady=10)
        ttk.Label(center, text="Matrix canvas (live)", style="Head.TLabel").pack(anchor="w")
        ttk.Label(center, text="Drag to move · drag the corner to resize", style="Dim.TLabel").pack(anchor="w")
        self.lcanvas = tk.Canvas(center, bg=BG, highlightthickness=0, width=320, height=560)
        self.lcanvas.pack(pady=4)
        self.lcanvas.bind("<ButtonPress-1>", self._lc_press)
        self.lcanvas.bind("<B1-Motion>", self._lc_drag)
        self.lcanvas.bind("<ButtonRelease-1>", self._lc_release)

        right = ttk.Frame(f)
        right.pack(side="left", fill="both", expand=True, padx=(6, 10), pady=10)
        ttk.Label(right, text="Properties", style="Head.TLabel").pack(anchor="w")
        self.props = ttk.Frame(right)
        self.props.pack(fill="x", pady=4)
        self.v_name = tk.StringVar()
        self.v_x, self.v_y, self.v_w, self.v_h = (tk.StringVar() for _ in range(4))
        self.v_rot = tk.StringVar(value="0")
        self.v_fh, self.v_fv, self.v_vis = tk.BooleanVar(), tk.BooleanVar(), tk.BooleanVar(value=True)
        self.v_bright = tk.IntVar(value=100)
        g = self.props
        ttk.Label(g, text="Name").grid(row=0, column=0, sticky="w")
        ttk.Entry(g, textvariable=self.v_name, width=24).grid(row=0, column=1, columnspan=3, sticky="we", pady=2)
        for i, (lbl, var) in enumerate((("X", self.v_x), ("Y", self.v_y), ("Width", self.v_w), ("Height", self.v_h))):
            ttk.Label(g, text=lbl).grid(row=1 + i // 2, column=(i % 2) * 2, sticky="w")
            ttk.Spinbox(g, from_=0, to=99, textvariable=var, width=6, command=self._props_changed).grid(
                row=1 + i // 2, column=(i % 2) * 2 + 1, sticky="w", pady=2)
        ttk.Label(g, text="Rotation").grid(row=3, column=0, sticky="w")
        self.rot_combo = ttk.Combobox(g, textvariable=self.v_rot, values=["0", "90", "180", "270"], width=5, state="readonly")
        self.rot_combo.grid(row=3, column=1, sticky="w")
        self.rot_combo.bind("<<ComboboxSelected>>", lambda e: self._rotation_changed())
        ttk.Button(g, text="↻ Rotate 90°", command=self._rotate_btn).grid(row=3, column=2, columnspan=2, sticky="w")
        ttk.Checkbutton(g, text="Flip horizontal", variable=self.v_fh, command=self._props_changed).grid(row=4, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(g, text="Flip vertical", variable=self.v_fv, command=self._props_changed).grid(row=4, column=2, columnspan=2, sticky="w")
        ttk.Checkbutton(g, text="Enabled", variable=self.v_vis, command=self._props_changed).grid(row=5, column=0, columnspan=2, sticky="w")
        ttk.Label(g, text="Layering").grid(row=6, column=0, sticky="w")
        self.v_layer = tk.StringVar()
        self.layer_combo = ttk.Combobox(g, textvariable=self.v_layer, values=[l for _, l in LAYER_MODES],
                                        state="readonly", width=30)
        self.layer_combo.grid(row=6, column=1, columnspan=3, sticky="w", pady=2)
        self.layer_combo.bind("<<ComboboxSelected>>", lambda e: self._layer_changed())
        self.v_outline = tk.BooleanVar(value=True)
        self.outline_chk = ttk.Checkbutton(g, text="Dark outline around its pixels", variable=self.v_outline,
                                           command=self._layer_changed)
        self.outline_chk.grid(row=7, column=1, columnspan=3, sticky="w")
        ttk.Label(g, text="Brightness").grid(row=10, column=0, sticky="w")
        self.bright_scale = ttk.Scale(g, from_=0, to=255, variable=self.v_bright, command=lambda v: self._props_changed())
        self.bright_scale.grid(row=10, column=1, columnspan=2, sticky="we")
        self.bright_lbl = ttk.Label(g, text="", width=4)
        self.bright_lbl.grid(row=10, column=3, sticky="w")
        self.min_lbl = ttk.Label(g, text="", style="Dim.TLabel")
        self.min_lbl.grid(row=11, column=0, columnspan=4, sticky="w", pady=(2, 0))
        self.test_btn = ttk.Button(g, text="▶ Test / preview", command=self._test_widget)
        self.test_btn.grid(row=12, column=0, columnspan=2, sticky="w", pady=4)
        g.columnconfigure(1, weight=1)
        self.v_name.trace_add("write", lambda *a: self._props_changed())
        for v in (self.v_x, self.v_y, self.v_w, self.v_h):
            v.trace_add("write", lambda *a: self._props_changed())

        ttk.Separator(right).pack(fill="x", pady=6)
        ttk.Label(right, text="Widget options", style="Head.TLabel").pack(anchor="w")
        # scrollable options area (some widgets have many options)
        wrap = ttk.Frame(right)
        wrap.pack(fill="both", expand=True, pady=4)
        self.opt_canvas = tk.Canvas(wrap, bg=PANEL, highlightthickness=0, borderwidth=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.opt_canvas.yview)
        self.opt_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.opt_canvas.pack(side="left", fill="both", expand=True)
        self.opt_frame = ttk.Frame(self.opt_canvas)
        self.opt_canvas.create_window((0, 0), window=self.opt_frame, anchor="nw")
        self.opt_frame.bind("<Configure>", lambda e: self.opt_canvas.configure(scrollregion=self.opt_canvas.bbox("all")))

        def wheel(e):
            if self.opt_frame.winfo_height() > self.opt_canvas.winfo_height():
                self.opt_canvas.yview_scroll(int(-e.delta / 120) or (-1 if e.num == 4 else 1), "units")
        self.opt_canvas.bind("<Enter>", lambda e: (self.opt_canvas.bind_all("<MouseWheel>", wheel),
                                                   self.opt_canvas.bind_all("<Button-4>", wheel),
                                                   self.opt_canvas.bind_all("<Button-5>", wheel)))
        self.opt_canvas.bind("<Leave>", lambda e: (self.opt_canvas.unbind_all("<MouseWheel>"),
                                                   self.opt_canvas.unbind_all("<Button-4>"),
                                                   self.opt_canvas.unbind_all("<Button-5>")))

        self._refresh_list()
        self._rebuild_layout_canvas()

    # ---------- helpers
    def _W(self):
        return self.cfg.canvas_width()

    def _wcfg(self, uid):
        for w in self.cfg["widgets"]:
            if w["uid"] == uid:
                return w
        return None

    def _min_target(self, w):
        cls = REGISTRY.get(w["type"])
        mw, mh = cls.MIN if cls else (1, 1)
        if cls and cls.CANVAS_SPACE:
            return mw, mh
        return (mh, mw) if int(w.get("rotation", 0)) in (90, 270) else (mw, mh)

    def _refresh_list(self):
        self.wlist.delete(0, "end")
        self._list_uids = []
        W = self._W()
        for w in reversed(self.cfg["widgets"]):
            cls = REGISTRY.get(w["type"])
            tag = "" if w.get("visible", True) else "  (off)"
            if w["x"] >= W:
                tag += "  (off-canvas)"
            self.wlist.insert("end", f"{w['name']}  ·  {cls.LABEL if cls else w['type']}{tag}")
            self._list_uids.append(w["uid"])
        if self.sel_uid in self._list_uids:
            i = self._list_uids.index(self.sel_uid)
            self.wlist.selection_set(i)
            self.wlist.see(i)

    def _on_list_select(self, _e=None):
        sel = self.wlist.curselection()
        if sel:
            self._select(self._list_uids[sel[0]])

    def _select(self, uid):
        self.sel_uid = uid
        self._load_props()
        self._draw_rects()
        if uid in getattr(self, "_list_uids", []):
            i = self._list_uids.index(uid)
            self.wlist.selection_clear(0, "end")
            self.wlist.selection_set(i)

    # ---------- canvas drawing
    def _rebuild_layout_canvas(self):
        c = self.lcanvas
        c.delete("all")
        W = self._W()
        S, MX, MY = self.S, self.MX, self.MY
        c.config(width=W * S + 2 * MX + 8, height=MATRIX_H * S + MY + 14)
        order = self.cfg.matrix_order()
        for i in range(self.cfg["matrix_count"]):
            x0 = MX + i * MATRIX_W * S + (i * 8)
            c.create_rectangle(x0 - 4, MY - 4, x0 + MATRIX_W * S + 4, MY + MATRIX_H * S + 4, fill="#16171b", outline="#2b2d33")
            label = f"Matrix {order[i]}" if i < len(order) else "Matrix ?"
            side = "left" if i == 0 else "right"
            c.create_text(x0 + MATRIX_W * S / 2, MY - 18, text=f"{label}  ({side})", fill="#9aa0aa", font=("Segoe UI", 9))
        self.led_items = {}
        for y in range(MATRIX_H):
            for x in range(W):
                px, py = self._cell_px(x, y)
                self.led_items[(y, x)] = c.create_oval(px + 2, py + 2, px + S - 2, py + S - 2, fill=PAL[0], outline="")
        self.prev_preview = None
        self._draw_rects()

    def _cell_px(self, x, y):
        """Canvas pixel of LED cell (x, y) – adds a visual gap between modules."""
        return self.MX + x * self.S + (x // MATRIX_W) * 8, self.MY + y * self.S

    def _px_cell(self, px, py):
        # inverse of _cell_px, tolerant of the gap
        W = self._W()
        best = 0
        for x in range(W + 1):
            cx, _ = self._cell_px(x, 0)
            if cx <= px:
                best = x
        fx = best + (px - self._cell_px(best, 0)[0]) / self.S
        fy = (py - self.MY) / self.S
        return fx, fy

    def _rect_px(self, w):
        W = self._W()
        x, y = int(w["x"]), int(w["y"])
        x1 = min(W, x + int(w["w"])) - 1
        y1 = min(MATRIX_H, y + int(w["h"])) - 1
        a = self._cell_px(x, y)
        b = self._cell_px(x1, y1)
        return a[0], a[1], b[0] + self.S, b[1] + self.S

    def _draw_rects(self):
        c = self.lcanvas
        c.delete("wrect")
        W = self._W()
        for w in self.cfg["widgets"]:
            if w["x"] >= W or not w.get("visible", True) and w["uid"] != self.sel_uid:
                continue
            col = TYPE_COLORS.get(w["type"], "#aaa")
            sel = w["uid"] == self.sel_uid
            x0, y0, x1, y1 = self._rect_px(w)
            cls = REGISTRY.get(w["type"])
            dash = (4, 3) if cls and layer_mode(cls(), w) != "blend" else None
            c.create_rectangle(x0, y0, x1, y1, outline=col, width=3 if sel else 1, dash=dash, tags="wrect")
            if sel:
                c.create_rectangle(x1 - 9, y1 - 9, x1, y1, fill=col, outline="", tags="wrect")
                rot = int(w.get("rotation", 0))
                txt = w["name"] + (f"  ↻{rot}" if rot else "")
                c.create_text(x0 + 3, y0 + 2, text=txt, anchor="nw", fill=col, font=("Segoe UI", 8, "bold"), tags="wrect")

    def _update_preview(self):
        frame = self.engine.last_layout
        if frame.shape[1] != self._W():
            return
        prev = self.prev_preview
        c = self.lcanvas
        if prev is None or prev.shape != frame.shape:
            changed = np.argwhere(np.ones_like(frame, bool))
        else:
            changed = np.argwhere(frame != prev)
        for y, x in changed:
            item = self.led_items.get((y, x))
            if item:
                c.itemconfig(item, fill=PAL[frame[y, x]])
        self.prev_preview = frame.copy()

    # ---------- mouse
    def _lc_press(self, e):
        fx, fy = self._px_cell(e.x, e.y)
        sel = self._wcfg(self.sel_uid) if self.sel_uid else None
        if sel:
            x0, y0, x1, y1 = self._rect_px(sel)
            if x1 - 12 <= e.x <= x1 + 3 and y1 - 12 <= e.y <= y1 + 3:
                self.drag = {"mode": "resize", "fx": fx, "fy": fy, "orig": dict(sel)}
                return
        W = self._W()
        hit = None
        for w in reversed(self.cfg["widgets"]):  # topmost first
            if w["x"] >= W:
                continue
            if w["x"] <= fx < w["x"] + w["w"] and w["y"] <= fy < w["y"] + w["h"]:
                if w["uid"] == self.sel_uid:
                    hit = w
                    break
                if hit is None:
                    hit = w
        if hit:
            self._select(hit["uid"])
            self.drag = {"mode": "move", "fx": fx, "fy": fy, "orig": dict(hit)}
        else:
            self.drag = None

    def _lc_drag(self, e):
        if not self.drag:
            return
        w = self._wcfg(self.sel_uid)
        if not w:
            return
        fx, fy = self._px_cell(e.x, e.y)
        dx = int(round(fx - self.drag["fx"]))
        dy = int(round(fy - self.drag["fy"]))
        o = self.drag["orig"]
        W = self._W()
        if self.drag["mode"] == "move":
            w["x"] = max(0, min(W - min(o["w"], W), o["x"] + dx))
            w["y"] = max(0, min(MATRIX_H - o["h"], o["y"] + dy))
        else:
            mw, mh = self._min_target(w)
            w["w"] = max(mw, min(W - o["x"], o["w"] + dx))
            w["h"] = max(mh, min(MATRIX_H - o["y"], o["h"] + dy))
        self._draw_rects()
        self._load_props(geometry_only=True)

    def _lc_release(self, _e):
        if self.drag:
            self.drag = None
            self.cfg.save_soon()

    # ---------- properties
    def _load_props(self, geometry_only=False):
        w = self._wcfg(self.sel_uid)
        self._loading = True
        try:
            if not w:
                for v in (self.v_name, self.v_x, self.v_y, self.v_w, self.v_h):
                    v.set("")
                self._build_options(None)
                return
            self.v_x.set(str(w["x"])); self.v_y.set(str(w["y"]))
            self.v_w.set(str(w["w"])); self.v_h.set(str(w["h"]))
            if geometry_only:
                return
            cls = REGISTRY.get(w["type"])
            self.v_name.set(w["name"])
            self.v_rot.set(str(int(w.get("rotation", 0))))
            self.v_fh.set(bool(w.get("flip_h"))); self.v_fv.set(bool(w.get("flip_v")))
            self.v_vis.set(bool(w.get("visible", True)))
            self.v_bright.set(int(w.get("brightness", 100)))
            mode = layer_mode(cls(), w)
            self.v_layer.set(dict(LAYER_MODES)[mode])
            self.v_outline.set(bool(w.get("layer_outline", True)))
            self.outline_chk.state(["!disabled"] if mode == "pixels" else ["disabled"])
            self.bright_lbl.config(text=str(int(w.get("brightness", 100))))
            mw, mh = cls.MIN
            self.min_lbl.config(text=f"Minimum size: {mw} long × {mh} wide" +
                                ("   (draws in whole-canvas space)" if cls.CANVAS_SPACE else ""))
            self.rot_combo.config(state="disabled" if cls.CANVAS_SPACE else "readonly")
            if cls.TEST_EVENT:
                self.test_btn.grid()
            else:
                self.test_btn.grid_remove()
            self._build_options(w)
        finally:
            self._loading = False

    def _props_changed(self):
        if self._loading:
            return
        w = self._wcfg(self.sel_uid)
        if not w:
            return

        def num(v, d):
            try:
                return int(float(v.get()))
            except (ValueError, tk.TclError):
                return d
        W = self._W()
        mw, mh = self._min_target(w)
        w["name"] = self.v_name.get() or w["name"]
        w["w"] = max(mw, min(W, num(self.v_w, w["w"])))
        w["h"] = max(mh, min(MATRIX_H, num(self.v_h, w["h"])))
        w["x"] = max(0, min(W - w["w"], num(self.v_x, w["x"])))
        w["y"] = max(0, min(MATRIX_H - w["h"], num(self.v_y, w["y"])))
        w["flip_h"], w["flip_v"] = self.v_fh.get(), self.v_fv.get()
        w["visible"] = self.v_vis.get()
        w["brightness"] = int(float(self.v_bright.get()))
        self.bright_lbl.config(text=str(w["brightness"]))
        self._draw_rects()
        self.cfg.save_soon()
        if self.wlist.curselection():
            i = self.wlist.curselection()[0]
            cls = REGISTRY.get(w["type"])
            self.wlist.delete(i)
            self.wlist.insert(i, f"{w['name']}  ·  {cls.LABEL}" + ("" if w["visible"] else "  (off)"))
            self.wlist.selection_set(i)

    def _layer_changed(self):
        w = self._wcfg(self.sel_uid)
        if not w or self._loading:
            return
        label = self.v_layer.get()
        mode = next((k for k, l in LAYER_MODES if l == label), "blend")
        w["layer"] = mode
        w["layer_outline"] = self.v_outline.get()
        w.get("opts", {}).pop("opaque", None)       # superseded by "layer"
        self.outline_chk.state(["!disabled"] if mode == "pixels" else ["disabled"])
        self._draw_rects()
        self.cfg.save_soon()

    def _set_rotation(self, w, new_rot):
        old = int(w.get("rotation", 0))
        if (old in (90, 270)) != (new_rot in (90, 270)):
            # keep the same content size: swap the footprint
            w["w"], w["h"] = w["h"], w["w"]
        w["rotation"] = new_rot
        W = self._W()
        w["w"] = min(w["w"], W)
        w["h"] = min(w["h"], MATRIX_H)
        w["x"] = max(0, min(W - w["w"], w["x"]))
        w["y"] = max(0, min(MATRIX_H - w["h"], w["y"]))

    def _rotation_changed(self):
        w = self._wcfg(self.sel_uid)
        if w:
            self._set_rotation(w, int(self.v_rot.get()))
            self._load_props()
            self._draw_rects()
            self.cfg.save_soon()

    def _rotate_btn(self):
        w = self._wcfg(self.sel_uid)
        cls = REGISTRY.get(w["type"]) if w else None
        if w and not cls.CANVAS_SPACE:
            self._set_rotation(w, (int(w.get("rotation", 0)) + 90) % 360)
            self._load_props()
            self._draw_rects()
            self.cfg.save_soon()

    def _test_widget(self):
        w = self._wcfg(self.sel_uid)
        cls = REGISTRY.get(w["type"]) if w else None
        if cls and cls.TEST_EVENT:
            self.hub.trigger(cls.TEST_EVENT)

    def _build_options(self, w):
        for ch in self.opt_frame.winfo_children():
            ch.destroy()
        self.opt_canvas.yview_moveto(0)
        if not w:
            ttk.Label(self.opt_frame, text="Select a widget.", style="Dim.TLabel").grid(row=0, column=0)
            return
        cls = REGISTRY[w["type"]]
        inst = cls()
        opts = w.setdefault("opts", {})
        for r, (key, label, kind, default, extra) in enumerate(cls.OPTIONS):
            cur = inst.opt(w, key)
            ttk.Label(self.opt_frame, text=label).grid(row=r, column=0, sticky="w", pady=1, padx=(0, 8))
            if kind == "bool":
                var = tk.BooleanVar(value=bool(cur))
                ttk.Checkbutton(self.opt_frame, variable=var,
                                command=lambda k=key, v=var: self._set_opt(k, v.get())).grid(row=r, column=1, sticky="w")
            elif kind == "order":
                self._order_option(r, key, list(cur or []), list(extra))
            elif kind == "choice":
                var = tk.StringVar(value=str(cur))
                cb = ttk.Combobox(self.opt_frame, textvariable=var, values=extra, state="readonly", width=12)
                cb.grid(row=r, column=1, sticky="w")
                cb.bind("<<ComboboxSelected>>", lambda e, k=key, v=var: self._set_opt(k, v.get()))
            else:
                lo, hi, step = extra
                var = tk.StringVar(value=str(cur))
                sb = ttk.Spinbox(self.opt_frame, from_=lo, to=hi, increment=step, textvariable=var, width=8)
                sb.grid(row=r, column=1, sticky="w")

                def upd(*_a, k=key, v=var, kind=kind, lo=lo, hi=hi):
                    try:
                        val = float(v.get())
                    except ValueError:
                        return
                    val = max(lo, min(hi, val))
                    self._set_opt(k, int(val) if kind == "int" else round(val, 3))
                var.trace_add("write", upd)
        _ = opts

    def _order_option(self, row, key, order, choices):
        """Checklist with ▲/▼: ticked items are used, top to bottom = drawing order."""
        fr = ttk.Frame(self.opt_frame)
        fr.grid(row=row, column=1, sticky="w", pady=2)
        lb = tk.Listbox(fr, height=len(choices), width=20, exportselection=False, activestyle="none",
                        bg="#1d1f24", fg="#e6e6e6", selectbackground=ACCENT, selectforeground="#111",
                        highlightthickness=0, borderwidth=0, font=("Segoe UI", 9))
        lb.pack(side="top", anchor="w")
        st = {"order": [c for c in order if c in choices]}

        def items():
            return st["order"] + [c for c in choices if c not in st["order"]]

        def redraw(sel=None):
            lb.delete(0, "end")
            for it in items():
                lb.insert("end", ("☑  " if it in st["order"] else "☐  ") + it)
                if it not in st["order"]:
                    lb.itemconfig("end", fg="#6c707a")
            if sel is not None and sel in items():
                i = items().index(sel)
                lb.selection_set(i)
                lb.see(i)

        def selected():
            cs = lb.curselection()
            return items()[cs[0]] if cs else None

        def commit(sel):
            self._set_opt(key, list(st["order"]))
            redraw(sel)

        def toggle(_e=None):
            it = selected()
            if it is None:
                return
            if it in st["order"]:
                st["order"].remove(it)
            else:
                st["order"].append(it)
            commit(it)

        def move(d):
            it = selected()
            if it not in st["order"]:
                return
            i = st["order"].index(it)
            j = max(0, min(len(st["order"]) - 1, i + d))
            st["order"].insert(j, st["order"].pop(i))
            commit(it)

        lb.bind("<Double-Button-1>", toggle)
        lb.bind("<space>", toggle)
        btns = ttk.Frame(fr)
        btns.pack(side="top", anchor="w", pady=(3, 0))
        ttk.Button(btns, text="▲", width=2, style="Small.TButton", command=lambda: move(-1)).pack(side="left")
        ttk.Button(btns, text="▼", width=2, style="Small.TButton", command=lambda: move(1)).pack(side="left", padx=3)
        ttk.Button(btns, text="On/off", width=6, style="Small.TButton", command=toggle).pack(side="left")
        redraw()

    def _set_opt(self, key, value):
        w = self._wcfg(self.sel_uid)
        if w:
            w.setdefault("opts", {})[key] = value
            self.cfg.save_soon()

    # ---------- add / remove / z
    def _add_widget(self, typ):
        cls = REGISTRY[typ]
        ids = [int(w["uid"][1:]) for w in self.cfg["widgets"] if w["uid"][1:].isdigit()]
        uid = f"w{max(ids, default=0) + 1}"
        W = self._W()
        cw, ch = cls.DEFAULT
        rot = 0
        if not cls.CANVAS_SPACE and cw > W and ch <= W:
            rot = 270
        w = {"uid": uid, "type": typ, "name": cls.LABEL, "x": 0, "y": 0, "w": cw, "h": ch,
             "rotation": 0, "flip_h": False, "flip_v": False, "brightness": 120 if not cls.OVERLAY else 200,
             "visible": True, "opts": {}}
        if cls.CANVAS_SPACE:
            w["w"], w["h"] = W, MATRIX_H
        elif rot:
            self._set_rotation(w, rot)
        w["w"], w["h"] = min(w["w"], W), min(w["h"], MATRIX_H)
        self.cfg["widgets"].append(w)
        self.sel_uid = uid
        self._refresh_list()
        self._select(uid)
        self.cfg.save_soon()

    def _dup_widget(self):
        w = self._wcfg(self.sel_uid)
        if not w:
            return
        import copy
        n = copy.deepcopy(w)
        ids = [int(x["uid"][1:]) for x in self.cfg["widgets"] if x["uid"][1:].isdigit()]
        n["uid"] = f"w{max(ids, default=0) + 1}"
        n["name"] = w["name"] + " copy"
        self.cfg["widgets"].append(n)
        self._refresh_list()
        self._select(n["uid"])
        self.cfg.save_soon()

    def _del_widget(self):
        w = self._wcfg(self.sel_uid)
        if w and messagebox.askyesno("Delete widget", f"Delete '{w['name']}'?"):
            self.cfg["widgets"].remove(w)
            self.sel_uid = None
            self._refresh_list()
            self._load_props()
            self._draw_rects()
            self.cfg.save_soon()

    def _move_z(self, d):
        ws = self.cfg["widgets"]
        w = self._wcfg(self.sel_uid)
        if not w:
            return
        i = ws.index(w)
        j = max(0, min(len(ws) - 1, i + d))
        ws.insert(j, ws.pop(i))
        self._refresh_list()
        self._draw_rects()
        self.cfg.save_soon()

    # ================================================================== DISPLAYS TAB
    U = 52           # px per matrix-module width in the arrangement editor
    AX, AY, AH = 40, 50, 210

    def _build_displays(self, f):
        top = ttk.Frame(f)
        top.pack(fill="x", padx=12, pady=(10, 0))
        ttk.Label(top, text="Arrange your LED matrix modules", style="Head.TLabel").pack(side="left")
        ttk.Label(f, text="While this tab is open every module shows its ID number. Slide the tiles so they match "
                          "where each number appears on your laptop.", style="Dim.TLabel", wraplength=900).pack(
            anchor="w", padx=12)

        opts = ttk.Frame(f)
        opts.pack(fill="x", padx=12, pady=6)
        ttk.Label(opts, text="Number of matrix modules:").pack(side="left")
        self.v_count = tk.IntVar(value=self.cfg["matrix_count"])
        for n in (1, 2):
            ttk.Radiobutton(opts, text=str(n), value=n, variable=self.v_count, command=self._count_changed).pack(side="left", padx=4)
        ttk.Button(opts, text="⇄ Swap modules", command=self._swap_modules).pack(side="left", padx=(20, 4))
        ttk.Button(opts, text="◀ Shift keyboard", command=lambda: self._shift_kb(-1)).pack(side="left", padx=4)
        ttk.Button(opts, text="Shift keyboard ▶", command=lambda: self._shift_kb(1)).pack(side="left", padx=4)
        self.v_ident = tk.BooleanVar(value=self.cfg.get("identify_on_displays_tab", True))
        ttk.Checkbutton(opts, text="Show IDs on the modules", variable=self.v_ident,
                        command=self._ident_changed).pack(side="left", padx=16)

        self.acanvas = tk.Canvas(f, bg=BG, highlightthickness=0, height=self.AY + self.AH + 50,
                                 width=self.AX * 2 + DECK_UNITS * self.U)
        self.acanvas.pack(padx=12, pady=4, anchor="w")
        self.acanvas.bind("<ButtonPress-1>", self._arr_press)
        self.acanvas.bind("<B1-Motion>", self._arr_motion)
        self.acanvas.bind("<ButtonRelease-1>", self._arr_release)
        self.arr_drag = None

        bf = ttk.Frame(f)
        bf.pack(fill="x", padx=12, pady=4)
        ttk.Label(bf, text="Master LED brightness").pack(side="left")
        self.v_gb = tk.IntVar(value=self.cfg["global_brightness"])
        ttk.Scale(bf, from_=5, to=255, variable=self.v_gb, length=260,
                  command=lambda v: self._set_cfg("global_brightness", int(float(v)))).pack(side="left", padx=8)
        ttk.Label(bf, text="(each widget also has its own brightness)", style="Dim.TLabel").pack(side="left")

        lf = ttk.LabelFrame(f, text=" Detected modules (IDs are remembered by the connector each module is plugged into) ")
        lf.pack(fill="both", expand=True, padx=12, pady=8)
        cols = ("id", "status", "port", "serial", "location", "flip", "rate")
        self.dtree = ttk.Treeview(lf, columns=cols, show="headings", height=4)
        for c_, t, wd in zip(cols, ("ID", "Status", "Port", "USB serial", "USB location", "Mirroring", "Refresh"),
                             (36, 200, 60, 120, 90, 90, 120)):
            self.dtree.heading(c_, text=t)
            self.dtree.column(c_, width=wd, anchor="w")
        self.dtree.pack(fill="both", expand=True, side="left", padx=4, pady=4)
        side = ttk.Frame(lf)
        side.pack(side="left", fill="y", padx=6)
        ttk.Button(side, style="Small.TButton", text="Change ID…", command=self._change_id).pack(fill="x", pady=1)
        ttk.Button(side, style="Small.TButton", text="Flip upside-down", command=lambda: self._toggle_flip("flip_v")).pack(fill="x", pady=1)
        ttk.Button(side, style="Small.TButton", text="Mirror left-right", command=lambda: self._toggle_flip("flip_h")).pack(fill="x", pady=1)
        ttk.Button(side, style="Small.TButton", text="Forget", command=self._forget_display).pack(fill="x", pady=1)
        ttk.Button(side, style="Small.TButton", text="Reconnect modules", command=self._reconnect).pack(fill="x", pady=(8, 1))
        ttk.Button(side, style="Small.TButton", text="Reset all IDs", command=self._reset_ids).pack(fill="x", pady=1)
        if not self.matrices.available:
            ttk.Label(lf, text="pyserial missing – install requirements.", style="Dim.TLabel").pack()

    def _set_cfg(self, k, v):
        self.cfg[k] = v
        self.cfg.save_soon()

    def _ident_changed(self):
        self.cfg["identify_on_displays_tab"] = self.v_ident.get()
        self._tab_changed()
        self.cfg.save_soon()

    def _tokens_valid(self):
        """Make the arrangement consistent with matrix_count."""
        n = self.cfg["matrix_count"]
        toks = list(self.cfg["arrangement"])
        mids = [t for t in toks if t.startswith("M")]
        if len(mids) < n:
            have = {int(t[1:]) for t in mids}
            pool = sorted(set(self.matrices.devices) | {int(k) for k in self.cfg["displays"]["known"]} | {1, 2})
            for i in pool:
                if len(mids) >= n:
                    break
                if i not in have:
                    mids.append(f"M{i}")
                    have.add(i)
        mids = mids[:n]
        out, mi = [], 0
        for t in toks:
            if t == "KB":
                out.append("KB")
            elif t.startswith("M") or t == "SP":
                if mi < len(mids):
                    out.append(mids[mi]); mi += 1
                else:
                    out.append("SP")
        while mi < len(mids):
            out.append(mids[mi]); mi += 1
        if "KB" not in out:
            out.insert(1, "KB")
        while len([t for t in out if t != "KB"]) < 2:
            out.append("SP")
        self.cfg["arrangement"] = out

    def _count_changed(self):
        self.cfg["matrix_count"] = self.v_count.get()
        self._tokens_valid()
        self.cfg.save_soon()
        self._arr_draw()
        self._refresh_list()

    def _swap_modules(self):
        toks = self.cfg["arrangement"]
        idx = [i for i, t in enumerate(toks) if t.startswith("M")]
        if len(idx) == 2:
            a, b = idx
            toks[a], toks[b] = toks[b], toks[a]
        elif len(idx) == 1:
            sp = [i for i, t in enumerate(toks) if t == "SP"]
            if sp:
                toks[idx[0]], toks[sp[0]] = toks[sp[0]], toks[idx[0]]
        self.cfg.save_soon()
        self._arr_draw()

    def _shift_kb(self, d):
        toks = self.cfg["arrangement"]
        i = toks.index("KB")
        j = i + d
        if 0 <= j < len(toks):
            toks[i], toks[j] = toks[j], toks[i]
            self.cfg.save_soon()
            self._arr_draw()

    def _tok_w(self, t):
        return KB_UNITS * self.U if t == "KB" else self.U

    def _arr_draw(self):
        self._tokens_valid()
        c = self.acanvas
        c.delete("all")
        U, AX, AY, AH = self.U, self.AX, self.AY, self.AH
        total = DECK_UNITS * U
        c.create_rectangle(AX - 14, AY - 30, AX + total + 14, AY + AH + 26, fill="#1a1b20", outline="#2e3037", width=2)
        c.create_text(AX + total / 2, AY - 18, text="▲ screen hinge", fill="#6c707a", font=("Segoe UI", 8))
        c.create_text(AX + total / 2, AY + AH + 14, text="touchpad ▼", fill="#6c707a", font=("Segoe UI", 8))
        c.create_text(AX - 26, AY + AH / 2, text="L", fill="#6c707a", font=("Segoe UI", 10, "bold"))
        c.create_text(AX + total + 26, AY + AH / 2, text="R", fill="#6c707a", font=("Segoe UI", 10, "bold"))
        toks = self._display_order()
        x = AX
        for t in toks:
            w = self._tok_w(t)
            if self.arr_drag and self.arr_drag["tok"] == t:
                x += w
                continue
            self._draw_tok(t, x)
            x += w
        if self.arr_drag:
            self._draw_tok(self.arr_drag["tok"], self.arr_drag["x"], dragging=True)

    def _display_order(self):
        toks = list(self.cfg["arrangement"])
        if not self.arr_drag:
            return toks
        t = self.arr_drag["tok"]
        rest = [o for o in toks if o != t]
        center = self.arr_drag["x"] + self._tok_w(t) / 2
        x = self.AX
        pos = len(rest)
        for i, o in enumerate(rest):
            if center < x + self._tok_w(o) / 2:
                pos = i
                break
            x += self._tok_w(o)
        rest.insert(pos, t)
        return rest

    def _draw_tok(self, t, x, dragging=False):
        c = self.acanvas
        AY, AH, U = self.AY, self.AH, self.U
        w = self._tok_w(t)
        if t == "KB":
            c.create_rectangle(x + 3, AY, x + w - 3, AY + AH, fill="#22242a", outline="#3a3d45", width=2)
            rows = 6
            kh = (AH - 20) / rows
            for r in range(rows):
                n = 14 if r else 15
                kw = (w - 20) / n
                for k in range(n):
                    kx = x + 10 + k * kw
                    ky = AY + 10 + r * kh
                    c.create_rectangle(kx + 1, ky + 1, kx + kw - 2, ky + kh - 3, fill="#2d3038", outline="")
            c.create_text(x + w / 2, AY + AH / 2, text="Keyboard", fill="#9aa0aa", font=("Segoe UI", 11, "bold"))
        elif t == "SP":
            c.create_rectangle(x + 3, AY, x + w - 3, AY + AH, fill="#1c1d22", outline="#33353c", dash=(3, 3))
            c.create_text(x + w / 2, AY + AH / 2, text="spacer", angle=90, fill="#555963", font=("Segoe UI", 9))
        else:
            mid = int(t[1:])
            connected = mid in self.matrices.devices
            outline = ACCENT if dragging else ("#7bd88f" if connected else "#6b6f78")
            c.create_rectangle(x + 3, AY, x + w - 3, AY + AH, fill="#0e0f12", outline=outline, width=3 if dragging else 2)
            for r in range(17):
                for k in range(4):
                    px = x + 10 + k * (w - 20) / 3.4
                    py = AY + 8 + r * (AH - 16) / 17
                    c.create_oval(px, py, px + 3, py + 3, fill="#30323a", outline="")
            c.create_text(x + w / 2, AY + AH / 2 - 8, text=str(mid), fill="#fff", font=("Segoe UI", 26, "bold"))
            c.create_text(x + w / 2, AY + AH / 2 + 24, text="online" if connected else "offline",
                          fill="#7bd88f" if connected else "#8a8d96", font=("Segoe UI", 8))

    def _tok_at(self, px):
        x = self.AX
        for t in self.cfg["arrangement"]:
            w = self._tok_w(t)
            if x <= px < x + w:
                return t, x
            x += w
        return None, None

    def _arr_press(self, e):
        if not (self.AY <= e.y <= self.AY + self.AH):
            return
        t, x = self._tok_at(e.x)
        if t:
            self.arr_drag = {"tok": t, "x": x, "off": e.x - x}

    def _arr_motion(self, e):
        if self.arr_drag:
            w = self._tok_w(self.arr_drag["tok"])
            self.arr_drag["x"] = max(self.AX - 10, min(self.AX + DECK_UNITS * self.U - w + 10, e.x - self.arr_drag["off"]))
            self._arr_draw()

    def _arr_release(self, _e):
        if self.arr_drag:
            self.cfg["arrangement"] = self._display_order()
            self.arr_drag = None
            self.cfg.save_soon()
            self._arr_draw()
            self._rebuild_layout_canvas()

    def _refresh_display_table(self):
        sel = self.dtree.selection()
        sel_id = self.dtree.item(sel[0])["values"][0] if sel else None
        self.dtree.delete(*self.dtree.get_children())
        known = self.cfg["displays"]["known"]
        ids = sorted({int(k) for k in known} | set(self.matrices.devices)
                     | {b["id"] for b in self.matrices.backoff.values() if b.get("id")})
        for i in ids:
            rec = known.get(str(i), {})
            dev = self.matrices.devices.get(i)
            flips = ", ".join(n for k, n in (("flip_v", "upside-down"), ("flip_h", "mirrored")) if rec.get(k)) or "–"
            iid = self.dtree.insert("", "end", values=(i, self.matrices.status_text(i),
                                                       dev.port if dev else "", rec.get("serial", ""),
                                                       rec.get("location", ""), flips,
                                                       f"{dev.fps():.0f} fps {dev.mode}" if dev else ""))
            if sel_id == i:
                self.dtree.selection_set(iid)

    def _selected_display(self):
        sel = self.dtree.selection()
        if not sel:
            messagebox.showinfo("Displays", "Select a module in the list first.")
            return None
        return int(self.dtree.item(sel[0])["values"][0])

    def _toggle_flip(self, key):
        i = self._selected_display()
        if i is None:
            return
        rec = self.cfg["displays"]["known"].setdefault(str(i), {})
        rec[key] = not rec.get(key, False)
        self.cfg.save_soon()
        self._refresh_display_table()

    def _change_id(self):
        i = self._selected_display()
        if i is None:
            return
        n = simpledialog.askinteger("Change ID", f"New ID for module {i} (1–9):", minvalue=1, maxvalue=9, parent=self)
        if not n or n == i:
            return
        known = self.cfg["displays"]["known"]
        a, b = known.get(str(i)), known.get(str(n))
        known[str(n)] = a or {}
        if b is not None:
            known[str(i)] = b
        else:
            known.pop(str(i), None)
        devs = self.matrices.devices
        da, db = devs.pop(i, None), devs.pop(n, None)
        if da:
            da.id = n; devs[n] = da
        if db:
            db.id = i; devs[i] = db
        self.cfg["arrangement"] = [("M%d" % n if t == "M%d" % i else "M%d" % i if t == "M%d" % n else t)
                                   for t in self.cfg["arrangement"]]
        self.cfg.save_soon()
        self._refresh_display_table()
        self._arr_draw()

    def _reconnect(self):
        self.matrices.reconnect_all()
        self.engine._last_scan = 0.0          # reconnect on the next pass
        self._refresh_display_table()

    def _reset_ids(self):
        if messagebox.askyesno("Reset IDs", "Forget all modules and number the connected ones again (1, 2) "
                                            "by connector? You may need to re-arrange the tiles afterwards."):
            self.matrices.reset_ids()
            self._refresh_display_table()
            self._arr_draw()

    def _forget_display(self):
        i = self._selected_display()
        if i is None:
            return
        if i in self.matrices.devices:
            messagebox.showinfo("Forget", "Only disconnected modules can be forgotten.")
            return
        self.cfg["displays"]["known"].pop(str(i), None)
        self.cfg.save_soon()
        self._refresh_display_table()

    # ================================================================== KEYBOARD TAB
    def _build_keyboard(self, f):
        k = self.cfg["keyboard"]
        ttk.Label(f, text="Keyboard / macropad lighting", style="Head.TLabel").pack(anchor="w", padx=12, pady=(10, 0))
        ttk.Label(f, text="Talks to the keyboard's QMK firmware directly (VIA raw HID). Works offline; "
                          "no browser or VIA website needed.", style="Dim.TLabel").pack(anchor="w", padx=12)
        row = ttk.Frame(f)
        row.pack(fill="x", padx=12, pady=8)
        ttk.Label(row, text="Device").pack(side="left")
        self.kb_dev = tk.StringVar()
        self.kb_combo = ttk.Combobox(row, textvariable=self.kb_dev, state="readonly", width=48)
        self.kb_combo.pack(side="left", padx=6)
        self.kb_combo.bind("<<ComboboxSelected>>", self._kb_select)
        ttk.Button(row, text="Refresh", command=lambda: self.kb.select(k.get("device_path", ""))).pack(side="left")
        self.kb_status = tk.StringVar(value=self.kb.status)
        ttk.Label(f, textvariable=self.kb_status, style="Dim.TLabel").pack(anchor="w", padx=12)

        body = ttk.Frame(f)
        body.pack(fill="x", padx=12, pady=8)
        self.kv_bright = tk.IntVar(value=k["brightness"])
        self.kv_speed = tk.IntVar(value=k["speed"])
        self.kv_hue = tk.IntVar(value=k["hue"])
        self.kv_sat = tk.IntVar(value=k["sat"])
        self.kv_effect = tk.StringVar()

        def slider(r, label, var, key):
            ttk.Label(body, text=label).grid(row=r, column=0, sticky="w", pady=4)
            ttk.Scale(body, from_=0, to=255, variable=var, length=380,
                      command=lambda v, key=key, var=var: self._kb_set(key, int(float(v)))).grid(row=r, column=1, sticky="w")
            lbl = ttk.Label(body, width=5)
            lbl.grid(row=r, column=2, sticky="w", padx=6)
            var.trace_add("write", lambda *a, var=var, lbl=lbl: lbl.config(text=str(int(float(var.get())))))
            lbl.config(text=str(var.get()))

        slider(0, "Brightness", self.kv_bright, "brightness")
        ttk.Label(body, text="Effect").grid(row=1, column=0, sticky="w", pady=4)
        self.kb_effects = [f"{i}: {n}" for i, n in enumerate(EFFECT_NAMES)]
        ec = ttk.Combobox(body, textvariable=self.kv_effect, values=self.kb_effects, width=36)
        ec.grid(row=1, column=1, sticky="w")
        ec.bind("<<ComboboxSelected>>", self._kb_effect)
        ec.bind("<Return>", self._kb_effect)
        ttk.Label(body, text="Effect numbers follow the keyboard's firmware build; type a number if names differ.",
                  style="Dim.TLabel").grid(row=2, column=1, columnspan=2, sticky="w")
        slider(3, "Effect speed", self.kv_speed, "speed")
        ttk.Label(body, text="Color").grid(row=4, column=0, sticky="w", pady=4)
        self.hue_canvas = tk.Canvas(body, width=380, height=14, highlightthickness=0, bg=BG)
        self.hue_canvas.grid(row=4, column=1, sticky="w")
        for i in range(380):
            r, g, b = colorsys.hsv_to_rgb(i / 380, 1, 1)
            self.hue_canvas.create_line(i, 0, i, 14, fill=f"#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}")
        self.swatch = tk.Label(body, width=4, bg="#ff0000", relief="flat")
        self.swatch.grid(row=4, column=2, padx=6, sticky="w")
        slider(5, "Hue", self.kv_hue, "hue")
        slider(6, "Saturation", self.kv_sat, "sat")
        ttk.Button(body, text="Pick color…", command=self._kb_pick).grid(row=7, column=1, sticky="w", pady=4)

        presets = ttk.Frame(body)
        presets.grid(row=8, column=1, sticky="w", pady=4)
        for name, rgb in (("White", (255, 255, 255)), ("Red", (255, 0, 0)), ("Orange", (255, 110, 0)),
                          ("Green", (0, 255, 60)), ("Cyan", (0, 220, 255)), ("Blue", (0, 60, 255)),
                          ("Purple", (170, 0, 255))):
            tk.Button(presets, bg="#%02x%02x%02x" % rgb, width=3, relief="flat", activebackground="#%02x%02x%02x" % rgb,
                      command=lambda rgb=rgb: self._kb_rgb(rgb)).pack(side="left", padx=2)

        acts = ttk.Frame(f)
        acts.pack(fill="x", padx=12, pady=6)
        ttk.Button(acts, text="Turn lights off", command=lambda: (self.kv_bright.set(0), self._kb_set("brightness", 0))).pack(side="left")
        ttk.Button(acts, text="Read from keyboard", command=self.kb.read_back).pack(side="left", padx=6)
        ttk.Button(acts, text="Save to keyboard memory", style="Accent.TButton", command=self.kb.save_to_keyboard).pack(side="left")
        ttk.Label(acts, text="(survives reboots even without this app)", style="Dim.TLabel").pack(side="left", padx=6)

        pf = ttk.LabelFrame(f, text=" Profiles ")
        pf.pack(fill="x", padx=12, pady=6)
        self.kb_prof = tk.StringVar()
        self.prof_combo = ttk.Combobox(pf, textvariable=self.kb_prof, values=sorted(k["profiles"]), width=24)
        self.prof_combo.pack(side="left", padx=6, pady=6)
        ttk.Button(pf, text="Load", command=self._prof_load).pack(side="left")
        ttk.Button(pf, text="Save as", command=self._prof_save).pack(side="left", padx=4)
        ttk.Button(pf, text="Delete", command=self._prof_del).pack(side="left")

        of = ttk.LabelFrame(f, text=" Behaviour ")
        of.pack(fill="x", padx=12, pady=6)
        self.kv_apply = tk.BooleanVar(value=k["apply_on_start"])
        ttk.Checkbutton(of, text="Apply these settings when the app starts / the keyboard reconnects",
                        variable=self.kv_apply, command=lambda: self._kb_set("apply_on_start", self.kv_apply.get(), send=False)).pack(anchor="w", padx=6)
        bl = ttk.Frame(of)
        bl.pack(anchor="w", padx=6, pady=4)
        self.kv_blim = tk.BooleanVar(value=k["battery_limit"])
        ttk.Checkbutton(bl, text="On battery, limit brightness to", variable=self.kv_blim,
                        command=lambda: self._kb_set("battery_limit", self.kv_blim.get())).pack(side="left")
        self.kv_bbright = tk.IntVar(value=k["battery_brightness"])
        ttk.Scale(bl, from_=0, to=255, variable=self.kv_bbright, length=200,
                  command=lambda v: self._kb_set("battery_brightness", int(float(v)))).pack(side="left", padx=6)
        self._kb_load_vars()

    def _kb_load_vars(self):
        k = self.cfg["keyboard"]
        self.kv_bright.set(k["brightness"]); self.kv_speed.set(k["speed"])
        self.kv_hue.set(k["hue"]); self.kv_sat.set(k["sat"])
        e = int(k["effect"])
        self.kv_effect.set(self.kb_effects[e] if e < len(self.kb_effects) else str(e))
        self._kb_swatch()

    def _kb_swatch(self):
        k = self.cfg["keyboard"]
        r, g, b = colorsys.hsv_to_rgb(k["hue"] / 255, k["sat"] / 255, 1)
        self.swatch.config(bg=f"#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}")

    def _kb_set(self, key, value, send=True):
        self.cfg["keyboard"][key] = value
        if key in ("hue", "sat"):
            self._kb_swatch()
        self.cfg.save_soon()
        if send:
            self.kb.apply()

    def _kb_effect(self, _e=None):
        txt = self.kv_effect.get().split(":")[0].strip()
        if txt.isdigit():
            self._kb_set("effect", int(txt))

    def _kb_rgb(self, rgb):
        h, s, _v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
        self.kv_hue.set(int(round(h * 255))); self.kv_sat.set(int(round(s * 255)))
        self.cfg["keyboard"]["hue"] = int(round(h * 255))
        self._kb_set("sat", int(round(s * 255)))

    def _kb_pick(self):
        rgb, _ = colorchooser.askcolor(parent=self, title="Keyboard color")
        if rgb:
            self._kb_rgb(rgb)

    def _kb_refresh_devices(self):
        devs = self.kb.devices
        self.kb_dev_paths = [d["path"] for d in devs]
        self.kb_combo["values"] = [d["name"] for d in devs]
        cur = self.cfg["keyboard"].get("device_path")
        if cur in self.kb_dev_paths:
            self.kb_combo.current(self.kb_dev_paths.index(cur))
        self.kb_status.set(self.kb.status)

    def _kb_select(self, _e=None):
        i = self.kb_combo.current()
        if 0 <= i < len(self.kb_dev_paths):
            self.kb.select(self.kb_dev_paths[i])

    def _prof_save(self):
        name = self.kb_prof.get().strip() or simpledialog.askstring("Profile", "Profile name:", parent=self)
        if not name:
            return
        k = self.cfg["keyboard"]
        k["profiles"][name] = {key: k[key] for key in ("brightness", "effect", "speed", "hue", "sat")}
        self.prof_combo["values"] = sorted(k["profiles"])
        self.kb_prof.set(name)
        self.cfg.save_soon()

    def _prof_load(self):
        k = self.cfg["keyboard"]
        p = k["profiles"].get(self.kb_prof.get())
        if p:
            k.update(p)
            self._kb_load_vars()
            self.kb.apply()
            self.cfg.save_soon()

    def _prof_del(self):
        k = self.cfg["keyboard"]
        if k["profiles"].pop(self.kb_prof.get(), None) is not None:
            self.prof_combo["values"] = sorted(k["profiles"])
            self.kb_prof.set("")
            self.cfg.save_soon()

    # ================================================================== PORTS TAB
    def _build_ports(self, f):
        ttk.Label(f, text="Expansion-card ports", style="Head.TLabel").pack(anchor="w", padx=12, pady=(10, 0))
        ttk.Label(f, text="Windows doesn't say which side a port is on, so teach it once: click Learn, then plug any USB "
                          "device into that port. The plug-in animation then appears at the matching side and height.",
                  style="Dim.TLabel", wraplength=900).pack(anchor="w", padx=12)
        body = ttk.Frame(f)
        body.pack(fill="x", padx=12, pady=8)
        self.pcanvas = tk.Canvas(body, width=330, height=300, bg=BG, highlightthickness=0)
        self.pcanvas.pack(side="left", padx=(0, 16))
        grid = ttk.Frame(body)
        grid.pack(side="left", fill="y")
        self.port_lbls = {}
        for r, (slot, label) in enumerate(PORT_SLOTS):
            ttk.Label(grid, text=label, width=16).grid(row=r, column=0, sticky="w", pady=3)
            lbl = ttk.Label(grid, text="", style="Dim.TLabel", width=18)
            lbl.grid(row=r, column=1, sticky="w")
            self.port_lbls[slot] = lbl
            ttk.Button(grid, text="Learn", command=lambda s=slot: self._learn(s)).grid(row=r, column=2, padx=2)
            ttk.Button(grid, text="Clear", command=lambda s=slot: self._clear_slot(s)).grid(row=r, column=3, padx=2)
            ttk.Button(grid, text="Test", command=lambda s=slot: self.hub.test_usb_slot(s)).grid(row=r, column=4, padx=2)
        self.learn_msg = tk.StringVar(value="")
        ttk.Label(grid, textvariable=self.learn_msg, foreground=ACCENT, wraplength=420).grid(row=7, column=0, columnspan=5, sticky="w", pady=6)

        cf = ttk.LabelFrame(f, text=" Charging animation ")
        cf.pack(fill="x", padx=12, pady=6)
        ttk.Label(cf, text="Power flows in from:").pack(side="left", padx=6, pady=6)
        self.v_charger = tk.StringVar(value=self.cfg["ports"].get("charger_side", "auto"))
        cb = ttk.Combobox(cf, textvariable=self.v_charger, values=["auto", "left", "right", "both"], state="readonly", width=8)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: (self.cfg["ports"].__setitem__("charger_side", self.v_charger.get()),
                                                   self.cfg.save_soon()))
        ttk.Label(cf, text="auto = the learned port that changed just before power arrived, otherwise both sides",
                  style="Dim.TLabel").pack(side="left", padx=8)
        ttk.Button(cf, text="Test charging", command=lambda: self.hub.trigger("charging")).pack(side="right", padx=6)

        ef = ttk.LabelFrame(f, text=" Recent USB arrivals ")
        ef.pack(fill="both", expand=True, padx=12, pady=6)
        self.usb_log = tk.Listbox(ef, height=6, bg="#1d1f24", fg="#cfd2da", borderwidth=0, highlightthickness=0)
        self.usb_log.pack(fill="both", expand=True, padx=4, pady=4)
        self._ports_draw()

    def _ports_draw(self):
        m = self.cfg["ports"]["map"]
        for slot, _ in PORT_SLOTS:
            n = sum(1 for v in m.values() if v == slot)
            self.port_lbls[slot].config(text=f"{n} port path(s) learned" if n else "not learned")
        c = self.pcanvas
        c.delete("all")
        c.create_rectangle(40, 20, 290, 290, fill="#1a1b20", outline="#3a3d45", width=2)
        c.create_rectangle(70, 40, 260, 150, fill="#22242a", outline="#3a3d45")
        c.create_text(165, 95, text="keyboard", fill="#6c707a")
        c.create_rectangle(120, 170, 210, 250, fill="#22242a", outline="#3a3d45")
        c.create_text(165, 210, text="touchpad", fill="#6c707a")
        c.create_text(165, 10, text="▲ hinge / back", fill="#6c707a", font=("Segoe UI", 8))
        ys = {"1": 60, "2": 140, "3": 220}
        for slot, _ in PORT_SLOTS:
            x = 40 if slot[0] == "L" else 290
            y = ys[slot[1]]
            learned = slot in m.values()
            col = ACCENT if self.learning_slot == slot else ("#7bd88f" if learned else "#555963")
            c.create_rectangle(x - 8, y - 18, x + 8, y + 18, fill=col, outline="")
            c.create_text(x + (-22 if slot[0] == "L" else 22), y, text=slot, fill="#9aa0aa", font=("Segoe UI", 8))

    def _learn(self, slot):
        self.learning_slot = slot
        label = dict(PORT_SLOTS)[slot]
        self.learn_msg.set(f"Plug a USB device into the {label} port now…")
        self._ports_draw()

    def _clear_slot(self, slot):
        m = self.cfg["ports"]["map"]
        for k in [k for k, v in m.items() if v == slot]:
            del m[k]
        self.cfg.save_soon()
        self._ports_draw()

    def _usb_event(self, key, name, slot):
        stamp = time.strftime("%H:%M:%S")
        if self.learning_slot:
            self.cfg["ports"]["map"][key] = self.learning_slot
            label = dict(PORT_SLOTS)[self.learning_slot]
            self.learn_msg.set(f"✓ Learned {label} from '{name}'. Tip: repeat with a USB-C and a USB-A device "
                               f"if you use both speeds on that port.")
            self.hub.test_usb_slot(self.learning_slot)
            slot = self.learning_slot
            self.learning_slot = None
            self.cfg.save_soon()
            self._ports_draw()
        where = dict(PORT_SLOTS).get(slot, "unmapped port")
        self.usb_log.insert(0, f"{stamp}   {name or 'USB device'}   →   {where}")
        self.usb_log.delete(30, "end")

    # ================================================================== SETTINGS TAB
    def _build_settings(self, f):
        ttk.Label(f, text="Settings", style="Head.TLabel").pack(anchor="w", padx=12, pady=(10, 6))
        box = ttk.Frame(f)
        box.pack(fill="x", padx=12)
        self.v_auto = tk.BooleanVar(value=autostart.is_enabled())
        ttk.Checkbutton(box, text="Start with Windows", variable=self.v_auto, command=self._auto_changed).grid(row=0, column=0, sticky="w", pady=3)
        self.v_min = tk.BooleanVar(value=self.cfg["start_minimized"])
        ttk.Checkbutton(box, text="Start minimized to the tray", variable=self.v_min,
                        command=lambda: self._set_cfg("start_minimized", self.v_min.get())).grid(row=1, column=0, sticky="w", pady=3)
        self.v_tray = tk.BooleanVar(value=self.cfg["close_to_tray"])
        ttk.Checkbutton(box, text="Closing the window keeps MatrixDeck running in the tray", variable=self.v_tray,
                        command=lambda: self._set_cfg("close_to_tray", self.v_tray.get())).grid(row=2, column=0, sticky="w", pady=3)
        self.v_audio = tk.BooleanVar(value=self.cfg["audio_enabled"])
        ttk.Checkbutton(box, text="Capture system audio for waveform / spectrum widgets", variable=self.v_audio,
                        command=lambda: self._set_cfg("audio_enabled", self.v_audio.get())).grid(row=3, column=0, sticky="w", pady=3)
        self.pause_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(box, text="Pause LED matrices (all off)", variable=self.pause_var,
                        command=lambda: setattr(self.engine, "paused", self.pause_var.get())).grid(row=4, column=0, sticky="w", pady=3)

        nf = ttk.Frame(f)
        nf.pack(fill="x", padx=12, pady=8)
        ttk.Label(nf, text="Frame rate (fps)").grid(row=0, column=0, sticky="w")
        self.v_fps = tk.StringVar(value=str(self.cfg["fps"]))
        ttk.Spinbox(nf, from_=5, to=60, textvariable=self.v_fps, width=6,
                    command=lambda: self._set_cfg("fps", int(self.v_fps.get()))).grid(row=0, column=1, sticky="w", padx=6)
        ttk.Label(nf, text="Matrix update mode").grid(row=2, column=0, sticky="w", pady=4)
        self.v_tmode = tk.StringVar(value=self.cfg.get("transfer_mode", "auto"))
        tm = ttk.Combobox(nf, textvariable=self.v_tmode, values=["auto", "greyscale", "fast"], state="readonly", width=10)
        tm.grid(row=2, column=1, sticky="w", padx=6)
        tm.bind("<<ComboboxSelected>>", lambda e: self._set_cfg("transfer_mode", self.v_tmode.get()))
        ttk.Label(nf, text="auto: smooth 1-bit while a module animates, full greyscale when it settles · "
                           "greyscale: per-widget brightness always, ~5 fps per module (firmware limit) · "
                           "fast: always 1-bit, 60+ fps", style="Dim.TLabel", wraplength=560).grid(
            row=3, column=0, columnspan=2, sticky="w")
        ttk.Label(nf, text="1-bit cut-off (pixels dimmer than this go dark)").grid(row=4, column=0, sticky="w", pady=4)
        self.v_thr = tk.IntVar(value=self.cfg.get("bw_threshold", 24))
        ttk.Scale(nf, from_=1, to=128, variable=self.v_thr, length=200,
                  command=lambda v: self._set_cfg("bw_threshold", int(float(v)))).grid(row=4, column=1, sticky="w", padx=6)
        ttk.Label(nf, text="LED gamma (higher = smoother dimming)").grid(row=1, column=0, sticky="w", pady=4)
        self.v_gamma = tk.DoubleVar(value=self.cfg["gamma"])
        ttk.Scale(nf, from_=1.0, to=3.0, variable=self.v_gamma, length=200,
                  command=lambda v: self._set_cfg("gamma", round(float(v), 2))).grid(row=1, column=1, sticky="w", padx=6)

        ff = ttk.LabelFrame(f, text=" Fans ")
        ff.pack(fill="x", padx=12, pady=(4, 6))
        ttk.Label(ff, text="Fan speed % = current RPM ÷ max RPM. Leave 0 to learn the max from the fastest "
                           "speed seen, or measure it once.", style="Dim.TLabel", wraplength=640).grid(
            row=0, column=0, columnspan=6, sticky="w", padx=6, pady=(2, 4))
        self.v_fanmax = []
        cur = list(self.cfg["fan"].get("max_rpm") or [])
        for i in range(2):
            ttk.Label(ff, text=f"Fan {i + 1} max RPM").grid(row=1, column=i * 2, sticky="w", padx=(6, 4))
            var = tk.StringVar(value=str(cur[i] if i < len(cur) else 0))
            ttk.Spinbox(ff, from_=0, to=12000, increment=100, textvariable=var, width=7).grid(
                row=1, column=i * 2 + 1, sticky="w", padx=(0, 14))
            var.trace_add("write", lambda *a: self._fanmax_changed())
            self.v_fanmax.append(var)
        self.fan_btn = ttk.Button(ff, text="Measure max speed", command=self._measure_fans)
        self.fan_btn.grid(row=1, column=4, padx=6)
        self.fan_msg = tk.StringVar(value="Runs the fans at 100% for about 8 seconds, then returns them to automatic.")
        ttk.Label(ff, textvariable=self.fan_msg, style="Dim.TLabel", wraplength=640).grid(
            row=2, column=0, columnspan=6, sticky="w", padx=6, pady=(4, 4))

        self.diag = tk.StringVar()
        ttk.Label(f, textvariable=self.diag, style="Dim.TLabel", justify="left").pack(anchor="w", padx=12, pady=8)
        bf = ttk.Frame(f)
        bf.pack(anchor="w", padx=12)
        ttk.Button(bf, text="Open config folder", command=self._open_cfg).pack(side="left")
        ttk.Button(bf, text="Reset widget layout to defaults", command=self._reset_layout).pack(side="left", padx=6)
        self.after(1500, self._update_diag)

    def _update_diag(self):
        h = self.hub
        fmt = lambda v, u="%": "n/a" if v is None else f"{v:.0f}{u}"
        lines = [
            f"CPU {fmt(h.cpu_total)} · RAM {fmt(h.mem)} · GPU {fmt(h.gpu)} · Temp {fmt(h.temp, '°C')}"
            f" ({h.temp_source or 'no sensor'}) · Battery {fmt(h.battery)}{' (plugged in)' if h.plugged else ''}",
            f"Volume {fmt(h.volume)}{' muted' if h.muted else ''} · Screen brightness {fmt(h.brightness)} · "
            f"Audio capture: {h.audio.error or ('active' if h.audio.wanted else 'idle')}",
            "Fans: " + (" · ".join(f"Fan {i + 1} {r} RPM ({p:.0f}% of {self.hub.fan_max(i):.0f})"
                                   for i, (r, p) in enumerate(zip(h.fan_rpm, h.fan_pct))) or h.fan_status),
            "GPU engines: " + (" | ".join(
                f"GPU {i}: " + " ".join(f"{g.replace('Video ', '')} {v:.0f}%" for g, v in d.items() if g != "Other")
                for i, d in enumerate(h.gpu_by_index)) or "n/a"),
            "Matrices: " + (" · ".join(
                (f"#{i} {d.mode} {d.fps():.0f} fps" if d and d.state == "ok" else f"#{i} {self.matrices.status_text(i)}")
                for i, d in ((i, self.matrices.devices.get(i)) for i in sorted(
                    set(self.matrices.devices) | {b["id"] for b in self.matrices.backoff.values() if b.get("id")})))
                or "none connected") + f" · Keyboard: {self.kb.status}",
        ]
        stall = self.engine.stalled_for()
        if stall > 10:
            lines.insert(0, f"⚠ The display loop has been stuck for {stall:.0f} s – details are in the log.")
        self.diag.set("\n".join(lines))
        self.after(1000, self._update_diag)

    def _fanmax_changed(self):
        vals = []
        for v in self.v_fanmax:
            try:
                vals.append(max(0, int(float(v.get()))))
            except ValueError:
                vals.append(0)
        self.cfg["fan"]["max_rpm"] = vals if any(vals) else []
        self.cfg.save_soon()

    def _measure_fans(self):
        if self.hub.fan_measuring:
            return
        self.fan_btn.state(["disabled"])
        self.fan_msg.set("Measuring… fans at 100%")
        self.hub.measure_fan_max(lambda res, msg: self.ui_queue.put(("fan_measured", res, msg)))

    def _auto_changed(self):
        try:
            autostart.set_enabled(self.v_auto.get())
            self._set_cfg("start_with_windows", self.v_auto.get())
        except Exception as e:
            messagebox.showerror("Start with Windows", str(e))

    def _open_cfg(self):
        d = config_dir()
        if sys.platform == "win32":
            os.startfile(d)
        else:
            subprocess.Popen(["xdg-open", d])

    def _reset_layout(self):
        if messagebox.askyesno("Reset", "Replace your widget layout with the default one?"):
            import copy
            from config import DEFAULT_WIDGETS
            self.cfg["widgets"] = copy.deepcopy(DEFAULT_WIDGETS)
            self.engine.instances.clear()
            self.sel_uid = None
            self._refresh_list()
            self._rebuild_layout_canvas()
            self._load_props()
            self.cfg.save_soon()
