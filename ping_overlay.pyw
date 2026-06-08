import ctypes
import os
import subprocess
import sys
import threading
import re
import time
import tkinter as tk
from collections import deque

try:
    import pystray
    from PIL import Image, ImageDraw
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False

try:
    import wmi as _wmi_mod
    HAS_WMI = True
except ImportError:
    HAS_WMI = False

LHM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "LibreHardwareMonitor")

HOST          = "8.8.8.8"
INTERVAL      = 0.5
TEMP_INTERVAL = 0.5
HISTORY_SIZE  = 20
PING_DISPLAY  = 3

BG     = "#ffffff"
BAR_BG = "#eeeeee"

# Common full paths for nvidia-smi when not on PATH
_NVSMI_PATHS = [
    r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
    r"C:\Windows\System32\nvidia-smi.exe",
]


def _find_nvsmi() -> str | None:
    import shutil
    found = shutil.which("nvidia-smi")
    if found:
        return found
    for p in _NVSMI_PATHS:
        if os.path.exists(p):
            return p
    return None


def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _relaunch_as_admin() -> None:
    script = os.path.abspath(sys.argv[0])
    ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, f'"{script}"', None, 1
    )
    sys.exit(0)


NVSMI     = _find_nvsmi()
IS_ADMIN  = _is_admin()


class PingOverlay:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.90)
        self.root.geometry("185x182+100+100")
        self.root.configure(bg=BG)

        self._build_ui()

        self.history: deque[bool] = deque(maxlen=HISTORY_SIZE)
        self.ping_history: deque  = deque(maxlen=PING_DISPLAY)
        self._tray_icon  = None
        self._cpu_temp: int | None = None
        self._gpu_temp: int | None = None
        self.running = True

        self._lhm_computer  = None   # set up inside _temp_loop thread
        self._lhm_SensorType = None

        threading.Thread(target=self._ping_loop, daemon=True).start()
        threading.Thread(target=self._temp_loop, daemon=True).start()

    # ── UI ───────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        bar = tk.Frame(self.root, bg=BAR_BG, height=22)
        bar.pack(fill=tk.X)
        bar.pack_propagate(False)

        title = tk.Label(bar, text="  PING", fg="#999999", bg=BAR_BG,
                         font=("Consolas", 8, "bold"))
        title.pack(side=tk.LEFT, padx=(4, 0))

        btn_close = tk.Label(bar, text=" × ", fg="#aaaaaa", bg=BAR_BG,
                             font=("Consolas", 11, "bold"), cursor="hand2")
        btn_close.pack(side=tk.RIGHT, padx=(0, 2))
        btn_close.bind("<Enter>",    lambda _e: btn_close.config(fg="#cc0000", bg="#ffe0e0"))
        btn_close.bind("<Leave>",    lambda _e: btn_close.config(fg="#aaaaaa", bg=BAR_BG))
        btn_close.bind("<Button-1>", lambda _e: self._quit())

        btn_min = tk.Label(bar, text=" – ", fg="#aaaaaa", bg=BAR_BG,
                           font=("Consolas", 11, "bold"), cursor="hand2")
        btn_min.pack(side=tk.RIGHT, padx=(0, 1))
        btn_min.bind("<Enter>",    lambda _e: btn_min.config(fg="#997700", bg="#fff8cc"))
        btn_min.bind("<Leave>",    lambda _e: btn_min.config(fg="#aaaaaa", bg=BAR_BG))
        btn_min.bind("<Button-1>", lambda _e: self._minimize())

        self._ox = self._oy = 0
        for w in (bar, title):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>",     self._drag_move)

        body = tk.Frame(self.root, bg=BG, padx=12, pady=6)
        body.pack(fill=tk.BOTH, expand=True)

        # ── ping rows ────────────────────────────────────────────────────────
        self.ping_labels: list[tk.Label] = []
        for font_spec in [("Consolas", 15, "bold"),
                          ("Consolas", 10, "normal"),
                          ("Consolas", 10, "normal")]:
            lbl = tk.Label(body, text="---", fg="#cccccc", bg=BG,
                           font=font_spec, anchor="w")
            lbl.pack(fill=tk.X)
            self.ping_labels.append(lbl)

        sep1 = tk.Frame(body, bg="#cccccc", height=1)
        sep1.pack(fill=tk.X, pady=(4, 3))

        self.loss_label = tk.Label(body, text="Loss:  ---", fg="#999999", bg=BG,
                                   font=("Consolas", 11), anchor="w")
        self.loss_label.pack(fill=tk.X)

        # ── temperature rows ─────────────────────────────────────────────────
        sep2 = tk.Frame(body, bg="#cccccc", height=1)
        sep2.pack(fill=tk.X, pady=(5, 4))

        self.cpu_label = tk.Label(body, text="CPU:   ---", fg="#999999", bg=BG,
                                  font=("Consolas", 11), anchor="w")
        self.cpu_label.pack(fill=tk.X)

        self.gpu_label = tk.Label(body, text="GPU:   ---", fg="#999999", bg=BG,
                                  font=("Consolas", 11), anchor="w")
        self.gpu_label.pack(fill=tk.X)

        # If not admin, show elevation hint on CPU label click
        if not IS_ADMIN:
            self.cpu_label.config(cursor="hand2")
            self.cpu_label.bind("<Button-1>", lambda _e: self._ask_elevate())

        draggable = ([body, self.loss_label, self.gpu_label, sep1, sep2]
                     + self.ping_labels)
        # cpu_label draggable only when admin (otherwise click = elevate)
        if IS_ADMIN:
            draggable.append(self.cpu_label)
        for w in draggable:
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>",     self._drag_move)

    # ── drag ─────────────────────────────────────────────────────────────────

    def _drag_start(self, e: tk.Event) -> None:
        self._ox = e.x_root - self.root.winfo_x()
        self._oy = e.y_root - self.root.winfo_y()

    def _drag_move(self, e: tk.Event) -> None:
        self.root.geometry(f"+{e.x_root - self._ox}+{e.y_root - self._oy}")

    # ── elevation ────────────────────────────────────────────────────────────

    def _ask_elevate(self) -> None:
        win = tk.Toplevel(self.root)
        win.title("Admin necessário")
        win.resizable(False, False)
        win.attributes("-topmost", True)
        win.configure(bg=BG)

        tk.Label(win, text="CPU temp precisa de\npermissão de administrador.",
                 bg=BG, fg="#333333", font=("Consolas", 9), pady=10, padx=14).pack()

        btn_frame = tk.Frame(win, bg=BG)
        btn_frame.pack(pady=(0, 10))

        def do_elevate():
            win.destroy()
            self._quit()
            _relaunch_as_admin()

        tk.Button(btn_frame, text="Reiniciar como Admin", command=do_elevate,
                  bg="#007a1e", fg="white", font=("Consolas", 9, "bold"),
                  relief="flat", padx=8, pady=4, cursor="hand2").pack(side=tk.LEFT, padx=4)
        tk.Button(btn_frame, text="Cancelar", command=win.destroy,
                  bg=BAR_BG, fg="#555555", font=("Consolas", 9),
                  relief="flat", padx=8, pady=4, cursor="hand2").pack(side=tk.LEFT, padx=4)

    # ── tray / minimize ──────────────────────────────────────────────────────

    def _minimize(self) -> None:
        if HAS_TRAY:
            self._show_tray()
        else:
            self.root.overrideredirect(False)
            self.root.iconify()
            self.root.bind("<Map>", self._on_restore)

    def _make_tray_image(self, ms: int | None = None, ok: bool = False) -> "Image.Image":
        SIZE = 64
        img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
        d   = ImageDraw.Draw(img)

        if ok and ms is not None:
            bg   = "#007a1e" if ms < 70 else "#b38600" if ms < 120 else "#cc1a1a"
            text = str(min(ms, 999))
        else:
            bg   = "#888888"
            text = "---"

        d.ellipse([1, 1, SIZE - 1, SIZE - 1], fill=bg)

        try:
            from PIL import ImageFont
            font_size = 26 if len(text) <= 2 else 20 if len(text) == 3 else 16
            font = ImageFont.truetype("C:\\Windows\\Fonts\\arialbd.ttf", font_size)
        except Exception:
            from PIL import ImageFont
            font = ImageFont.load_default()

        bbox = d.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        d.text(((SIZE - tw) / 2 - bbox[0], (SIZE - th) / 2 - bbox[1]),
               text, fill="#ffffff", font=font)
        return img

    def _update_tray_icon(self, ms: int | None, ok: bool) -> None:
        if self._tray_icon is not None:
            self._tray_icon.icon = self._make_tray_image(ms, ok)

    def _show_tray(self) -> None:
        self.root.withdraw()
        ms, ok = self.ping_history[-1] if self.ping_history else (None, False)
        img  = self._make_tray_image(ms, ok)
        menu = pystray.Menu(
            pystray.MenuItem("Mostrar", self._restore_from_tray, default=True),
            pystray.MenuItem("Fechar",  lambda icon, _item: self.root.after(0, self._quit)),
        )
        icon = pystray.Icon("ping_overlay", img, "Ping Overlay", menu)
        self._tray_icon = icon
        threading.Thread(target=icon.run, daemon=True).start()

    def _restore_from_tray(self, icon: "pystray.Icon", _item) -> None:
        icon.stop()
        self._tray_icon = None
        self.root.after(0, self._do_restore)

    def _do_restore(self) -> None:
        self.root.deiconify()
        self.root.attributes("-topmost", True)

    def _on_restore(self, _e: tk.Event) -> None:
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.unbind("<Map>")

    # ── ping ─────────────────────────────────────────────────────────────────

    def _ping_once(self) -> tuple[int | None, bool]:
        try:
            result = subprocess.run(
                ["ping", "-n", "1", "-w", "1500", HOST],
                capture_output=True, text=True, timeout=4,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            m = re.search(r"[Tt]empo[=<](\d+)\s*ms|[Tt]ime[=<](\d+)\s*ms", result.stdout)
            if m:
                return int(m.group(1) or m.group(2)), True
        except Exception:
            pass
        return None, False

    def _ping_loop(self) -> None:
        while self.running:
            ms, ok = self._ping_once()
            self.history.append(ok)
            self.ping_history.append((ms, ok))
            loss = self.history.count(False) / len(self.history) * 100
            self.root.after(0, self._update_ping_ui, loss)
            self._update_tray_icon(ms, ok)
            time.sleep(INTERVAL)

    # ── temperature ───────────────────────────────────────────────────────────

    def _read_lhm_temps(self) -> tuple[int | None, int | None]:
        """Primary source: LibreHardwareMonitorLib.dll (direct, no extra process)."""
        c  = self._lhm_computer
        ST = self._lhm_SensorType
        if c is None or ST is None:
            return None, None

        cpu_temp = gpu_temp = None
        try:
            for hw in c.Hardware:
                hw.Update()
                hw_type = str(hw.HardwareType)

                if "Cpu" in hw_type:
                    # prefer CPU Package sensor; fall back to max of all CPU temps
                    pkg = [float(s.Value) for s in hw.Sensors
                           if s.SensorType == ST.Temperature
                           and s.Value is not None
                           and "package" in s.Name.lower()]
                    all_t = [float(s.Value) for s in hw.Sensors
                             if s.SensorType == ST.Temperature and s.Value is not None]
                    vals = pkg or all_t
                    if vals:
                        cpu_temp = round(max(vals))

                elif "Gpu" in hw_type and gpu_temp is None:
                    # prefer GPU Core; fall back to any GPU temp
                    core = [float(s.Value) for s in hw.Sensors
                            if s.SensorType == ST.Temperature
                            and s.Value is not None
                            and "core" in s.Name.lower()]
                    all_t = [float(s.Value) for s in hw.Sensors
                             if s.SensorType == ST.Temperature and s.Value is not None]
                    vals = core or all_t
                    if vals:
                        gpu_temp = round(max(vals))
        except Exception:
            pass

        return cpu_temp, gpu_temp

    def _get_cpu_temp_wmi(self) -> int | None:
        """Fallback: WMI MSAcpi (requires admin, less accurate)."""
        if not HAS_WMI:
            return None
        try:
            w = _wmi_mod.WMI(namespace="root/wmi")
            zones = w.MSAcpi_ThermalZoneTemperature()
            if zones:
                return max(round(z.CurrentTemperature / 10.0 - 273.15) for z in zones)
        except Exception:
            pass
        return None

    def _get_gpu_temp_nvsmi(self) -> int | None:
        """Fallback: nvidia-smi subprocess."""
        if not NVSMI:
            return None
        try:
            r = subprocess.run(
                [NVSMI, "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=3,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if r.returncode == 0:
                val = r.stdout.strip().splitlines()[0].strip()
                if val.isdigit():
                    return int(val)
        except Exception:
            pass
        return None

    def _temp_loop(self) -> None:
        try:
            import pythoncom
            pythoncom.CoInitialize()
        except Exception:
            pass

        # ── init LibreHardwareMonitor lib ─────────────────────────────────────
        try:
            import clr
            sys.path.insert(0, LHM_DIR)
            clr.AddReference("LibreHardwareMonitorLib")
            from LibreHardwareMonitor.Hardware import Computer, SensorType
            c = Computer()
            c.IsCpuEnabled = True
            c.IsGpuEnabled = True
            c.Open()
            self._lhm_computer   = c
            self._lhm_SensorType = SensorType
        except Exception:
            pass

        while self.running:
            cpu, gpu = self._read_lhm_temps()
            self._cpu_temp = cpu if cpu is not None else self._get_cpu_temp_wmi()
            self._gpu_temp = gpu if gpu is not None else self._get_gpu_temp_nvsmi()
            self.root.after(0, self._update_temp_ui)
            time.sleep(TEMP_INTERVAL)

        if self._lhm_computer is not None:
            try:
                self._lhm_computer.Close()
            except Exception:
                pass

    # ── UI updates ────────────────────────────────────────────────────────────

    @staticmethod
    def _ping_color(ms: int) -> str:
        return "#007a1e" if ms < 70 else "#b38600" if ms < 120 else "#cc1a1a"

    @staticmethod
    def _temp_color(deg: int) -> str:
        return "#007a1e" if deg < 60 else "#b38600" if deg < 80 else "#cc1a1a"

    @staticmethod
    def _fade(hex_color: str, factor: float) -> str:
        r = int(int(hex_color[1:3], 16) * factor + 0xff * (1 - factor))
        g = int(int(hex_color[3:5], 16) * factor + 0xff * (1 - factor))
        b = int(int(hex_color[5:7], 16) * factor + 0xff * (1 - factor))
        return f"#{r:02x}{g:02x}{b:02x}"

    def _update_ping_ui(self, loss: float) -> None:
        pings        = list(self.ping_history)[::-1]
        fade_factors = [1.0, 0.45, 0.22]

        for i, lbl in enumerate(self.ping_labels):
            if i < len(pings):
                ms, ok = pings[i]
                if ok and ms is not None:
                    color = self._fade(self._ping_color(ms), fade_factors[i])
                    text  = f"{'Ping:  ' if i == 0 else '       '}{ms} ms"
                else:
                    color = self._fade("#cc1a1a", fade_factors[i])
                    text  = f"{'Ping:  ' if i == 0 else '       '}timeout"
            else:
                color = "#cccccc"
                text  = "Ping:  ---" if i == 0 else "       ---"
            lbl.config(text=text, fg=color)

        loss_color = "#999999" if loss == 0 else "#b38600" if loss < 20 else "#cc1a1a"
        self.loss_label.config(text=f"Loss:  {loss:.0f}%", fg=loss_color)

    def _update_temp_ui(self) -> None:
        if self._cpu_temp is not None:
            self.cpu_label.config(
                text=f"CPU:   {self._cpu_temp}°C",
                fg=self._temp_color(self._cpu_temp),
            )
        else:
            # No admin → show hint
            if IS_ADMIN:
                self.cpu_label.config(text="CPU:   ---", fg="#999999")
            else:
                self.cpu_label.config(text="CPU:   ↑ admin", fg="#bbbbbb")

        if self._gpu_temp is not None:
            self.gpu_label.config(
                text=f"GPU:   {self._gpu_temp}°C",
                fg=self._temp_color(self._gpu_temp),
            )
        else:
            self.gpu_label.config(text="GPU:   ---", fg="#999999")

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def _quit(self) -> None:
        self.running = False
        if self._tray_icon:
            self._tray_icon.stop()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def _ensure_winring0_unblocked() -> bool:
    """
    Disable the Microsoft Vulnerable Driver Blocklist so WinRing0x64.sys
    (used by LibreHardwareMonitor) can load and read CPU temperatures.
    Returns True if the registry was changed and a reboot is required.
    """
    import winreg
    KEY   = r"SYSTEM\CurrentControlSet\Control\CI\Config"
    VALUE = "VulnerableDriverBlocklistEnable"
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY, 0,
                             winreg.KEY_READ | winreg.KEY_WRITE)
        try:
            current, _ = winreg.QueryValueEx(key, VALUE)
            if current == 0:
                winreg.CloseKey(key)
                return False          # already disabled, no reboot needed
        except FileNotFoundError:
            pass                      # value absent → default is enabled; create it

        winreg.SetValueEx(key, VALUE, 0, winreg.REG_DWORD, 0)
        winreg.CloseKey(key)
        return True                   # changed → reboot required
    except Exception:
        return False


def _is_pawnio_installed() -> bool:
    r = subprocess.run(["sc", "query", "PawnIO"],
                       capture_output=True, text=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return "RUNNING" in r.stdout or "STOPPED" in r.stdout


def _install_pawnio() -> None:
    """Launch LHM.exe minimised briefly so it installs the PawnIO driver, then close it."""
    lhm_exe = os.path.join(LHM_DIR, "LibreHardwareMonitor.exe")
    if not os.path.exists(lhm_exe):
        return

    si = subprocess.STARTUPINFO()
    si.dwFlags    = subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 2   # SW_SHOWMINIMIZED

    proc = subprocess.Popen(
        [lhm_exe], startupinfo=si,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )

    # Wait up to 10 s for PawnIO service to appear
    for _ in range(20):
        time.sleep(0.5)
        if _is_pawnio_installed():
            break

    proc.terminate()
    try:
        proc.wait(timeout=3)
    except Exception:
        proc.kill()


if __name__ == "__main__":
    if not _is_admin():
        _relaunch_as_admin()

    _ensure_winring0_unblocked()   # no-op if already disabled

    if not _is_pawnio_installed():
        _install_pawnio()

    PingOverlay().run()
