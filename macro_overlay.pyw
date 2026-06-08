import tkinter as tk
from tkinter import ttk
import json, os, threading, time

try:
    import keyboard
    _KB_OK = True
except ImportError:
    _KB_OK = False

try:
    import pystray
    from PIL import Image, ImageDraw
    _TRAY_OK = True
except ImportError:
    _TRAY_OK = False

# ── Theme ─────────────────────────────────────────────────────────────────────
BG, BAR, ROW = "#0d0d0d", "#161616", "#111111"
FG, DIM      = "#c8c8c8", "#444444"
GREEN, YELLOW, RED, BLUE = "#00e676", "#ffca28", "#ff5252", "#4fc3f7"

F_UI  = ("Segoe UI", 9)
F_SM  = ("Segoe UI", 8)
F_BO  = ("Segoe UI", 9, "bold")
F_MON = ("Consolas", 9)

import sys
_BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) \
        else os.path.dirname(os.path.abspath(__file__))
SAVE_FILE = os.path.join(_BASE, "macros.json")
MAX_KEYS  = 3

# ── Macro data ────────────────────────────────────────────────────────────────

class Macro:
    def __init__(self, trigger="", keys=None, interval_ms=5, enabled=True):
        self.trigger     = trigger
        self.keys        = (list(keys) + ["", "", ""])[:MAX_KEYS] if keys else ["", "", ""]
        self.interval_ms = interval_ms
        self.enabled     = enabled

    def to_dict(self):
        return dict(trigger=self.trigger, keys=self.keys,
                    interval_ms=self.interval_ms, enabled=self.enabled)

    @classmethod
    def from_dict(cls, d):
        return cls(d.get("trigger", ""), d.get("keys", []),
                   d.get("interval_ms", 5), d.get("enabled", True))

# ── Tray icon image ───────────────────────────────────────────────────────────

def _tray_image(size=64):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d   = ImageDraw.Draw(img)
    d.ellipse([3, 3, size - 3, size - 3], fill="#0d0d0d", outline="#4fc3f7", width=3)
    # keyboard silhouette
    m = size // 2
    kw, kh = size // 2, size // 5
    kx, ky = m - kw // 2, m - kh // 2
    d.rectangle([kx, ky, kx + kw, ky + kh], outline="#4fc3f7", width=2)
    for i in range(1, 5):
        x = kx + i * kw // 5
        d.line([x, ky + 4, x, ky + kh - 4], fill="#4fc3f7", width=1)
    # spacebar
    sb_y = ky + kh + 4
    d.rectangle([kx + 6, sb_y, kx + kw - 6, sb_y + 4], outline="#4fc3f7", width=1)
    return img

# ── App ───────────────────────────────────────────────────────────────────────

class MacroApp:
    def __init__(self):
        self.macros:   list[Macro] = []
        self.active    = True
        self._hooks    = {}      # trigger -> hotkey handle
        self._visible  = True
        self.tray      = None
        self._rows     = []      # list of row dicts
        self._deb_id   = None    # debounce timer id
        self._cap_var: tk.StringVar | None = None   # var being captured

        self._load()

        self.root = tk.Tk()
        self.root.title("")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.96)
        self.root.geometry("640x480+200+100")
        self.root.configure(bg=BG)
        self._ox = self._oy = 0

        self._build_ui()
        self._register_all()

        if _TRAY_OK:
            self._setup_tray()

    # ── Persistence ───────────────────────────────────────────────────────────

    def _load(self):
        try:
            with open(SAVE_FILE) as f:
                self.macros = [Macro.from_dict(d) for d in json.load(f)]
        except Exception:
            self.macros = []

    def _save(self):
        try:
            with open(SAVE_FILE, "w") as f:
                json.dump([m.to_dict() for m in self.macros], f, indent=2)
        except Exception:
            pass

    # ── Hotkey registration ───────────────────────────────────────────────────

    def _register_all(self):
        if not _KB_OK:
            return
        # remover pelos triggers (string) é mais confiável que pelo handle
        for trigger in list(self._hooks):
            try: keyboard.remove_hotkey(trigger)
            except Exception: pass
        self._hooks.clear()

        if not self.active:
            return

        for macro in self.macros:
            if macro.enabled and macro.trigger:
                self._register_one(macro)

    def _register_one(self, macro: Macro):
        keys     = [k.strip() for k in macro.keys if k.strip()]
        interval = macro.interval_ms / 1000.0
        if not keys:
            return

        # remover eventual registro anterior do mesmo trigger antes de re-adicionar
        if macro.trigger in self._hooks:
            try: keyboard.remove_hotkey(macro.trigger)
            except Exception: pass

        def _fire(ks=keys, iv=interval):
            def _send():
                for k in ks:
                    try: keyboard.send(k)
                    except Exception: pass
                    time.sleep(iv)
            threading.Thread(target=_send, daemon=True).start()

        try:
            keyboard.add_hotkey(macro.trigger, _fire, suppress=True)
            self._hooks[macro.trigger] = True   # marca como registrado
        except Exception:
            pass

    def _unregister_all(self):
        if not _KB_OK:
            return
        for trigger in list(self._hooks):
            try: keyboard.remove_hotkey(trigger)
            except Exception: pass
        self._hooks.clear()

    def _debounce_register(self):
        if self._deb_id:
            self.root.after_cancel(self._deb_id)
        self._deb_id = self.root.after(500, self._register_all)

    # ── Tray ─────────────────────────────────────────────────────────────────

    def _setup_tray(self):
        menu = pystray.Menu(
            pystray.MenuItem("Abrir / Ocultar", self._tray_toggle, default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sair", self._tray_quit),
        )
        self.tray = pystray.Icon("macro_overlay", _tray_image(64),
                                 "Macro de Teclado", menu)
        self.tray.run_detached()

    def _tray_toggle(self, *_):
        if self._visible: self.root.after(0, self._hide)
        else:             self.root.after(0, self._show)

    def _tray_quit(self, *_):
        self.root.after(0, self._quit)

    def _hide(self):
        self._visible = False
        self.root.withdraw()

    def _show(self):
        self._visible = True
        self.root.overrideredirect(False)
        self.root.deiconify()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.lift()

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self):
        self._build_titlebar()
        self._build_toolbar()
        self._build_headers()
        self._build_list()
        self._build_statusbar()

    def _build_titlebar(self):
        bar = tk.Frame(self.root, bg=BAR, height=24)
        bar.pack(fill=tk.X)
        bar.pack_propagate(False)

        tk.Label(bar, text="  MACRO DE TECLADO", fg=BLUE, bg=BAR,
                 font=("Consolas", 8, "bold")).pack(side=tk.LEFT)

        if not _KB_OK:
            tk.Label(bar, text="   ⚠ pip install keyboard", fg=RED, bg=BAR,
                     font=("Consolas", 8)).pack(side=tk.LEFT)

        btn_min = tk.Label(bar, text="  —  ", fg=YELLOW, bg="#1a1500",
                           font=("Consolas", 12, "bold"), cursor="hand2",
                           padx=4, pady=1)
        btn_min.pack(side=tk.RIGHT, padx=4)
        btn_min.bind("<Enter>",    lambda e: btn_min.config(fg="#ffffff", bg="#2a2200"))
        btn_min.bind("<Leave>",    lambda e: btn_min.config(fg=YELLOW,   bg="#1a1500"))
        btn_min.bind("<Button-1>", lambda e: self._minimize())

        bar.bind("<ButtonPress-1>", self._drag_start)
        bar.bind("<B1-Motion>",     self._drag_move)

    def _build_toolbar(self):
        tb = tk.Frame(self.root, bg=BG, padx=12, pady=8)
        tb.pack(fill=tk.X)

        tk.Button(tb, text="  + Novo Macro  ", command=self._add_macro,
                  bg="#080820", fg=BLUE, font=F_BO, relief="flat",
                  activebackground="#10103a", activeforeground=BLUE,
                  padx=4, pady=4, cursor="hand2").pack(side=tk.LEFT)

        # separator
        tk.Frame(tb, bg="#2a2a2a", width=1).pack(side=tk.LEFT,
                                                  fill=tk.Y, padx=10, pady=2)

        # global toggle — destacado
        self._toggle_btn = tk.Button(tb, text="",
                                     command=self._toggle_active,
                                     font=("Consolas", 10, "bold"), relief="flat",
                                     padx=10, pady=5, cursor="hand2",
                                     borderwidth=0)
        self._toggle_btn.pack(side=tk.LEFT)
        self._refresh_toggle()

        tk.Label(tb, text="⏺ clique e pressione a tecla",
                 fg=DIM, bg=BG, font=F_SM).pack(side=tk.RIGHT)

    def _refresh_toggle(self):
        if self.active:
            self._toggle_btn.config(
                text="  ██ MACROS  ON  ",
                fg="#0d0d0d", bg=GREEN,
                activebackground="#00c060", activeforeground="#0d0d0d")
        else:
            self._toggle_btn.config(
                text="  ░░ MACROS  OFF  ",
                fg=DIM, bg="#1a1a1a",
                activebackground="#222222", activeforeground=FG)

    def _build_headers(self):
        hdr = tk.Frame(self.root, bg=BAR, padx=10, pady=3)
        hdr.pack(fill=tk.X)
        cols = [
            ("Trigger",  9),
            ("",         3),   # capture btn
            ("Tecla 1", 10),
            ("",         3),
            ("Tecla 2", 10),
            ("",         3),
            ("Tecla 3", 10),
            ("",         3),
            ("Interv.", 6),
            ("Chave",   7),
            ("",         4),   # delete
        ]
        for text, w in cols:
            tk.Label(hdr, text=text, fg=DIM, bg=BAR,
                     font=("Segoe UI", 8), width=w,
                     anchor="w").pack(side=tk.LEFT, padx=1)

    def _build_list(self):
        wrapper = tk.Frame(self.root, bg=BG)
        wrapper.pack(fill=tk.BOTH, expand=True)

        self._canvas = tk.Canvas(wrapper, bg=BG, highlightthickness=0, bd=0)
        sb = tk.Scrollbar(wrapper, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self._inner = tk.Frame(self._canvas, bg=BG)
        self._cwin  = self._canvas.create_window((0, 0), window=self._inner, anchor="nw")

        self._inner.bind("<Configure>",
                         lambda _e: self._canvas.configure(
                             scrollregion=self._canvas.bbox("all")))
        self._canvas.bind("<Configure>",
                          lambda e: self._canvas.itemconfig(self._cwin, width=e.width))
        self._canvas.bind_all("<MouseWheel>",
                              lambda e: self._canvas.yview_scroll(
                                  -1 * (e.delta // 120), "units"))

        for macro in self.macros:
            self._add_row(macro)

    def _build_statusbar(self):
        sb = tk.Frame(self.root, bg=BAR, padx=12, pady=4)
        sb.pack(fill=tk.X, side=tk.BOTTOM)
        self._status_var = tk.StringVar(value=self._status_text())
        tk.Label(sb, textvariable=self._status_var, fg=DIM, bg=BAR,
                 font=F_SM, anchor="w").pack(fill=tk.X)

    def _status_text(self) -> str:
        n   = sum(1 for m in self.macros if m.enabled and m.trigger)
        lib = "OK" if _KB_OK else "NAO INSTALADA — pip install keyboard"
        return f"{n} macro(s) ativo(s)  |  keyboard: {lib}"

    def _refresh_status(self):
        self._status_var.set(self._status_text())

    # ── Macro rows ────────────────────────────────────────────────────────────

    def _add_row(self, macro: Macro):
        idx = len(self._rows)
        bg  = ROW if idx % 2 == 0 else BG
        row = tk.Frame(self._inner, bg=bg, padx=6, pady=5)
        row.pack(fill=tk.X)

        def _entry(parent, var, width, fg_col):
            e = tk.Entry(parent, textvariable=var, width=width,
                         bg="#1a1a1a", fg=fg_col, font=F_MON,
                         insertbackground=fg_col, relief="flat",
                         highlightthickness=1, highlightbackground="#2a2a2a",
                         highlightcolor=fg_col)
            return e

        def _cap_btn(parent, var):
            b = tk.Button(parent, text="⏺", width=2,
                          command=lambda v=var: self._start_capture(v),
                          bg="#1a1a1a", fg=DIM, font=("Segoe UI", 8),
                          relief="flat", padx=1, pady=0, cursor="hand2",
                          activebackground="#222", activeforeground=BLUE)
            return b

        # Trigger
        trig_var = tk.StringVar(value=macro.trigger)
        trig_var.trace_add("write", lambda *_,
                           m=macro, v=trig_var: self._ch_trigger(m, v))
        _entry(row, trig_var, 9, BLUE).pack(side=tk.LEFT, padx=(0, 1))
        _cap_btn(row, trig_var).pack(side=tk.LEFT, padx=(0, 8))

        # Keys 1–3
        key_vars = []
        for j in range(MAX_KEYS):
            kv = tk.StringVar(value=macro.keys[j])
            kv.trace_add("write", lambda *_, m=macro, ki=j, v=kv:
                         self._ch_key(m, ki, v))
            _entry(row, kv, 9, YELLOW).pack(side=tk.LEFT, padx=(0, 1))
            _cap_btn(row, kv).pack(side=tk.LEFT, padx=(0, 6))
            key_vars.append(kv)

        # Interval
        iv = tk.StringVar(value=str(macro.interval_ms))
        iv.trace_add("write", lambda *_, m=macro, v=iv: self._ch_interval(m, v))
        tk.Spinbox(row, from_=1, to=999, textvariable=iv, width=4,
                   bg="#1a1a1a", fg=FG, font=F_MON,
                   buttonbackground="#222", relief="flat",
                   highlightthickness=1, highlightbackground="#2a2a2a"
                   ).pack(side=tk.LEFT, padx=(0, 2))
        tk.Label(row, text="ms", fg=DIM, bg=bg, font=F_SM
                 ).pack(side=tk.LEFT, padx=(0, 8))

        # Per-row ON/OFF toggle button
        row_tog = tk.Button(row, text="",
                            font=("Consolas", 8, "bold"), relief="flat",
                            padx=5, pady=2, cursor="hand2", borderwidth=0)
        row_tog.pack(side=tk.LEFT, padx=(0, 6))

        def _apply_row_toggle(btn=row_tog, m=macro):
            if m.enabled:
                btn.config(text=" ON ", fg="#0d0d0d", bg=GREEN,
                           activebackground="#00c060", activeforeground="#0d0d0d")
            else:
                btn.config(text=" OFF", fg=DIM, bg="#1a1a1a",
                           activebackground="#222", activeforeground=FG)

        def _click_row_toggle(m=macro, apply=_apply_row_toggle):
            m.enabled = not m.enabled
            apply()
            self._register_all()   # imediato — sem debounce
            self._save()
            self._refresh_status()

        row_tog.config(command=_click_row_toggle)
        _apply_row_toggle()

        # Delete
        tk.Button(row, text="✕",
                  command=lambda m=macro, r=row: self._remove_macro(m, r),
                  bg="#200a0a", fg=RED, font=("Consolas", 9, "bold"),
                  relief="flat", padx=4, pady=1, cursor="hand2",
                  activebackground="#2e1010", activeforeground="#ff7777"
                  ).pack(side=tk.LEFT)

        self._rows.append({"frame": row, "macro": macro,
                           "trig_var": trig_var, "key_vars": key_vars,
                           "iv": iv, "row_tog": row_tog})

    # ── Field change handlers ─────────────────────────────────────────────────

    def _ch_trigger(self, macro: Macro, var: tk.StringVar):
        macro.trigger = var.get()
        self._debounce_register()
        self._save()
        self._refresh_status()

    def _ch_key(self, macro: Macro, idx: int, var: tk.StringVar):
        macro.keys[idx] = var.get()
        self._debounce_register()
        self._save()

    def _ch_interval(self, macro: Macro, var: tk.StringVar):
        try:
            v = int(var.get())
            if 1 <= v <= 999:
                macro.interval_ms = v
        except (ValueError, tk.TclError):
            pass
        self._debounce_register()
        self._save()

    # ── Add / Remove ──────────────────────────────────────────────────────────

    def _add_macro(self):
        m = Macro()
        self.macros.append(m)
        self._add_row(m)
        self._save()
        self._refresh_status()
        self.root.after(60, lambda: self._canvas.yview_moveto(1.0))

    def _remove_macro(self, macro: Macro, row_frame: tk.Frame):
        if _KB_OK and macro.trigger in self._hooks:
            try: keyboard.remove_hotkey(macro.trigger)
            except Exception: pass
            del self._hooks[macro.trigger]
        self.macros.remove(macro)
        self._rows = [r for r in self._rows if r["macro"] is not macro]
        row_frame.destroy()
        self._save()
        self._refresh_status()

    # ── Key capture ───────────────────────────────────────────────────────────

    def _start_capture(self, target: tk.StringVar):
        if not _KB_OK:
            target.set("sem keyboard")
            return
        if self._cap_var is not None:
            return  # já capturando

        self._cap_var = target
        prev = target.get()
        target.set("▶ pressione...")

        def _listen():
            try:
                ev = keyboard.read_event(suppress=True)
                while ev.event_type != keyboard.KEY_DOWN:
                    ev = keyboard.read_event(suppress=True)
                captured = ev.name
            except Exception:
                captured = prev
            finally:
                self._cap_var = None
            self.root.after(0, target.set, captured)

        threading.Thread(target=_listen, daemon=True).start()

    # ── Global toggle ─────────────────────────────────────────────────────────

    def _toggle_active(self):
        self.active = not self.active
        if self.active: self._register_all()
        else:           self._unregister_all()
        self._refresh_toggle()
        self._refresh_status()

    # ── Drag ─────────────────────────────────────────────────────────────────

    def _drag_start(self, e):
        self._ox = e.x
        self._oy = e.y

    def _drag_move(self, e):
        self.root.geometry(
            f"+{self.root.winfo_x() + e.x - self._ox}"
            f"+{self.root.winfo_y() + e.y - self._oy}"
        )

    # ── Minimize ─────────────────────────────────────────────────────────────

    def _minimize(self):
        if _TRAY_OK and self.tray:
            self._hide()
        else:
            self.root.overrideredirect(False)
            self.root.iconify()
            self.root.bind("<Map>", self._on_restore)

    def _on_restore(self, _e):
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.unbind("<Map>")

    # ── Quit ─────────────────────────────────────────────────────────────────

    def _quit(self):
        self._unregister_all()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    MacroApp().run()
