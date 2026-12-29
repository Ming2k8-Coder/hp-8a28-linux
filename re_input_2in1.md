# HP ENVY x360 13-bf0xxx (`8A28`) — Input, `ithc`, Sensors & Hyprland Audit

**System:** HP ENVY x360 2-in-1 Laptop 13-bf0xxx (Board `8A28`, BIOS `F.37` `10/28/2026`), `linux-surface 7.3.6-arch1-1-surface`, Hyprland `0.57.2` (Lua config via UWSM), Caelestia Quickshell (`caelestia-shell-git 2.5.0.r81.gd88fc0a-1`, `noctalia-qs 0.0.12-2`), `eDP-1` Samsung Display Corp. `0x4166` (`2880x1800@60`, OLED, `290x190 mm`).

---

## 1. Critical Findings Summary

| Issue | Evidence / Impact | Recommended Fix |
|---|---|---|
| **`auto_tablet.sh` journald flood** | **53,549** `sudo: a password is required` entries in current boot (`sudo -n dd if=/sys/kernel/debug/ec/ec0/io` every `0.3s`). | Replace with event-driven Python `evdev` listener (0% CPU, zero sudo, suspend/resume recovery). Verify switch polarity first (see §2.4). |
| **`Intel HID switches` (`event25`) disagrees with `HP WMI`** | `event25` (`INTC1070:00`) reads **`SW_TABLET_MODE=1`** while `event17` (`HP WMI hotkeys`) reads **`SW_TABLET_MODE=0`** and `/sys/devices/platform/hp-wmi/tablet=0`. | Do **not** blindly trust `event25`. Test physical fold with `evtest`; suppress bogus `event25` via `options intel_hid enable_sw_tablet_mode=0` if stuck. |
| **`auto_brightness.sh` harsh stepping & unscaled raw ALS** | Reads `in_intensity_both_raw` ignoring `in_illuminance_scale=0.001000000`. Indoor raw `776..1062` (`0.78..1.06` scaled lux) falls in `<2000 -> 18%`, causing abrupt jumps, no hysteresis, no manual-override pause. | Replace with pure-Python daemon using scaled lux, smooth log curve, hysteresis, gradual ramp, and pause-on-manual-adjust (see §3.2). |
| **`TouchOverlay.qml` lacks restart handling** | `Process { id: touchProc }` has no `onExited` or restart `Timer`; if `touch_feed.py` exits, overlay stops permanently and leaves stale points on screen. | Clear `activePoints = []` and restart with backoff in `onExited` (see §3.3). |
| **Duplicate `hl.monitor` for `eDP-1`** | `monitors.lua` sets `bitdepth = 10`; `tablet_2in1.lua` (required later in `hyprland.lua`) redeclares `eDP-1` without `bitdepth = 10`. | Remove `hl.monitor` from `tablet_2in1.lua`; keep single declaration in `monitors.lua`. |
| **Broken / missing commands in Hyprland config** | `easyeffects` (`autostart.lua`), `hyprlock` (`binds.lua` & `shortcuts-help.sh`), `thunar` (`binds.lua` & `shortcuts-help.sh`) are **not installed**. `dolphin` IS installed and Caelestia has built-in `Lock` + `IdleMonitors`. | Clean up `autostart.lua`, point `Super+E` to `dolphin`, point `Super+Alt+L` to `qs -c caelestia ipc call lock lock`, remove `xhost +SI:localuser:root`. |
| **No OLED idle/DPMS manager configured** | `hypridle` / `hyprlock` are not installed; Caelestia's `IdleMonitors.qml` is active and driven by `GlobalConfig.general.idle` (no user `shell.json` overrides yet). | Configure Caelestia idle timeouts (dim / lock / `dpms off` / `lockBeforeSleep`) or install `hypridle`. Do **not** enable `shaders/oled_pixel_shift.glsl` globally (hurts battery & blocks direct scanout). |
| **Stale `keybinds.conf`, `shortcuts-help.sh`, Noctalia rules** | `keybinds.conf` is unused (Hyprland loads `hyprland.lua`). `shortcuts-help.sh` lists wrong `Super+V` & old `grim/slurp` screenshot. `windowrules.lua` has dead `noctalia-*` window/layer rules. | Sync `shortcuts-help.sh`, archive/remove `keybinds.conf`, remove dead Noctalia rules. |
| **`gcal_feed.py` hangs ~9s + UTC+7 bug** | Sequential `ECal.Client.connect_sync(..., 5, None)` blocks ~3s on each of 3 CalDAV sources (~9s total; timed out at 8s). Also formats local midnight with literal `"Z"` suffix (7h offset in `UTC+7`). | Query in parallel (`ThreadPoolExecutor`, wait `1`s) and convert `start`/`end` to UTC before formatting. |

---

## 2. Hardware & Input Audit

### 2.1 Intel Touch Host Controller (`ithc`, PCI `0000:00:10.6`, `8086:51d0`, subsys `103c:8a28`)
- **Non-Surface HID mode:** `iptsd` is not needed. Palm rejection during pen use is handled by digitizer firmware/libinput proximity suppression.
- **No module parameters exposed:** `/sys/module/ithc/parameters/` does not exist in `linux-surface 7.3.6-arch1-1-surface` (`activeltr`/`idleltr` are unavailable on this build; no `DMA RX timeout` errors observed).
- **Touchscreen (`/dev/input/event13`, `04f3:2fce`):**
  - `INPUT_PROP_DIRECT`, `BTN_TOUCH`, `ABS_MT_SLOT` `0..9` (10-point multitouch)
  - `ABS_X` / `ABS_MT_POSITION_X`: `0..3600`, res `13` (`276 mm` reported vs `290 mm` panel)
  - `ABS_Y` / `ABS_MT_POSITION_Y`: `0..2256`, res `13` (`173 mm` reported vs `190 mm` panel)
  - `ABS_MT_TOUCH_MAJOR/MINOR`: `0..255`, `ABS_MT_ORIENTATION`: `0..1`, `MSC_TIMESTAMP`
- **Stylus (`/dev/input/event14`, `04f3:2fce`):**
  - `INPUT_PROP_DIRECT`, `BTN_TOOL_PEN`, `BTN_TOOL_RUBBER`, `BTN_TOUCH`, `BTN_STYLUS`
  - `ABS_X`: `0..19200`, res `67` (`286.6 mm`), `ABS_Y`: `0..12032`, res `67` (`179.6 mm`)
  - **Pressure:** `ABS_PRESSURE` `0..4096` (4096 levels)
  - **Tilt:** `ABS_TILT_X` / `ABS_TILT_Y` `-9000..9000`, res `5730` (±90°)
- **Phantom/dummy nodes:** `event15` (`... Keyboard`), `event16` (`... Consumer Control`), and `/sys/class/power_supply/hid-0001:04F3:2FCE.0012-battery-7` (`status=Unknown`, `capacity=0`, `present=1`, `online=1`, `scope=Device`) are stubs from ELAN's HID descriptor; safe to ignore.
- **Journal messages:**
  - `ithc 0000:00:10.6: no ACPI config, using legacy mode` — expected on non-Surface laptops (normal).
  - `ithc 0000:00:10.6: hid_input_report failed with -1 (size 61, report ID 0xff)` — occurred **once** (`07:59:01`, ~8 min after `07:51:11` s2idle resume). Vendor telemetry report ID `0xff` rejected by HID core; non-fatal and not flooding. Note `ithc` re-enumerated `event13..16` on resume at `07:51:11`, which is why the old `touch_feed.py` spun on deleted FDs (being fixed separately).

### 2.2 Touchpad (`SYNA32CF:00 06CB:CECD`, I2C `i2c-1`)
- `/dev/input/event19`: `INPUT_PROP_POINTER`, `INPUT_PROP_BUTTONPAD`, `ABS_MT_SLOT` `0..4` (5-point multitouch), `1332x828`, res `12` (`111x69 mm`), `ID_INPUT_TOUCHPAD_INTEGRATION=internal`.
- Paired mouse fallback: `/dev/input/event18` (`REL_X/Y`, `BTN_LEFT/RIGHT`).
- Hyprland `libinput` (`1.33.0-1.1`) defaults already active: `disable_while_typing = True`, `tap-to-click = True`, `tap-and-drag = True`, `natural_scroll = True` (set in `inputs.lua`).

### 2.3 Keyboard, Hotkeys & Switches
- `99-input-uaccess.rules` sets `GROUP="input", MODE="0660", TAG+="uaccess"` on `/dev/input/event*`, so unprivileged `python-evdev` (`2.0.0-1.1`) works with **zero sudo**.
- `event0` (`Lid Switch`): `SW_LID=0`.
- `event3` (`AT Translated Set 2 keyboard`): `/etc/udev/hwdb.d/90-hp-envy-8a28.hwdb` remaps scancode `0x82` -> `micmute`.
- `event11` (`Intel HID events`, `INTC1070:00`): volume, mute, brightness, sleep, power, play/pause, stop, home/end/pgup/pgdn, numlock.
- `event12` (`Intel HID 5 button array`, `INTC1070:00`): `KEY_ROTATE_LOCK_TOGGLE`, `KEY_LEFTMETA`, power, vol+/- (`intel_hid.enable_5_button_array=N` currently).
- `event17` (`HP WMI hotkeys`): `KEY_MICMUTE`, `KEY_FN_ESC`, `KEY_TOUCHPAD_ON/OFF`, `KEY_BRIGHTNESSUP/DOWN`, `KEY_ROTATE_DISPLAY`, `SW_TABLET_MODE=0`, `SW_DOCK=0`. Sysfs `/sys/devices/platform/hp-wmi/tablet` = `0`. Benign log on boot/resume: `hp_wmi: Unknown event_id - 131073 - 0x0`.
- `event25` (`Intel HID switches`, `INTC1070:00`): **`SW_TABLET_MODE=1`** (`intel_hid.enable_sw_tablet_mode=1`). Disagrees with `HP WMI`.

### 2.4 Intel ISH Sensors (`iio:device0..5`), `iio-sensor-proxy` & `iio-hyprland`
| Node | Name | Key Live Readings / Notes |
|---|---|---|
| `iio:device0` | `gravity` | 10 Hz, scale `9.806e-6` (`x=-794, y=950648, z=309922`) |
| `iio:device1` | `relative_orientation` | 10 Hz quaternion, scale `1e-4` |
| `iio:device2` | `gyro_3d` | 10 Hz, scale `1.74e-7` |
| `iio:device3` | `als` | `in_illuminance_raw=776` (`in_intensity_both_raw=776`), `scale=0.001`, `offset=0`, `hysteresis_relative=0.01`, `10 Hz`. `monitor-sensor`: `0.776 lux`. Logs `hid-sensor-hub 001F:8087:0AC2.0008: No report with id 0xffffffff found` on read (harmless driver quirk). |
| `iio:device4` | `accel_3d` | `x=-354, y=-938174, z=-305794`, scale `9.806e-6` (`~ -9.20 m/s² Y, -3.00 m/s² Z` = upright laptop tilted ~18°). `monitor-sensor`: `orientation: normal, tilt: vertical`. **No `ACCEL_MOUNT_MATRIX` override needed** for normal orientation. |
| `iio:device5` | `hinge` | `hid_sensor_custom_intel_hinge` (`HID-SENSOR-INT-020b`), `angl0=hinge`, `angl1=screen`, `angl2=keyboard` — all return **`0`** (scale `0.017453293` rad/deg). Likely firmware does not populate polled sysfs raw values on `8A28`. |

- `iio-sensor-proxy 3.9-1.1` is active and correctly claims `iio:device3` (ALS) and `iio:device4` (accel).
- `iio-hyprland-git r98.460a7b5-1` is running and natively emits Hyprland `0.57` Lua `hyprctl eval` commands rotating `eDP-1`, `input.touchdevice.transform`, and `input.tablet.transform` together. (Note: passing `--help` crashes it with D-Bus close abort — harmless, avoid calling with invalid monitor name.)

### 2.5 Physical Verification Needed (Cannot Test Without Folding Hinge)
Run this as your normal user (no sudo) while folding laptop -> tent -> tablet -> laptop:
```bash
evtest /dev/input/event17  # Check HP WMI SW_TABLET_MODE
evtest /dev/input/event25  # Check Intel HID SW_TABLET_MODE
```
- If **`event17`** toggles `0 <-> 1` cleanly: use `HP WMI hotkeys` only (and add `options intel_hid enable_sw_tablet_mode=0` to `/etc/modprobe.d/intel_hid.conf`).
- If **`event25`** toggles `0 <-> 1` cleanly (after EC/hinge movement): switch listener target accordingly.
- If **neither** toggles reliably on `8A28` (only `EC0[0x26]` changes per `hp-8a28-linux/README.md`): deploy a tiny **root-owned systemd service** (no `sudo` polling!) watching `/sys/kernel/debug/ec/ec0/io` at `0.5–1.0s` (or emitting a `uinput` `SW_TABLET_MODE` device that user-space/libinput consumes cleanly!). Never use `sudo -n dd` from a user script.

---

## 3. Proposed Drop-In Replacements (Not Applied Yet)

### 3.1 `~/.config/hypr/scripts/auto_tablet.py` (replaces `auto_tablet.sh`)
Event-driven (`select()` — **0% CPU**, zero sudo, zero journal spam, handles suspend/resume re-enumeration). Defaults to `HP WMI hotkeys` (override via `TABLET_SWITCH_DEVICES="HP WMI hotkeys,Intel HID switches"` after running the `evtest` test above).

```python
#!/usr/bin/env python3
"""Event-driven 2-in-1 tablet mode watcher using evdev SW_TABLET_MODE (0% CPU, no sudo)."""
import array
import fcntl
import glob
import os
import select
import signal
import subprocess
import time
import evdev
from evdev import ecodes

PREFERRED_NAMES = [
    s.strip()
    for s in os.environ.get("TABLET_SWITCH_DEVICES", "HP WMI hotkeys").split(",")
    if s.strip()
]
STATE_FILE = "/tmp/tablet_mode_state"
KBD = "at-translated-set-2-keyboard"
TOUCHPAD = "syna32cf:00-06cb:cecd-touchpad"
running = True


def _stop(_sig, _frame):
    global running
    running = False


def read_sw_tablet(dev: evdev.InputDevice) -> int | None:
    if ecodes.SW_TABLET_MODE not in dev.capabilities().get(ecodes.EV_SW, []):
        return None
    buf = array.array("B", [0] * ((ecodes.SW_MAX // 8) + 1))
    # EVIOCGSW(len)
    fcntl.ioctl(dev.fd, 0x8000451B + (len(buf) << 16), buf)
    return (buf[ecodes.SW_TABLET_MODE // 8] >> (ecodes.SW_TABLET_MODE % 8)) & 1


def find_devices() -> dict[int, evdev.InputDevice]:
    devs: dict[int, evdev.InputDevice] = {}
    for path in sorted(glob.glob("/dev/input/event*")):
        try:
            d = evdev.InputDevice(path)
        except OSError:
            continue
        sw = d.capabilities().get(ecodes.EV_SW, [])
        if ecodes.SW_TABLET_MODE in sw and any(n in d.name for n in PREFERRED_NAMES):
            devs[d.fd] = d
        else:
            d.close()
    return devs


def set_mode(tablet: bool) -> None:
    en = "false" if tablet else "true"
    subprocess.run(
        ["hyprctl", "eval", f'hl.config({{ device = {{ {{ name = "{KBD}", enabled = {en} }}, {{ name = "{TOUCHPAD}", enabled = {en} }} }} }})'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if tablet:
        subprocess.run(["pkill", "-x", "wvkbd-mobintl"], stderr=subprocess.DEVNULL)
        subprocess.Popen(["wvkbd-mobintl", "-L", "300"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        open(STATE_FILE, "w").close()
        subprocess.run(["notify-send", "-u", "low", "Chế độ Tablet (Tự động)", "Đã khóa phím cứng & bật bàn phím ảo"], stderr=subprocess.DEVNULL)
    else:
        subprocess.run(["pkill", "-x", "wvkbd-mobintl"], stderr=subprocess.DEVNULL)
        if os.path.exists(STATE_FILE):
            os.remove(STATE_FILE)
        subprocess.run(["notify-send", "-u", "low", "Chế độ Laptop (Tự động)", "Đã mở lại bàn phím & touchpad"], stderr=subprocess.DEVNULL)


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    last_mode: bool | None = None
    devs: dict[int, evdev.InputDevice] = {}

    try:
        while running:
            if not devs:
                devs = find_devices()
                if not devs:
                    time.sleep(2.0)
                    continue
                for d in devs.values():
                    state = read_sw_tablet(d)
                    if state is not None and bool(state) != last_mode:
                        if last_mode is not None or state == 1:
                            set_mode(bool(state))
                        last_mode = bool(state)

            try:
                rlist, _, _ = select.select(list(devs.keys()), [], [], 5.0)
            except (OSError, ValueError):
                for d in devs.values():
                    d.close()
                devs.clear()
                continue

            for fd in rlist:
                dev = devs.get(fd)
                if not dev:
                    continue
                try:
                    for ev in dev.read():
                        if ev.type == ecodes.EV_SW and ev.code == ecodes.SW_TABLET_MODE:
                            tablet = bool(ev.value)
                            if tablet != last_mode:
                                set_mode(tablet)
                                last_mode = tablet
                except OSError:
                    dev.close()
                    devs.pop(fd, None)
    finally:
        for d in devs.values():
            d.close()


if __name__ == "__main__":
    main()
```

### 3.2 `~/.config/hypr/scripts/auto_brightness.py` (replaces `auto_brightness.sh`)
Single Python process (no `cat`/`timeout`/`awk` forks), reads scaled lux `(raw + offset) * scale`, applies smooth logarithmic OLED curve (calibrated to current `0.78..1.06` scaled lux indoor baseline -> ~22–28%, adjustable via `ALS_OFFSET`/`CURVE`), adds hysteresis (`±25%` relative or `≥4%` backlight delta), ramps smoothly in 1% steps, and **pauses for 10 min when the user adjusts brightness manually** (Windows Adaptive Brightness behavior).

```python
#!/usr/bin/env python3
"""Smooth, hysteresis-gated OLED auto-brightness using scaled IIO ALS lux."""
import glob
import math
import os
import subprocess
import time

BACKLIGHT_DIR = "/sys/class/backlight/intel_backlight"
MIN_PCT = 10
MAX_PCT = 95
HYSTERESIS_PCT = 4          # Ignore tiny target changes < 4%
MANUAL_PAUSE_SEC = 600      # Pause 10 min after manual user adjustment
POLL_SEC = 2.0
EMA_ALPHA = 0.25            # Low-pass filter to ignore passing shadows


def find_als() -> str | None:
    for d in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
        try:
            with open(os.path.join(d, "name")) as f:
                if f.read().strip() == "als":
                    return d
        except OSError:
            continue
    return None


def read_float(path: str, default: float = 0.0) -> float:
    try:
        with open(path) as f:
            return float(f.read().strip())
    except (OSError, ValueError):
        return default


def read_lux(als_dir: str) -> float | None:
    raw = read_float(os.path.join(als_dir, "in_illuminance_raw"), -1.0)
    if raw < 0:
        return None
    offset = read_float(os.path.join(als_dir, "in_illuminance_offset"), 0.0)
    scale = read_float(os.path.join(als_dir, "in_illuminance_scale"), 0.001)
    return max(0.0, (raw + offset) * scale)


def lux_to_pct(lux: float) -> int:
    # HP ENVY 13-bf0 ALS reports ~0.78-1.06 scaled lux indoors with scale=0.001.
    # Log curve maps: 0.1->12%, 0.8->24%, 2->34%, 10->54%, 50->74%, 200+->95%.
    # Tune scale/offset here if bright daylight readings differ from expectation.
    val = 26.0 + 12.5 * math.log(max(lux, 0.05))
    return int(round(max(MIN_PCT, min(MAX_PCT, val))))


def get_bl_pct(max_bl: float) -> int:
    cur = read_float(os.path.join(BACKLIGHT_DIR, "brightness"), -1.0)
    return int(round(cur * 100.0 / max_bl)) if cur >= 0 and max_bl > 0 else -1


def set_bl_pct(pct: int) -> None:
    subprocess.run(["brightnessctl", "-q", "set", f"{pct}%"], stderr=subprocess.DEVNULL)


def main() -> None:
    als_dir = find_als()
    if not als_dir:
        raise SystemExit("No IIO ALS device found")
    max_bl = read_float(os.path.join(BACKLIGHT_DIR, "max_brightness"), 400.0)
    smooth_lux: float | None = None
    last_written_pct = get_bl_pct(max_bl)
    pause_until = 0.0

    while True:
        cur_pct = get_bl_pct(max_bl)
        if last_written_pct >= 0 and cur_pct >= 0 and abs(cur_pct - last_written_pct) >= 2:
            # User changed brightness via keys / slider / Caelestia
            pause_until = time.monotonic() + MANUAL_PAUSE_SEC
            last_written_pct = cur_pct

        now = time.monotonic()
        if now >= pause_until:
            lux = read_lux(als_dir)
            if lux is not None:
                smooth_lux = lux if smooth_lux is None else (EMA_ALPHA * lux + (1 - EMA_ALPHA) * smooth_lux)
                target = lux_to_pct(smooth_lux)
                if cur_pct >= 0 and abs(target - cur_pct) >= HYSTERESIS_PCT:
                    step = 1 if target > cur_pct else -1
                    for p in range(cur_pct + step, target + step, step):
                        set_bl_pct(p)
                        last_written_pct = p
                        time.sleep(0.03)
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
```

### 3.3 `~/.config/quickshell/caelestia/modules/TouchOverlay.qml`
Add `onExited` + bounded restart `Timer` around `Process { id: touchProc }`:

```qml
    property int restartDelayMs: 1000

    Timer {
        id: restartTimer
        interval: root.restartDelayMs
        repeat: false
        onTriggered: {
            if (!touchProc.running)
                touchProc.running = true;
        }
    }

    Process {
        id: touchProc
        running: true
        command: ["/usr/bin/python3", Quickshell.env("HOME") + "/.config/hypr/scripts/touch_feed.py"]
        onExited: (exitCode, exitStatus) => {
            root.activePoints = [];
            root.restartDelayMs = Math.min(root.restartDelayMs * 2, 10000);
            restartTimer.restart();
        }
        stdout: SplitParser {
            onRead: line => {
                root.restartDelayMs = 1000;
                try {
                    const d = JSON.parse(line);
                    root.activePoints = d.points || [];
                } catch (e) {}
            }
        }
    }
```

### 3.4 `~/.config/hypr/scripts/gcal_feed.py`
Fix 9s blocking + `UTC+7` local-midnight bug:
- Replace sequential loop with `concurrent.futures.ThreadPoolExecutor(max_workers=4)` using `wait_for_connected_seconds=1` (note: `0` blocks indefinitely in `libecal`!).
- Convert bounds to UTC before formatting:
  ```python
  s_str = start.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
  e_str = end.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
  ```
- Also add `subprocess`/timeout safety in `GCal.qml` if needed.

---

## 4. Hyprland & Session Config Cleanup Checklist

1. **`config/tablet_2in1.lua` vs `config/monitors.lua`**:
   - Delete duplicate `hl.monitor({ output = "eDP-1", ... })` from `tablet_2in1.lua`.
   - Keep single `hl.monitor` in `monitors.lua` with `bitdepth = 10` (panel reports `XRGB2101010`, `hdr: yes`, `bt2020: yes`, `vrrCapable: no`, `sdrMinLuminance: 0.2`, `sdrMaxLuminance: 80`; keep `cm = "srgb"` default unless enabling HDR intentionally).
2. **`config/autostart.lua`**:
   - Remove `easyeffects --gapplication-service` (not installed).
   - Remove `xhost +SI:localuser:root` (unnecessary X11 security exposure).
   - Replace `auto_tablet.sh` with `auto_tablet.py` and `auto_brightness.sh` with `auto_brightness.py`.
   - Change `fcitx5 -d` to `fcitx5 -d --replace`.
   - Keep `caelestia shell -d`, `wallpaper-on-unlock.sh` (clean event-driven `dbus-monitor`), and `iio-hyprland` (in `tablet_2in1.lua`).
3. **`config/misc.lua`**:
   - Change `render.non_shader_cm = 0` back to default (`3` — or remove line) to restore Hyprland `0.57.2` shaderless color management.
   - Keep `misc.vrr = 0` (`vrrCapable: no`).
   - Optional: test `render.direct_scanout = 1` (or `2`) for lower video/game power draw on OLED (revert if color mismatch appears in fullscreen).
4. **`config/inputs.lua`**:
   - Optionally add explicit `disable_while_typing = true` and `clickfinger_behavior = true` under `input.touchpad` (and reconsider `accel_profile = "flat"` if touchpad feels sluggish).
   - Add `touchdevice = { output = "eDP-1" }` and `tablet = { output = "eDP-1" }` under `input` so coordinates never stretch across external monitors.
5. **`config/binds.lua`**:
   - Change `SUPER + E` from `thunar` (not installed) to `FILE_MANAGER` (`dolphin`, installed).
   - Change `SUPER + ALT + L` from `hyprlock` (not installed) to `qs -c caelestia ipc call lock lock`.
   - Keep `SUPER + SHIFT + S` -> `~/.config/hypr/scripts/screenshot-freeze.sh` (or `qs -c caelestia ipc call picker openFreezeClip`).
   - Brightness keys (`XF86MonBrightnessUp/Down` -> `brightnessctl set 5%+/-`) are **already present** in `binds.lua`.
6. **`scripts/shortcuts-help.sh`**:
   - Fix `Super + V` (`Clipboard History`, not `Floating`; add `Super + Shift + V` for `Floating`).
   - Fix `Super + Shift + S` to execute `~/.config/hypr/scripts/screenshot-freeze.sh`.
   - Fix `Super + E` (`dolphin`) and `Super + Alt + L` (`qs -c caelestia ipc call lock lock`).
   - Add `Super + T` (Toggle Tablet Mode), `Super + H/J/K/L`, `Super + 1..0`, brightness/media entries.
7. **`config/windowrules.lua`**:
   - Remove dead Noctalia rules: line 52 (`dev.noctalia.Noctalia`) and lines 114–123 (`layer_rule` `noctalia`).
8. **`keybinds.conf`**:
   - Unused legacy file (Hyprland uses `hyprland.lua`). Archive or delete so it does not confuse future edits.
9. **`config/environment.lua` & `~/.config/environment.d/fcitx5.conf` & `fcitx5`**:
   - Good: `GTK_IM_MODULE` is **not** set globally (native Wayland `text-input-v3` with `fcitx5-gtk 5.1.8`). `fcitx5-bamboo 1.0.11`, `fcitx5-qt 5.1.17`, `LIBVA_DRIVER_NAME=iHD` (`/etc/environment`), `QT_QPA_PLATFORM="wayland;xcb"`, `ELECTRON_OZONE_PLATFORM_HINT=auto` (`~/.config/uwsm/env`) are all properly set.
   - Cleanup: remove `GLFW_IM_MODULE=ibus` from `~/.config/environment.d/fcitx5.conf`, and deduplicate `QT_IM_MODULE`/`XMODIFIERS`/`SDL_IM_MODULE` (keep in `environment.d/fcitx5.conf` for UWSM, remove duplicate `hl.env` lines in `environment.lua`).
   - Optional: create `~/.config/gtk-4.0/settings.ini` matching `gtk-3.0` (`gtk-application-prefer-dark-theme=1`, `Bibata-Modern-Ice` size `24`).
10. **OLED Burn-in Protection**:
    - Configure **Caelestia's built-in `IdleMonitors.qml`** (`GlobalConfig.general.idle`: e.g., `lock` at 300s, `dpms off` at 360s, `lockBeforeSleep: true`, `inhibitWhenAudio: true`) instead of installing redundant `hypridle`/`hyprlock`. (Or install `hypridle` if standalone idle/suspend control is preferred.)
    - Keep `shaders/oled_pixel_shift.glsl` **disabled** (screen shaders disable direct scanout and keep the iGPU active on OLED).
    - Caelestia's dark theme (`base = "131317"`) is already OLED-friendly.
11. **`scripts/toggle_tablet.sh`**:
    - Switch `hyprctl keyword "device[...]:enabled" ...` to `hyprctl eval 'hl.config({ device = { ... } })'` for clean Hyprland `0.57` Lua parity (matching `iio-hyprland` and `auto_tablet.py`).
