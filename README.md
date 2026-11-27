# MatrixDeck

A lightweight Windows tray app for the **Framework Laptop 16** that turns the
LED Matrix input modules into a customizable system
monitor, and controls the RGB keyboard and macropad lighting offline, without a browser.

<p align="center">
  <img src="docs/led-preview.png" alt="Two LED matrix modules showing CPU cores, memory, GPU, temperature, a fan, an audio spectrum and a waveform" height="420">
  &nbsp;&nbsp;
  <img src="docs/layout-editor.png" alt="The widget layout editor" height="420">
</p>

> MatrixDeck is a community project. It is not made by, affiliated with, or endorsed by Framework Computer Inc.

## Features

- **Widget layout editor.** Place, resize, rotate (90° steps) and flip rectangular widgets on a canvas
  spanning one or two LED matrix modules, with a live preview of what the LEDs show.
- **Per-widget brightness and alerts.** Keep idle meters dim and let an alert (low battery, hot CPU)
  shine at full brightness or blink.
- **Widgets**

  | Widget | Shows |
  |---|---|
  | Battery level | Charge, with a shimmer while charging |
  | CPU load | Total, per physical core, or per thread |
  | Memory, Temperature | Bar or scrolling graph |
  | GPU usage | Combined (like Task Manager) or one bar per engine: 3D, Compute/CUDA, video decode/encode, copy |
  | Fan speed | Percent of max RPM, combined or per fan; bar, graph or a spinning fan |
  | Audio waveform / spectrum | Whatever is playing on the default output device |
  | Clock | Small 3×5 digits |
  | Volume / brightness / battery pop-ups | Fade in over other widgets when the value changes, then fade out |
  | USB plug-in animation | A plug and ripple on the side and at the height of the port you used |
  | Charging animation | Power flowing in from the charger's side |

- **Layering.** Any widget can blend with what's below it, hide everything in its area, or hide only
  what is under its own pixels.
- **Display arrangement.** Slide the modules and the keyboard into the same order as on your
  laptop, the way you arrange monitors in Windows. Each module shows its ID number while you do it.
  IDs are tied to the input-deck connector, so they stay the same across reboots.
- **Fast updates.** Animated content switches to the firmware's 1-bit drawing mode for 50+ fps
  and returns to full greyscale when it settles.
- **Keyboard and macropad lighting.** Brightness, effect, speed, color and profiles, plus *Save to
  keyboard memory* and an optional dimmer level on battery. Uses the QMK/VIA protocol that
  Framework's keyboard firmware already includes.
- **Runs in the tray** and can start with Windows.

<p align="center"><img src="docs/displays.png" alt="Arranging the modules around the keyboard" width="720"></p>

## Requirements

- Framework Laptop 16 running Windows 10 or 11 (64-bit)
- One or two LED Matrix modules for the matrix features
- RGB keyboard, RGB macropad or white-backlight keyboard for the lighting features
  (the white-backlight keyboard gets brightness only)
- Fan speed needs Framework's EC driver, which comes with Framework's Windows driver bundle on recent
  BIOS versions. Everything else works without it.

## Install

1. Download `MatrixDeck-Setup-<version>.exe` from the [latest release](../../releases/latest).
2. Run it. It installs into `C:\Program Files\MatrixDeck`, adds a Start menu entry and, if you
   leave the box ticked, starts MatrixDeck with Windows.

The installer isn't code-signed, so Windows SmartScreen may say *"Windows protected your PC"*. Click
**More info → Run anyway**. Every release installer is built from this repository by the
[GitHub Actions workflow](.github/workflows/build.yml), so you can check exactly what went into it,
or build it yourself (see below).

Close Framework's own *LED Matrix Control* app (or anything else using the matrix modules) while
MatrixDeck runs. Only one program can use a module at a time.

Uninstall from **Settings → Apps**. The uninstaller asks whether to keep your settings.

## Using it

| Tab | What it's for |
|---|---|
| **Widgets & layout** | Add widgets with **+ Add**, drag to move, drag the corner square to resize. Each widget has its own brightness, layering and options. The list order is the drawing order. |
| **Displays** | Set the number of modules and slide the tiles until they match the ID numbers lit on your laptop. You can also flip a module, change IDs, and see each module's connection status and frame rate. |
| **Keyboard RGB** | Lighting for the keyboard or macropad. **Save to keyboard memory** keeps the setting even without MatrixDeck. |
| **USB ports & charging** | Windows doesn't say which side a USB port is on, so click **Learn** for each port and plug something in once. The plug-in animation then appears in the right place. |
| **Settings** | Start with Windows, frame rate, update mode (auto, greyscale or fast), fan max speed, and a live readout of every sensor. |

### Sensors

- **CPU, memory, battery:** psutil.
- **GPU:** the Windows "GPU Engine" performance counters that Task Manager uses.
- **Temperature:** LibreHardwareMonitor's sensors if it is running (most accurate), otherwise the
  ACPI thermal zones. The Settings tab shows which one is in use.
- **Fans:** read from the embedded controller through Framework's CrosEC driver, the same way
  Framework's `framework_tool` does. Percent = RPM ÷ max RPM. Set the max in **Settings → Fans**,
  let MatrixDeck learn it from the fastest speed it sees, or click **Measure max speed** (fans run at
  100 % for about 8 seconds, then go back to automatic control).
- **Volume:** Windows Core Audio. **Screen brightness:** WMI.

## Privacy and what MatrixDeck touches

MatrixDeck **makes no network connections**: no telemetry, no update checks, no accounts. It only
talks to hardware on your laptop:

| What | Why |
|---|---|
| LED matrix modules (USB serial, `VID 32AC / PID 0020`) | Drawing on the matrices |
| Keyboard or macropad (raw HID, usage page `0xFF60`) | Lighting. Writes to keyboard memory only when you click *Save to keyboard memory* |
| Embedded controller via `\\.\GLOBALROOT\Device\CrosEC` | Reading fan speeds. Writes only during *Measure max speed*, then restores automatic fan control |
| `HKCU\...\CurrentVersion\Run` value `MatrixDeck` | Only if *Start with Windows* is on |
| `%APPDATA%\MatrixDeck` | Settings (`config.json`) and a log file |

## Troubleshooting

- **The matrices went dark.** The modules sleep when the laptop tells them to (lid closed or standby)
  and after 60 seconds without data. MatrixDeck keeps them awake while it runs and reconnects on its
  own: within seconds once you use the laptop again, otherwise at most once a minute.
  **Displays → Reconnect modules** retries immediately. If a module never comes back, sleep and
  wake the laptop or reseat the module.
- **The matrices only update about 5 times a second.** That's the firmware's limit for greyscale.
  Leave **Settings → Matrix update mode** on *auto* (or choose *fast*) to use 1-bit drawing for
  animations.
- **No fan readings.** The *Fans* line at the bottom of the Settings tab says why. Usually the EC driver is missing: update to the
  latest BIOS and Framework driver bundle. If it says access was denied, run MatrixDeck as administrator.
- **Temperature shows "n/a".** Some firmware doesn't expose ACPI thermal zones. Run
  [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) in the background.
- **Anything else.** `%APPDATA%\MatrixDeck\matrixdeck.log` records connections, sleeps and wakes,
  and errors. Please attach it to bug reports.

## Building from source

You need Windows 10/11 and [Python 3.10+](https://www.python.org/downloads/) (tick *Add python.exe
to PATH*).

**Run from source:**

```bat
setup.bat    :: once: creates .venv and installs requirements.txt
run.bat      :: starts MatrixDeck (add --debug for verbose logging)
```

**Build the installer:**

```bat
build_installer.bat
```

This installs the requirements and [PyInstaller](https://pyinstaller.org) into a build environment in
`%LOCALAPPDATA%\MatrixDeckBuild`, bundles MatrixDeck into a standalone app, and packages it with
[Inno Setup](https://jrsoftware.org/isinfo.php) (installed with winget if it's missing). The result is
`installer\Output\MatrixDeck-Setup-<version>.exe`.

**Releases:** bump `APP_VERSION` in `config.py`, commit, and push a matching tag (for example
`v1.7.0`). The workflow builds the installer and attaches it to a draft release for you to review and
publish. You can also run the workflow by hand from the Actions tab to get the installer as a
download.

### Project layout

| File | Purpose |
|---|---|
| `main.py` | Entry point: logging, single instance, starts everything |
| `ui.py`, `tray.py` | tkinter interface and tray icon |
| `engine.py` | Render loop: composites widgets, rotation/flip, layering, gamma, fast/greyscale output |
| `widgets.py` | All widgets. Add a class with `@register` to create a new one |
| `ledmatrix.py` | LED matrix serial protocol, stable module IDs, per-module connection threads and recovery |
| `sensors.py` | CPU/GPU/memory/battery/temperature/volume/brightness, audio capture, USB arrivals, EC fan reading |
| `keyboard_rgb.py` | QMK/VIA lighting control |
| `config.py` | Settings defaults and storage (`APP_VERSION` lives here) |
| `font.py`, `autostart.py` | 3×5 pixel font; Start with Windows |
| `installer/` | `build_installer.py` (PyInstaller and Inno Setup) and `MatrixDeck.iss` |

## Acknowledgements

- Framework's open-source [inputmodule-rs](https://github.com/FrameworkComputer/inputmodule-rs)
  firmware, which documents the LED matrix protocol, and
  [framework-system](https://github.com/FrameworkComputer/framework-system) (`framework_tool`) for the
  EC interface
- [QMK](https://qmk.fm) and [VIA](https://www.caniusevia.com) for the keyboard lighting protocol
- [pyserial](https://github.com/pyserial/pyserial), [hidapi](https://github.com/trezor/cython-hidapi),
  [psutil](https://github.com/giampaolo/psutil), [pystray](https://github.com/moses-palmer/pystray),
  [pycaw](https://github.com/AndreMiras/pycaw), [PyAudioWPatch](https://github.com/s0d3s/PyAudioWPatch),
  [pywin32](https://github.com/mhammond/pywin32), [NumPy](https://numpy.org) and
  [Pillow](https://python-pillow.org)
