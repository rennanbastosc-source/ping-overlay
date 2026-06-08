# Ping Overlay

A lightweight always-on-top Windows overlay that shows real-time network and system stats with a city pop / Japanese 80s aesthetic.

![Platform](https://img.shields.io/badge/platform-Windows-blue)
![.NET](https://img.shields.io/badge/.NET-8.0-purple)
![License](https://img.shields.io/badge/license-MIT-green)

## Features

| | |
|---|---|
| **Ping** | Last 3 pings to 8.8.8.8 with fade effect, updated every 500 ms |
| **Packet loss** | Rolling 20-ping history |
| **CPU temp** | Via OpenHardwareMonitor (WinRing0); WMI ACPI fallback |
| **GPU temp** | NVIDIA / AMD / Intel via OpenHardwareMonitor |
| **CPU load** | % total across all cores |
| **RAM** | % physical memory in use |
| **Disk** | % disk activity (Physical Disk) |
| **System tray** | Minimizes to tray; icon shows live ping value |
| **City pop theme** | Dark `#0e0c1a` background, neon cyan/magenta/orange palette, procedural pixel-art city skyline |

## Download

> **Windows only** — this app uses WPF and Win32 APIs not available on macOS or Linux.

Grab the latest self-contained `.exe` from [**Releases**](../../releases/latest) — no .NET installation required.

### Requirements
- Windows 10 / 11 x64
- **Run as Administrator** (required for hardware sensor access — UAC prompt appears automatically)

## Building from source

```bash
# Requires .NET 8 SDK
git clone https://github.com/rennanbastosc-source/ping-overlay
cd ping-overlay/PingOverlay
dotnet build -c Release -p:Platform=x64
```

### Publish self-contained single-file exe

```bash
dotnet publish PingOverlay/PingOverlay.csproj -c Release -p:Platform=x64 `
  -r win-x64 --self-contained true `
  -p:PublishSingleFile=true `
  -p:IncludeNativeLibrariesForSelfExtract=true `
  -o publish
```

## Hardware sensor notes

The app uses [OpenHardwareMonitorLib](https://www.nuget.org/packages/OpenHardwareMonitorLib) (WinRing0 driver).  
If CPU temperatures show as static, run this once in an elevated PowerShell to unblock the driver:

```powershell
Set-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\CI\Config" `
  -Name VulnerableDriverBlocklistEnable -Value 0
```

## License

MIT
