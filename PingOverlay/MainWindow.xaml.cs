using System.Diagnostics;
using System.Management;
using System.Net.NetworkInformation;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Input;
using OpenHardwareMonitor.Hardware;
using WpfColor  = System.Windows.Media.Color;
using WpfColors = System.Windows.Media.Colors;
using SolidBrush = System.Windows.Media.SolidColorBrush;
using WpfColorConv = System.Windows.Media.ColorConverter;

namespace PingOverlay;

public partial class MainWindow : Window
{
    // ── Constants ────────────────────────────────────────────────────────────
    private const string PingHost   = "8.8.8.8";
    private const int    Interval   = 500;
    private const int    HistSize   = 20;
    private const int    PingDisplay = 3;

    // ── Colors ───────────────────────────────────────────────────────────────
    private static readonly WpfColor CGood = ParseColor("#00e5ff"); // neon cyan
    private static readonly WpfColor CWarn = ParseColor("#ff9a3c"); // sunset orange
    private static readonly WpfColor CBad  = ParseColor("#ff4d94"); // neon magenta
    private static readonly WpfColor CGray = ParseColor("#6b5a8a"); // muted purple
    private static readonly WpfColor CBg   = ParseColor("#0e0c1a"); // background

    private static WpfColor ParseColor(string hex) =>
        (WpfColor)WpfColorConv.ConvertFromString(hex);

    // ── State ────────────────────────────────────────────────────────────────
    private readonly Queue<(int? ms, bool ok)> _pings  = new();
    private readonly Queue<bool>               _losses = new();
    private Computer?                            _lhm;
    private System.Windows.Forms.NotifyIcon?     _tray;
    private readonly CancellationTokenSource     _cts  = new();
    private PerformanceCounter?                  _diskCounter;

    [DllImport("user32.dll")] private static extern bool DestroyIcon(IntPtr h);

    [StructLayout(LayoutKind.Sequential)]
    private struct MEMORYSTATUSEX
    {
        public uint  dwLength;
        public uint  dwMemoryLoad;
        public ulong ullTotalPhys;
        public ulong ullAvailPhys;
        public ulong ullTotalPageFile;
        public ulong ullAvailPageFile;
        public ulong ullTotalVirtual;
        public ulong ullAvailVirtual;
        public ulong ullAvailExtendedVirtual;
    }
    [DllImport("kernel32.dll")] private static extern bool GlobalMemoryStatusEx(ref MEMORYSTATUSEX lpBuffer);
    private IntPtr _lastIcon = IntPtr.Zero;

    // ── Init ─────────────────────────────────────────────────────────────────
    public MainWindow()
    {
        InitializeComponent();

        try
        {
            _lhm = new Computer { IsCpuEnabled = true, IsGpuEnabled = true };
            _lhm.Open(false);
        }
        catch { _lhm = null; }

        try
        {
            _diskCounter = new PerformanceCounter("PhysicalDisk", "% Disk Time", "_Total");
            _diskCounter.NextValue(); // prime — first read always returns 0
        }
        catch { _diskCounter = null; }

        _ = PingLoopAsync(_cts.Token);
        _ = TempLoopAsync(_cts.Token);
    }

    // ── Ping loop ─────────────────────────────────────────────────────────────
    private async Task PingLoopAsync(CancellationToken ct)
    {
        using var pinger = new Ping();
        while (!ct.IsCancellationRequested)
        {
            int? ms = null; bool ok = false;
            try
            {
                var r = await pinger.SendPingAsync(PingHost, 1500);
                if (r.Status == IPStatus.Success) { ms = (int)r.RoundtripTime; ok = true; }
            }
            catch { }

            if (_pings.Count  >= PingDisplay) _pings.Dequeue();
            if (_losses.Count >= HistSize)     _losses.Dequeue();
            _pings.Enqueue((ms, ok));
            _losses.Enqueue(ok);

            double loss = _losses.Count > 0
                ? _losses.Count(x => !x) * 100.0 / _losses.Count : 0;

            SetTrayIcon(ms, ok);
            Dispatcher.Invoke(() => RefreshPingUi(loss));

            await Task.Delay(Interval, ct).ContinueWith(_ => { });
        }
    }

    // ── Hardware loop ─────────────────────────────────────────────────────────
    private async Task TempLoopAsync(CancellationToken ct)
    {
        while (!ct.IsCancellationRequested)
        {
            var result = await Task.Run(ReadHardware, ct);
            Dispatcher.Invoke(() =>
            {
                RefreshTempUi(result.cpuTemp, result.gpuTemp);
                RefreshLoadUi(result.cpuLoad, result.ramLoad, result.diskLoad);
            });
            await Task.Delay(Interval, ct).ContinueWith(_ => { });
        }
    }

    private (int? cpuTemp, int? gpuTemp, int? cpuLoad, int? ramLoad, int? diskLoad) ReadHardware()
    {
        int? cpuTemp = null, gpuTemp = null, cpuLoad = null;

        if (_lhm is not null)
        {
            try
            {
                foreach (var hw in _lhm.Hardware)
                {
                    hw.Update();

                    if (hw.HardwareType == HardwareType.Cpu)
                    {
                        // Temperature
                        var temps = hw.Sensors
                            .Where(s => s.SensorType == SensorType.Temperature && s.Value.HasValue)
                            .ToList();
                        var pkg = temps.FirstOrDefault(s =>
                            s.Name.Contains("Package", StringComparison.OrdinalIgnoreCase));
                        var tv = pkg?.Value ?? temps.Select(s => s.Value!.Value)
                                                    .DefaultIfEmpty(float.NaN).Max();
                        if (!float.IsNaN(tv)) cpuTemp = (int)MathF.Round(tv);

                        // Load
                        var total = hw.Sensors.FirstOrDefault(s =>
                            s.SensorType == SensorType.Load &&
                            s.Name.Contains("Total", StringComparison.OrdinalIgnoreCase) &&
                            s.Value.HasValue);
                        if (total?.Value is float lv) cpuLoad = (int)MathF.Round(lv);
                    }
                    else if (gpuTemp is null &&
                             hw.HardwareType is HardwareType.GpuNvidia
                                             or HardwareType.GpuAmd
                                             or HardwareType.GpuIntel)
                    {
                        var sensors = hw.Sensors
                            .Where(s => s.SensorType == SensorType.Temperature && s.Value.HasValue)
                            .ToList();
                        var core = sensors.FirstOrDefault(s =>
                            s.Name.Contains("Core", StringComparison.OrdinalIgnoreCase));
                        var v = core?.Value ?? sensors.Select(s => s.Value!.Value)
                                                      .DefaultIfEmpty(float.NaN).Max();
                        if (!float.IsNaN(v)) gpuTemp = (int)MathF.Round(v);
                    }
                }
            }
            catch { }
        }

        if (cpuTemp is null) cpuTemp = ReadCpuTempWmi();

        // RAM via GlobalMemoryStatusEx
        int? ramLoad = null;
        try
        {
            var ms = new MEMORYSTATUSEX { dwLength = (uint)Marshal.SizeOf<MEMORYSTATUSEX>() };
            if (GlobalMemoryStatusEx(ref ms)) ramLoad = (int)ms.dwMemoryLoad;
        }
        catch { }

        // Disk activity
        int? diskLoad = null;
        try
        {
            if (_diskCounter is not null)
                diskLoad = (int)Math.Min(100, Math.Round(_diskCounter.NextValue()));
        }
        catch { }

        return (cpuTemp, gpuTemp, cpuLoad, ramLoad, diskLoad);
    }

    private static int? ReadCpuTempWmi()
    {
        try
        {
            using var searcher = new ManagementObjectSearcher(
                new ManagementScope(@"root\wmi"),
                new ObjectQuery("SELECT CurrentTemperature FROM MSAcpi_ThermalZoneTemperature"));
            int max = int.MinValue;
            foreach (ManagementObject obj in searcher.Get())
            {
                int c = (int)Math.Round(Convert.ToDouble(obj["CurrentTemperature"]) / 10.0 - 273.15);
                if (c > max) max = c;
            }
            return max == int.MinValue ? null : max;
        }
        catch { return null; }
    }

    // ── UI helpers ────────────────────────────────────────────────────────────
    private static WpfColor PingColor(int ms)  => ms < 70  ? CGood : ms < 120 ? CWarn : CBad;
    private static WpfColor TempColor(int t)   => t  < 60  ? CGood : t  < 80  ? CWarn : CBad;
    private static WpfColor LoadColor(int pct) => pct < 50 ? CGood : pct < 80 ? CWarn : CBad;

    private static WpfColor Fade(WpfColor c, double f) => WpfColor.FromRgb(
        (byte)(c.R * f + CBg.R * (1 - f)),
        (byte)(c.G * f + CBg.G * (1 - f)),
        (byte)(c.B * f + CBg.B * (1 - f)));

    private void RefreshPingUi(double loss)
    {
        var entries = _pings.Reverse().ToArray();
        double[] fades  = [1.0, 0.45, 0.22];
        var      labels = new[] { Ping0, Ping1, Ping2 };

        for (int i = 0; i < labels.Length; i++)
        {
            if (i < entries.Length)
            {
                var (ms, ok) = entries[i];
                string pfx = i == 0 ? "Ping:  " : "       ";
                if (ok && ms.HasValue)
                {
                    labels[i].Text       = $"{pfx}{ms} ms";
                    labels[i].Foreground = new SolidBrush(Fade(PingColor(ms.Value), fades[i]));
                }
                else
                {
                    labels[i].Text       = $"{pfx}timeout";
                    labels[i].Foreground = new SolidBrush(Fade(CBad, fades[i]));
                }
            }
            else
            {
                labels[i].Text       = i == 0 ? "Ping:  ---" : "       ---";
                labels[i].Foreground = new SolidBrush(WpfColors.LightGray);
            }
        }

        LossLabel.Text       = $"Loss:  {loss:F0}%";
        LossLabel.Foreground = new SolidBrush(loss == 0 ? CGray : loss < 20 ? CWarn : CBad);
    }

    private void RefreshLoadUi(int? cpuLoad, int? ramLoad, int? diskLoad)
    {
        if (cpuLoad.HasValue) { CpuLoadLabel.Text = $"CPU:   {cpuLoad}%";  CpuLoadLabel.Foreground = new SolidBrush(LoadColor(cpuLoad.Value)); }
        else                  { CpuLoadLabel.Text = "CPU:   ---";           CpuLoadLabel.Foreground = new SolidBrush(CGray); }

        if (ramLoad.HasValue) { RamLabel.Text = $"RAM:   {ramLoad}%";      RamLabel.Foreground = new SolidBrush(LoadColor(ramLoad.Value)); }
        else                  { RamLabel.Text = "RAM:   ---";               RamLabel.Foreground = new SolidBrush(CGray); }

        if (diskLoad.HasValue) { DiskLabel.Text = $"Disk:  {diskLoad}%";   DiskLabel.Foreground = new SolidBrush(LoadColor(diskLoad.Value)); }
        else                   { DiskLabel.Text = "Disk:  ---";             DiskLabel.Foreground = new SolidBrush(CGray); }
    }

    private void RefreshTempUi(int? cpu, int? gpu)
    {
        if (cpu.HasValue) { CpuLabel.Text = $"CPU:   {cpu}°C"; CpuLabel.Foreground = new SolidBrush(TempColor(cpu.Value)); }
        else              { CpuLabel.Text = "CPU:   ---";        CpuLabel.Foreground = new SolidBrush(CGray); }

        if (gpu.HasValue) { GpuLabel.Text = $"GPU:   {gpu}°C"; GpuLabel.Foreground = new SolidBrush(TempColor(gpu.Value)); }
        else              { GpuLabel.Text = "GPU:   ---";        GpuLabel.Foreground = new SolidBrush(CGray); }
    }

    // ── Tray icon ─────────────────────────────────────────────────────────────
    private void SetTrayIcon(int? ms, bool ok)
    {
        if (_tray is null) return;

        using var bmp = new System.Drawing.Bitmap(64, 64);
        using var g   = System.Drawing.Graphics.FromImage(bmp);
        g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;

        var bg = ok && ms.HasValue
            ? (ms < 70  ? System.Drawing.Color.FromArgb(0, 229, 255)
             : ms < 120 ? System.Drawing.Color.FromArgb(255, 154, 60)
                        : System.Drawing.Color.FromArgb(255, 77, 148))
            : System.Drawing.Color.FromArgb(107, 90, 138);

        using (var br = new System.Drawing.SolidBrush(bg))
            g.FillEllipse(br, 1, 1, 62, 62);

        var text = ok && ms.HasValue ? Math.Min(ms.Value, 999).ToString() : "---";
        var fs   = text.Length <= 2 ? 26f : text.Length == 3 ? 20f : 16f;
        using var font = new System.Drawing.Font("Arial", fs, System.Drawing.FontStyle.Bold);
        using var fmt  = new System.Drawing.StringFormat
            { Alignment = System.Drawing.StringAlignment.Center,
              LineAlignment = System.Drawing.StringAlignment.Center };
        g.DrawString(text, font, System.Drawing.Brushes.White,
                     new System.Drawing.RectangleF(0, 0, 64, 64), fmt);

        IntPtr h = bmp.GetHicon();
        _tray.Icon = System.Drawing.Icon.FromHandle(h);
        if (_lastIcon != IntPtr.Zero) DestroyIcon(_lastIcon);
        _lastIcon = h;
    }

    // ── Minimize to tray ──────────────────────────────────────────────────────
    private void GoToTray()
    {
        _tray = new System.Windows.Forms.NotifyIcon { Visible = true, Text = "Ping Overlay" };

        using var bmp = new System.Drawing.Bitmap(64, 64);
        using var g   = System.Drawing.Graphics.FromImage(bmp);
        using var br  = new System.Drawing.SolidBrush(System.Drawing.Color.FromArgb(136, 136, 136));
        g.FillEllipse(br, 1, 1, 62, 62);
        IntPtr h = bmp.GetHicon();
        _tray.Icon = System.Drawing.Icon.FromHandle(h);
        _lastIcon  = h;

        var menu = new System.Windows.Forms.ContextMenuStrip();
        menu.Items.Add("Mostrar", null, (_, _) => Dispatcher.Invoke(RestoreFromTray));
        menu.Items.Add("Fechar",  null, (_, _) => Dispatcher.Invoke(Quit));
        _tray.ContextMenuStrip = menu;
        _tray.DoubleClick     += (_, _) => Dispatcher.Invoke(RestoreFromTray);

        Hide();
    }

    private void RestoreFromTray()
    {
        _tray?.Dispose();
        _tray = null;
        Show();
        Activate();
        Topmost = true;
    }

    // ── Window events ─────────────────────────────────────────────────────────
    private void Window_MouseDown(object sender, MouseButtonEventArgs e)
    {
        if (e.LeftButton == MouseButtonState.Pressed && !e.Handled) DragMove();
    }

    private void MinBtn_Click(object s, MouseButtonEventArgs e)   { e.Handled = true; GoToTray(); }
    private void CloseBtn_Click(object s, MouseButtonEventArgs e) { e.Handled = true; Quit(); }

    private void MinBtn_Enter(object s, System.Windows.Input.MouseEventArgs e)
        => MinBtn.Foreground = new SolidBrush(CWarn);
    private void MinBtn_Leave(object s, System.Windows.Input.MouseEventArgs e)
        => MinBtn.Foreground = new SolidBrush(ParseColor("#4a3a6a"));
    private void CloseBtn_Enter(object s, System.Windows.Input.MouseEventArgs e)
        => CloseBtn.Foreground = new SolidBrush(CBad);
    private void CloseBtn_Leave(object s, System.Windows.Input.MouseEventArgs e)
        => CloseBtn.Foreground = new SolidBrush(ParseColor("#4a3a6a"));

    // ── Lifecycle ─────────────────────────────────────────────────────────────
    private void Quit()
    {
        _cts.Cancel();
        _tray?.Dispose();
        _lhm?.Close();
        _diskCounter?.Dispose();
        if (_lastIcon != IntPtr.Zero) DestroyIcon(_lastIcon);
        System.Windows.Application.Current.Shutdown();
    }

    protected override void OnClosed(EventArgs e) { Quit(); base.OnClosed(e); }
}
