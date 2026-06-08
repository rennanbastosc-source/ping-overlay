import tkinter as tk
from tkinter import ttk
import os, shutil, threading, ctypes, string, glob, subprocess

try:
    import pystray
    from PIL import Image, ImageDraw
    _TRAY_AVAILABLE = True
except ImportError:
    _TRAY_AVAILABLE = False

# ── Theme ─────────────────────────────────────────────────────────────────────
BG, BAR, ROW   = "#0d0d0d", "#161616", "#111111"
FG, DIM        = "#c8c8c8", "#444444"
GREEN, YELLOW, RED, BLUE = "#00e676", "#ffca28", "#ff5252", "#4fc3f7"

F_UI  = ("Segoe UI", 9)
F_SM  = ("Segoe UI", 8)
F_BO  = ("Segoe UI", 9, "bold")
F_MON = ("Consolas", 10, "bold")
F_HDR = ("Segoe UI", 8)

# ── System helpers ────────────────────────────────────────────────────────────

def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False

def get_drives() -> list[str]:
    drives, mask = [], ctypes.windll.kernel32.GetLogicalDrives()
    for letter in string.ascii_uppercase:
        if mask & 1:
            p = f"{letter}:\\"
            if os.path.exists(p):
                drives.append(p)
        mask >>= 1
    return drives

def fmt(n: int) -> str:
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"

# ── File operations ───────────────────────────────────────────────────────────

def dir_size(path: str) -> int:
    total = 0
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if e.is_file(follow_symlinks=False):
                        total += e.stat().st_size
                    elif e.is_dir(follow_symlinks=False):
                        total += dir_size(e.path)
                except OSError:
                    pass
    except OSError:
        pass
    return total

def glob_size(directory: str, pattern: str) -> int:
    total = 0
    for f in glob.glob(os.path.join(directory, pattern)):
        try:
            total += os.path.getsize(f)
        except OSError:
            pass
    return total

def del_contents(path: str, cb=None) -> tuple[int, int]:
    ok = err = 0
    try:
        for e in os.scandir(path):
            if cb:
                cb(e.name)
            try:
                if e.is_file(follow_symlinks=False) or e.is_symlink():
                    os.unlink(e.path)
                    ok += 1
                elif e.is_dir(follow_symlinks=False):
                    shutil.rmtree(e.path, ignore_errors=False)
                    ok += 1
            except OSError:
                err += 1
    except OSError:
        err += 1
    return ok, err

def del_glob(directory: str, pattern: str, cb=None) -> tuple[int, int]:
    ok = err = 0
    for f in glob.glob(os.path.join(directory, pattern)):
        if cb:
            cb(os.path.basename(f))
        try:
            os.unlink(f)
            ok += 1
        except OSError:
            err += 1
    return ok, err

# ── Tray icon image ───────────────────────────────────────────────────────────

def _make_tray_image(size: int = 64) -> "Image.Image":
    img  = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d    = ImageDraw.Draw(img)
    s    = size
    pad  = 3

    # Outer circle (dark bg + green border)
    d.ellipse([pad, pad, s - pad, s - pad],
              fill="#0d0d0d", outline="#00e676", width=3)

    # Disk platter rings
    mid = s // 2
    for r, col in ((s // 2 - 8, "#1a3a1a"), (s // 2 - 16, "#1e2e1e")):
        d.ellipse([mid - r, mid - r, mid + r, mid + r],
                  fill=None, outline="#00e676", width=1)

    # Center spindle
    sr = 5
    d.ellipse([mid - sr, mid - sr, mid + sr, mid + sr], fill="#00e676")

    # Small read-arm line
    d.line([mid + sr, mid - sr, mid + s // 4, mid - s // 4],
           fill="#00e676", width=2)
    d.ellipse([mid + s // 4 - 3, mid - s // 4 - 3,
               mid + s // 4 + 3, mid - s // 4 + 3],
              fill="#ffca28")

    return img

# ── DNS helpers ───────────────────────────────────────────────────────────────

def _dns_count() -> int:
    try:
        r = subprocess.run(
            ["ipconfig", "/displaydns"],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        # PT-BR: "Nome do Registro", EN: "Record Name"
        return r.stdout.count("Nome do Registro") + r.stdout.count("Record Name")
    except Exception:
        return 0

def _dns_flush(cb) -> tuple[int, int]:
    if cb: cb("Limpando cache DNS...")
    try:
        r = subprocess.run(
            ["ipconfig", "/flushdns"],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return (1, 0) if r.returncode == 0 else (0, 1)
    except Exception:
        return 0, 1

# ── Browser cache discovery ───────────────────────────────────────────────────

def _find_chromium_caches(drives: list[str], vendor: str, browser: str) -> list[str]:
    found = []
    for drive in drives:
        users = os.path.join(drive, "Users")
        if not os.path.isdir(users):
            continue
        try:
            for user in os.scandir(users):
                if not user.is_dir():
                    continue
                for prof in ("Default", "Default Profile"):
                    for sub in ("Cache", "Code Cache", "GPUCache"):
                        p = os.path.join(user.path, "AppData", "Local",
                                         vendor, browser, "User Data", prof, sub)
                        if os.path.isdir(p):
                            found.append(p)
        except OSError:
            pass
    return found

def _find_firefox_caches(drives: list[str]) -> list[str]:
    found = []
    for drive in drives:
        users = os.path.join(drive, "Users")
        if not os.path.isdir(users):
            continue
        try:
            for user in os.scandir(users):
                if not user.is_dir():
                    continue
                ff = os.path.join(user.path, "AppData", "Local",
                                  "Mozilla", "Firefox", "Profiles")
                if not os.path.isdir(ff):
                    continue
                try:
                    for prof in os.scandir(ff):
                        for sub in ("cache2", "thumbnails"):
                            p = os.path.join(prof.path, sub)
                            if os.path.isdir(p):
                                found.append(p)
                except OSError:
                    pass
        except OSError:
            pass
    return found

# ── Category builder ──────────────────────────────────────────────────────────

def build_categories(drives: list[str]) -> list[dict]:
    local  = os.environ.get("LOCALAPPDATA", "")
    windir = os.environ.get("WINDIR", r"C:\Windows")
    temp   = os.environ.get("TEMP", os.path.join(local, "Temp"))
    cats   = []

    def add(key, name, scan_fn, clean_fn, fmt_fn=None):
        cats.append(dict(key=key, name=name, scan=scan_fn, clean=clean_fn, size=0, fmt_fn=fmt_fn))

    wt = os.path.join(windir, "Temp")
    pf = os.path.join(windir, "Prefetch")
    wu = os.path.join(windir, "SoftwareDistribution", "Download")
    td = os.path.join(local, "Microsoft", "Windows", "Explorer") if local else ""

    add("user_temp", "Temp do Usuario",
        lambda: dir_size(temp),
        lambda cb: del_contents(temp, cb))

    add("win_temp", "Temp do Windows",
        lambda: dir_size(wt),
        lambda cb: del_contents(wt, cb))

    add("prefetch", "Prefetch",
        lambda: dir_size(pf),
        lambda cb: del_contents(pf, cb))

    add("wu_cache", "Cache Windows Update",
        lambda: dir_size(wu),
        lambda cb: del_contents(wu, cb))

    def thumb_size(d=td):   return glob_size(d, "thumbcache_*.db") if d else 0
    def thumb_clean(cb, d=td): return del_glob(d, "thumbcache_*.db", cb) if d else (0, 0)
    add("thumbnails", "Cache de Miniaturas", thumb_size, thumb_clean)

    wer_dirs = []
    if local:
        for sub in ("ReportQueue", "ReportArchive"):
            p = os.path.join(local, "Microsoft", "Windows", "WER", sub)
            if os.path.isdir(p): wer_dirs.append(p)
    sys_wer = r"C:\ProgramData\Microsoft\Windows\WER\ReportQueue"
    if os.path.isdir(sys_wer): wer_dirs.append(sys_wer)
    if wer_dirs:
        def wer_size(ps=wer_dirs):   return sum(dir_size(p) for p in ps)
        def wer_clean(cb, ps=wer_dirs):
            ok = err = 0
            for p in ps:
                a, b = del_contents(p, cb); ok += a; err += b
            return ok, err
        add("wer", "Relatorios de Erro (WER)", wer_size, wer_clean)

    md = os.path.join(windir, "Minidump")
    if os.path.isdir(md):
        add("minidump", "Minidumps (BSOD)",
            lambda: dir_size(md),
            lambda cb: del_contents(md, cb))

    ch_paths = _find_chromium_caches(drives, "Google", "Chrome")
    if ch_paths:
        def ch_size(ps=ch_paths): return sum(dir_size(p) for p in ps)
        def ch_clean(cb, ps=ch_paths):
            ok = err = 0
            for p in ps:
                a, b = del_contents(p, cb); ok += a; err += b
            return ok, err
        add("chrome", "Cache Chrome", ch_size, ch_clean)

    ed_paths = _find_chromium_caches(drives, "Microsoft", "Edge")
    if ed_paths:
        def ed_size(ps=ed_paths): return sum(dir_size(p) for p in ps)
        def ed_clean(cb, ps=ed_paths):
            ok = err = 0
            for p in ps:
                a, b = del_contents(p, cb); ok += a; err += b
            return ok, err
        add("edge", "Cache Edge", ed_size, ed_clean)

    ff_paths = _find_firefox_caches(drives)
    if ff_paths:
        def ff_size(ps=ff_paths): return sum(dir_size(p) for p in ps)
        def ff_clean(cb, ps=ff_paths):
            ok = err = 0
            for p in ps:
                a, b = del_contents(p, cb); ok += a; err += b
            return ok, err
        add("firefox", "Cache Firefox", ff_size, ff_clean)

    for drive in drives:
        wo = os.path.join(drive, "Windows.old")
        if os.path.isdir(wo):
            def wo_scan(p=wo):     return dir_size(p)
            def wo_clean(cb, p=wo):
                if cb: cb("Removendo Windows.old...")
                shutil.rmtree(p, ignore_errors=True)
                return 1, 0
            add(f"wold_{drive[0]}", f"Windows.old ({drive[0]}:)", wo_scan, wo_clean)

    def rb_size(dvs=drives):
        total = 0
        for d in dvs:
            p = os.path.join(d, "$Recycle.Bin")
            if os.path.isdir(p): total += dir_size(p)
        return total
    def rb_clean(cb, _dvs=drives):
        if cb: cb("Esvaziando lixeira...")
        try:
            ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 7)
            return 1, 0
        except Exception:
            return 0, 1
    add("recycle", "Lixeira (todos os drives)", rb_size, rb_clean)

    # Cache DNS
    add("dns_cache", "Cache DNS",
        _dns_count,
        _dns_flush,
        fmt_fn=lambda n: f"{n} registros" if n > 0 else "vazio")

    return cats

# ── App ───────────────────────────────────────────────────────────────────────

class CleanupApp:
    def __init__(self):
        self.drives     = get_drives()
        self.categories = build_categories(self.drives)
        self.vars:       dict[str, tk.IntVar] = {}
        self.size_lbs:   dict[str, tk.Label]  = {}
        self.status_lbs: dict[str, tk.Label]  = {}
        self.log_lbs:    dict[str, tk.Label]  = {}
        self.tray: "pystray.Icon | None" = None

        self.root = tk.Tk()
        self.root.title("")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.96)
        self.root.geometry("580x530+180+80")
        self.root.configure(bg=BG)
        self._ox = self._oy = 0
        self._visible = True

        self._build_ui()

        if _TRAY_AVAILABLE:
            self._setup_tray()

    # ── Tray ─────────────────────────────────────────────────────────────────

    def _setup_tray(self):
        img  = _make_tray_image(64)
        menu = pystray.Menu(
            pystray.MenuItem("Abrir / Ocultar", self._tray_toggle, default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sair", self._tray_quit),
        )
        self.tray = pystray.Icon("cleanup_overlay", img, "Limpeza de Disco", menu)
        self.tray.run_detached()

    def _tray_toggle(self, icon=None, item=None):
        if self._visible:
            self.root.after(0, self._hide_window)
        else:
            self.root.after(0, self._show_window)

    def _tray_quit(self, icon=None, item=None):
        self.root.after(0, self._quit)

    def _hide_window(self):
        self._visible = False
        self.root.withdraw()

    def _show_window(self):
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
        self._build_column_headers()
        self._build_list()
        self._build_progressbar()
        self._build_footer()

    def _build_titlebar(self):
        bar = tk.Frame(self.root, bg=BAR, height=24)
        bar.pack(fill=tk.X)
        bar.pack_propagate(False)

        admin_txt = "  ADMIN" if is_admin() else "  AutoClean"
        admin_col = GREEN if is_admin() else YELLOW
        tk.Label(bar, text=admin_txt, fg=admin_col, bg=BAR,
                 font=("Consolas", 8, "bold")).pack(side=tk.LEFT)
        tk.Label(bar, text=" | LIMPEZA DE DISCO", fg=DIM, bg=BAR,
                 font=("Consolas", 8)).pack(side=tk.LEFT)

        btn_min = tk.Label(bar, text="  —  ", fg=YELLOW, bg="#1a1500",
                           font=("Consolas", 12, "bold"), cursor="hand2",
                           padx=4, pady=1, relief="flat")
        btn_min.pack(side=tk.RIGHT, padx=4)
        btn_min.bind("<Enter>",    lambda e: btn_min.config(fg="#ffffff", bg="#2a2200"))
        btn_min.bind("<Leave>",    lambda e: btn_min.config(fg=YELLOW,   bg="#1a1500"))
        btn_min.bind("<Button-1>", lambda e: self._minimize())

        bar.bind("<ButtonPress-1>", self._drag_start)
        bar.bind("<B1-Motion>",     self._drag_move)

    def _build_toolbar(self):
        tb = tk.Frame(self.root, bg=BG, padx=12, pady=8)
        tb.pack(fill=tk.X)

        self.btn_scan = tk.Button(
            tb, text="  Varrer Sistema  ", command=self._start_scan,
            bg="#0a200a", fg=GREEN, font=F_BO, relief="flat",
            activebackground="#122a12", activeforeground=GREEN,
            padx=4, pady=4, cursor="hand2")
        self.btn_scan.pack(side=tk.LEFT)

        self.total_var = tk.StringVar(value="")
        tk.Label(tb, textvariable=self.total_var, fg=YELLOW,
                 bg=BG, font=F_BO).pack(side=tk.RIGHT)

    def _build_column_headers(self):
        hdr = tk.Frame(self.root, bg=BAR, padx=10, pady=4)
        hdr.pack(fill=tk.X)
        tk.Label(hdr, text="Categoria", fg=DIM, bg=BAR,
                 font=F_HDR, width=26, anchor="w").pack(side=tk.LEFT)
        tk.Label(hdr, text="Tamanho", fg=DIM, bg=BAR,
                 font=F_HDR, width=10, anchor="e").pack(side=tk.LEFT)
        tk.Label(hdr, text="Status", fg=DIM, bg=BAR,
                 font=F_HDR, width=11, anchor="w").pack(side=tk.LEFT, padx=(8, 0))
        tk.Label(hdr, text="Log de limpeza", fg=DIM, bg=BAR,
                 font=F_HDR, width=22, anchor="w").pack(side=tk.LEFT, padx=(6, 0))

    def _build_list(self):
        wrapper = tk.Frame(self.root, bg=BG)
        wrapper.pack(fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(wrapper, bg=BG, highlightthickness=0, bd=0)
        sb = tk.Scrollbar(wrapper, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.inner = tk.Frame(self.canvas, bg=BG)
        self._cwin = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.inner.bind("<Configure>",
                        lambda _e: self.canvas.configure(
                            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>",
                         lambda e: self.canvas.itemconfig(self._cwin, width=e.width))
        self.canvas.bind_all("<MouseWheel>",
                             lambda e: self.canvas.yview_scroll(-1 * (e.delta // 120), "units"))

        for i, cat in enumerate(self.categories):
            bg = ROW if i % 2 == 0 else BG
            row = tk.Frame(self.inner, bg=bg, padx=6, pady=5)
            row.pack(fill=tk.X)

            var = tk.IntVar(value=1)
            self.vars[cat["key"]] = var
            tk.Checkbutton(row, variable=var, bg=bg, fg=FG,
                           selectcolor="#1e1e1e", activebackground=bg,
                           relief="flat", bd=0, cursor="hand2").pack(side=tk.LEFT)

            tk.Label(row, text=cat["name"], fg=FG, bg=bg, font=F_UI,
                     width=24, anchor="w").pack(side=tk.LEFT)

            sz = tk.Label(row, text="---", fg=DIM, bg=bg, font=F_MON,
                          width=9, anchor="e")
            sz.pack(side=tk.LEFT)
            self.size_lbs[cat["key"]] = sz

            st = tk.Label(row, text="", fg=DIM, bg=bg, font=F_SM,
                          width=11, anchor="w")
            st.pack(side=tk.LEFT, padx=(8, 0))
            self.status_lbs[cat["key"]] = st

            lg = tk.Label(row, text="", fg=DIM, bg=bg, font=F_SM,
                          width=22, anchor="w")
            lg.pack(side=tk.LEFT, padx=(6, 0))
            self.log_lbs[cat["key"]] = lg

    def _build_progressbar(self):
        pf = tk.Frame(self.root, bg=BAR, padx=12, pady=6)
        pf.pack(fill=tk.X)

        style = ttk.Style()
        style.theme_use("default")
        style.configure("TProgressbar", troughcolor="#1a1a1a",
                        background=BLUE, thickness=4)

        self.progress = ttk.Progressbar(pf, mode="indeterminate")
        self.progress.pack(fill=tk.X, pady=(0, 4))

        self.status_var = tk.StringVar(value="Pronto.")
        tk.Label(pf, textvariable=self.status_var, fg=DIM, bg=BAR,
                 font=F_SM, anchor="w").pack(fill=tk.X)

    def _build_footer(self):
        ft = tk.Frame(self.root, bg=BG, padx=12, pady=8)
        ft.pack(fill=tk.X)

        for txt, cmd in (("Marcar Todos", self._select_all),
                         ("Desmarcar Todos", self._deselect_all)):
            tk.Button(ft, text=txt, command=cmd, bg="#1a1a1a", fg=DIM,
                      font=F_SM, relief="flat", activebackground="#222",
                      activeforeground=FG, padx=8, pady=3,
                      cursor="hand2").pack(side=tk.LEFT, padx=(0, 4))

        self.btn_clean = tk.Button(
            ft, text="  Limpar Selecionados  ", command=self._start_clean,
            bg="#200a0a", fg=RED, font=F_BO, relief="flat",
            activebackground="#2e1010", activeforeground="#ff7777",
            padx=4, pady=4, cursor="hand2", state="disabled")
        self.btn_clean.pack(side=tk.RIGHT)

    # ── Drag ─────────────────────────────────────────────────────────────────

    def _drag_start(self, e):
        self._ox = e.x_root - self.root.winfo_x()
        self._oy = e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        self.root.geometry(f"+{e.x_root - self._ox}+{e.y_root - self._oy}")

    # ── Minimize → bandeja ────────────────────────────────────────────────────

    def _minimize(self):
        if _TRAY_AVAILABLE and self.tray:
            self._hide_window()
        else:
            self.root.overrideredirect(False)
            self.root.iconify()
            self.root.bind("<Map>", self._on_restore)

    def _quit(self):
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def _on_restore(self, _e):
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.unbind("<Map>")

    # ── Selection ─────────────────────────────────────────────────────────────

    def _select_all(self):
        for v in self.vars.values(): v.set(1)

    def _deselect_all(self):
        for v in self.vars.values(): v.set(0)

    # ── UI update helpers ─────────────────────────────────────────────────────

    def _set_size(self, key: str, text: str, color: str):
        self.size_lbs[key].config(text=text, fg=color)

    def _set_row_status(self, key: str, text: str, color: str):
        self.status_lbs[key].config(text=text, fg=color)

    def _set_log(self, key: str, ok: int, err: int):
        if key == "dns_cache":
            if err == 0:
                self.log_lbs[key].config(text="cache limpo", fg=GREEN)
            else:
                self.log_lbs[key].config(text="falha ao limpar", fg=RED)
            return
        if ok == 0 and err == 0:
            self.log_lbs[key].config(text="", fg=DIM)
        elif err == 0:
            self.log_lbs[key].config(text=f"{ok} removidos", fg=GREEN)
        elif ok == 0:
            self.log_lbs[key].config(text=f"{err} bloqueados", fg=RED)
        else:
            self.log_lbs[key].config(text=f"{ok} removidos  /  {err} bloq.", fg=YELLOW)

    def _clear_log(self, key: str):
        self.log_lbs[key].config(text="", fg=DIM)

    def _set_status(self, text: str):
        self.status_var.set(text)

    def _set_total(self, text: str):
        self.total_var.set(text)

    def _set_buttons(self, scan_state: str, clean_state: str):
        self.btn_scan.config(state=scan_state)
        self.btn_clean.config(state=clean_state)

    # ── Scan ─────────────────────────────────────────────────────────────────

    def _start_scan(self):
        self._set_buttons("disabled", "disabled")
        self._set_total("")
        for cat in self.categories:
            self._set_size(cat["key"], "...", DIM)
            self._set_row_status(cat["key"], "", DIM)
            self._clear_log(cat["key"])
        self.progress.start(12)
        threading.Thread(target=self._scan, daemon=True).start()

    def _scan(self):
        total = 0
        for cat in self.categories:
            self.root.after(0, self._set_status, f"Varrendo: {cat['name']}...")
            size = cat["scan"]()
            cat["size"] = size
            display_fn = cat.get("fmt_fn") or fmt
            if not cat.get("fmt_fn"):
                total += size
            color = GREEN if size > 0 else DIM
            self.root.after(0, self._set_size, cat["key"], display_fn(size), color)
            self.root.after(0, self.vars[cat["key"]].set, 1 if size > 0 else 0)

        def _done():
            self.progress.stop()
            self._set_total(f"Total: {fmt(total)}")
            self._set_status(f"Varredura concluida. {fmt(total)} encontrados.")
            self._set_buttons("normal", "normal")
            if self.tray:
                self.tray.title = f"Limpeza de Disco — {fmt(total)} encontrados"

        self.root.after(0, _done)

    # ── Clean ─────────────────────────────────────────────────────────────────

    def _start_clean(self):
        selected = [c for c in self.categories if self.vars[c["key"]].get()]
        if not selected:
            return
        self._set_buttons("disabled", "disabled")
        for cat in selected:
            self._set_row_status(cat["key"], "aguardando...", DIM)
        self.progress.start(12)
        threading.Thread(target=self._clean, args=(selected,), daemon=True).start()

    def _clean(self, selected: list[dict]):
        grand_ok = grand_err = 0

        for cat in selected:
            key = cat["key"]

            def _progress(name, k=key, n=cat["name"]):
                self.root.after(0, self._set_row_status, k, "limpando...", YELLOW)
                self.root.after(0, self._set_status,
                                f"Limpando {n}: {name[:38]}")

            ok, err = cat["clean"](_progress)
            grand_ok += ok
            grand_err += err

            self.root.after(0, self._set_row_status, key, "concluido", GREEN if err == 0 else YELLOW)
            self.root.after(0, self._set_size, key, "0 B", DIM)
            self.root.after(0, self._set_log, key, ok, err)

        def _done():
            self.progress.stop()
            suffix = f", {grand_err} erros." if grand_err else "."
            msg = f"Limpeza concluida: {grand_ok} itens removidos{suffix}"
            self._set_status(msg)
            self._set_total("")
            self._set_buttons("normal", "normal")
            if self.tray:
                self.tray.title = f"Limpeza de Disco — {grand_ok} itens removidos"

        self.root.after(0, _done)

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    CleanupApp().run()
