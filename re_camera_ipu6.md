# Camera (Intel IPU6 `hi556`, `OVTI00AB`, `TXNW3643`) & V4L2/PipeWire Engineering Report

**Target**: HP ENVY x360 2-in-1 Laptop 13-bf0xxx (Board ID `8A28`, Alder Lake-UP4 i5-1230U, IPU6 `8086:465d`)  
**Stack**: kernel `7.3.6-arch1-1-surface`, `libcamera 0.7.2-4.1`, `pipewire 1:1.6.12-1`, `wireplumber 0.5.21-1.1`, `gstreamer 1.28.10-2`, `v4l2-relayd 0.2.0-1`, `v4l2loopback-dkms 0.15.4-2`, Firefox `162.0.1`  
**Scope**: Read-only inspection, non-destructive capture tests, ready-to-deploy configs under [configs/camera/](configs/camera/). No `/etc/` or `~/.config/hypr/` edits performed.

---

## 1. Executive Summary

| Component | Current State | Root Cause | Fix Ready |
|---|---|---|---|
| `hi556` (`INT3537:00`, `/dev/v4l-subdev4`) | **Working** at 30.00 fps via `libcamera` simple SoftISP (Mesa Iris Xe EGL) | Missing `hi556.yaml` & `CameraSensorHelperHi556`; missing kernel `V4L2_CID_CAMERA_ORIENTATION` (`0x009a0922`) / rotation | [hi556.yaml](configs/camera/hi556.yaml) (verified live on `libcamera 0.7.2`) |
| `v4l2loopback` (`/dev/video42`) | Broken for WebRTC: `Dummy video device (0x0000)`, `exclusive_caps=N` | Loaded via `/usr/lib/modules-load.d/v4l2-relayd.conf` with no `/etc/modprobe.d/v4l2loopback.conf` | [v4l2loopback.modprobe.conf](configs/camera/v4l2loopback.modprobe.conf) |
| `v4l2-relayd` | Idle: `v4l2-relayd.service` is `active (exited)` (`ExecStart=/bin/true`) | `/etc/v4l2-relayd.d/` is empty so `v4l2-relayd-generator` creates no `v4l2-relayd@*.service` instances | [v4l2-relayd.conf](configs/camera/v4l2-relayd.conf) |
| `v4l2-relayd` pipeline & systemd sandbox | **Would fail even if started** | (1) Bare `libcamerasrc` cannot output `YUY2` (only `RGBA`/`RGBx`/`BGRA`/`BGRx`); (2) unit sets `LimitNPROC=1` and `DevicePolicy=closed` without `dma_heap`/`udmabuf` | [v4l2-relayd.conf](configs/camera/v4l2-relayd.conf) + [v4l2-relayd-override.conf](configs/camera/v4l2-relayd-override.conf) |
| PipeWire / Firefox (`162.0.1`) | **Ready** for direct `hi556 [libcamera]` | `media.webrtc.camera.allow-pipewire = true`, `pipewire-libcamera` + portals running, IPU6 raw V4L2 nodes disabled in WirePlumber; default video node currently picks dummy `/dev/video42` (priority `1000` vs `hi556` `700`) | Automatically improved once `Virtual Camera` runs; Firefox can use either node |
| `OVTI00AB:00` (IR sensor) | **Unsupported** (no driver bound) | OmniVision `OV01A1B` monochrome IR sensor; kernel `ov01a10` only aliases `OVTI01AB` / `OVTI01A0` | None upstream (Howdy unavailable via MIPI IR) |
| `TXNW3643:01` (IR flood LED) | **Unsupported** (no driver bound) | TI `LM3643` flash driver (`leds-lm3643`) not enabled/present in `7.3.6-arch1-1-surface` (only `leds-lm3642`) | None in current kernel |
| `INT3537_00::privacy_led` | Exposed, writable by `video` group | `root:video 0664`, trigger `[none]`, parent `INT3472:01`; your user is in group `video` (gid `983`) | Working as sysfs LED |
| `intel_ipu6.psys` resume warning | Logged on resume (no `intel_ipu6_psys` module loaded) | Only `intel_ipu6` + `intel_ipu6_isys` + `ipu_bridge` are loaded (mainline SoftISP does not use `psys`) | Informational / kernel PM bug in `intel_ipu6` aux bus |

---

## 2. Empirical Verification & Measurements

### 2.1 `hi556` subdev & `libcamera` capture tests
- `/dev/v4l-subdev4` (`hi556 3-0028`) controls: `exposure` `6..2066` (default `2066`), `vertical_blanking` `124..30823`, `horizontal_blanking` `224` (ro), `analogue_gain` `0..240` (default `0`), `digital_gain` `0..2048` (default `256`), `link_frequency` `437000000`, `pixel_rate` `174800000`. Missing `V4L2_CID_CAMERA_ORIENTATION` (`0x009a0922`) and `V4L2_CID_CAMERA_SENSOR_ROTATION`.
- SoftISP runs on **Mesa Intel(R) Iris(R) Xe Graphics (ADL GT2)** (OpenGL ES 3.2, Mesa 26.3.2-arch3.2) at steady **30.00 fps** (`1280x720` = 3,686,400 bytes/frame; `2584x1944` max = 20,404,224 bytes/frame).
- Input format: `2592x1944-GRBG-10`, stride `5184` (simple pipeline requested `5376`, driver kept `5184`; benign DMA alignment adjustment).
- **Frame analysis (35 frames @ `1280x720`, privacy shutter likely closed / very dark flat target)**:
  - Default (`uncalibrated.yaml`): `SensorBlackLevels=[3072,3072,3072,3072]` (= `48` at 10-bit), `ExposureTime=33282 µs` (max `2066`), `AnalogueGain=23.0` (raw register code — see §2.2), `ColourGains=[1.04, 1.04]`, `CT=7868K`. Frame 0 `luma=16.1` -> Frame 5..34 settled at **`luma=41.0`**, `RGB=(40.8, 41.2, 40.8)`, `std=1.6`, `vbands=[40.8, 40.8, 40.9, 41.6, 41.1]`, `dark=0%`, `sat=0%`.
  - With [hi556.yaml](configs/camera/hi556.yaml) (`LIBCAMERA_IPA_CONFIG_PATH` test, `blackLevel: 4096` = `64` at 10-bit): **`SensorBlackLevels=[4096,4096,4096,4096]`**, zero YAML errors, `ColourGains=[1.52, 1.64]`, `CT=4722K`, `AnalogueGain=25.0`, Frame 9 **`luma=13.9`**, `RGB=(13.0, 14.5, 13.1)` (noise-floor haze reduced from 41 to ~14).
  - **Action needed**: Because `std=1.6` and `ExposureTime` hit max (`33.3 ms`), the shutter/lens appears covered or facing a dark uniform surface. Re-test with the privacy shutter open under room light to verify exposure, color balance, and orientation (0° vs 180°).

### 2.2 `libcamera 0.7.2` SoftISP internals (`ipa_soft_simple.so`)
- Registered algorithms in `ipa_soft_simple.so`: **`BlackLevel`, `Awb`, `Ccm`, `Adjust`, `Agc`** (keys verified from `.rodata` + `/usr/share/libcamera/ipa/simple/uncalibrated.yaml`: `blackLevel`, `ccms`, `ct`, `ccm`; `Adjust` exposes `Gamma=2.2`, `Contrast=1.0`, `Saturation=1.0`).
- `CameraSensorHelperHi556` is **not** compiled into `libcamera 0.7.2` (only `Ov01a10`, `Ov08x40`, `Ov13858`, `Ov2740`, `Gc05a2`, `Hm1246`, `Vd55g1`, `Vd56g3`, etc.). Upstream libcamera patch defines:
  - `blackLevel_ = 4096` (measured `64` at 10-bit),
  - `gain_ = AnalogueGainLinear{ 1, 16, 0, 16 }` (`1 + code / 16`, i.e., `1x..16x` for codes `0..240`),
  - `unitCellSize = { 1120, 1120 }` (1.12 µm).
  - Until Arch ships a newer `libcamera` with `CameraSensorHelperHi556`, SoftISP prints `Failed to create camera sensor helper for hi556` and treats raw register `analogue_gain` codes (`0..240`) literally (e.g., code `23` is actually `2.44x`, not `23x`). [hi556.yaml](configs/camera/hi556.yaml) fixes the black-level warning and `blackLevel=4096`, and removes the `uncalibrated.yaml` fallback warning; CCM stays commented out until ColorChecker calibration.

### 2.3 GStreamer `libcamerasrc` & `v4l2-relayd` behavior
- Supported `libcamerasrc` caps (verified live): **`RGBA`, `RGBx`, `BGRA`, `BGRx`** (default with no capsfilter: `RGBA 2560x1600@30/1`).
- **`libcamerasrc ! video/x-raw,format=YUY2,width=1280,height=720,framerate=30/1`**: **FAILS** (`Internal data stream error` at `gstlibcamerasrc.cpp(903)`).
- **`libcamerasrc ! video/x-raw,width=1280,height=720,framerate=30/1 ! videoconvert ! video/x-raw,format=YUY2,width=1280,height=720,framerate=30/1 ! videoconvert`**: **PASSES** (matches `v4l2-relayd@.service`'s `-i ... -o "appsrc ... ! videoconvert ! v4l2sink"`).
- **On-demand vs 24/7**: Confirmed via `strings /usr/bin/v4l2-relayd` — binary handles `V4L2_EVENT_PRI_CLIENT_USAGE` (`v4l2sink_event_callback`, `Current V4L2 client: %u`, `input-pipeline`, `splash-pipeline`), so `v4l2-relayd` **only opens the physical camera when a client opens `/dev/video42`** (not 24/7).
- **Generator & unit details**:
  - `/usr/lib/systemd/system-generators/v4l2-relayd-generator` reads `/etc/v4l2-relayd.d/*.conf` and symlinks `v4l2-relayd@<name>.service` into `v4l2-relayd.service.wants/`.
  - `/usr/lib/systemd/system/v4l2-relayd@.service` resolves `$DEVICE` by matching `^${CARD_LABEL}$` in `/sys/devices/virtual/video4linux/*/name`, so `CARD_LABEL` must equal `card_label` in `v4l2loopback.conf`.
  - **Sandbox blocker**: upstream `v4l2-relayd@.service` has `LimitNPROC=1` and `DevicePolicy=closed` with `char-drm`, `char-media`, `char-intel-ipu6-psys`, `char-psys`, `char-video4linux`, **omitting `char-dma_heap` and `/dev/udmabuf`**. Drop-in [v4l2-relayd-override.conf](configs/camera/v4l2-relayd-override.conf) sets `LimitNPROC=infinity`, `DeviceAllow=char-dma_heap rw`, and `DeviceAllow=/dev/udmabuf rw`.
  - Existing [expose_hi556_v4l2.sh](scripts/expose_hi556_v4l2.sh) manually streams `libcamerasrc` to `video_nr=42` (`"HP Envy Camera"`), holding the camera open continuously; `v4l2-relayd` supersedes it with on-demand startup.

---

## 3. ACPI / Secondary Camera Hardware & Kernel Findings

- **`INT3537:00`** (`\_SB_.PC00.LNK0`, ACPI status `15`, bus `i2c-3`): SK Hynix `hi556` RGB sensor — **bound & working**.
- **`INT3472:01` / `INT3472:02`** (`DSC0`/`DSC1`, status `15`): discrete PMIC/clock/GPIO bridge; `INT3537_00::privacy_led` hangs off `INT3472:01`.
- **`OVTI00AB:00`** (`\_SB_.PC00.LNK1`, status `15`, bus `i2c-4`, `waiting_for_supplier=0`): **OmniVision `OV01A1B`** monochrome IR sensor (Windows Hello). Kernel `ov01a10.ko.zst` only matches `acpi*:OVTI01AB:*` and `acpi*:OVTI01A0:*`. Intel/mainline focus remains RGB sensors; secondary MIPI IR sensors like `OVTI00AB` remain unsupported on Linux (Howdy cannot use it).
- **`TXNW3643:01`** (`\_SB_.PC00.FLM1`, status `15`, bus `i2c-4`, `waiting_for_supplier=0`): **TI `LM3643`** dual-LED IR flood/flash driver. Kernel `7.3.6-arch1-1-surface` does **not** ship `leds-lm3643` (only `leds-lm3642.ko.zst`). Upstream patches exist for `TXNW3643` ACPI fallback quirks on ThinkPads, but without `OVTI00AB` capture there is no practical consumer yet.
- Inactive unused ACPI placeholders (`status=0`): `OVTI01AS:00` (`LNK2`), `TXNW3643:00`/`02`, `INT3472:00`/`03..0c`.
- **`intel_ipu6.psys.40: Failed to get runtime PM` on resume**: Known IPU6 runtime-PM race during s2idle/resume. Do **not** blacklist `intel_ipu6` if you want the webcam. Note `intel_ipu6_psys` module is not loaded in this mainline SoftISP setup; the warning is benign unless resume hangs. (Earlier journal was rotated on this boot, so no fresh occurrence in current `journalctl -b`.)

---

## 4. Hiding `/dev/video1..32` & App Routing (Firefox vs Chromium/Electron)

- **WirePlumber**: `~/.config/wireplumber/wireplumber.conf.d/50-disable-ipu6-v4l2.conf` already disables `v4l2_device.pci-0000_00_05.0.*`. Confirmed via `wpctl status`: only `Dummy video device (0x0000) [v4l2]` and `hi556 [libcamera]` appear.
- **Direct V4L2 apps** (Chrome, Chromium, Electron/Discord, Zoom, Slack): cannot safely remove or `chmod 000` `/dev/video1..32` because `libcamera` (both `pipewire-libcamera` in user space and `v4l2-relayd`) needs `/dev/video1..32` + `/dev/media0`. With `exclusive_caps=1` and `card_label="Virtual Camera"` on `/dev/video42`, WebRTC apps cleanly pick **`Virtual Camera`** (raw IPU6 ISYS nodes fail V4L2 format negotiation or are skipped).
- **Firefox `162.0.1`**: `media.webrtc.camera.allow-pipewire = true` is **already enabled** in `mg68zrr6.default-release/prefs.js`, `pipewire-libcamera 1.6.12` is installed, and `xdg-desktop-portal` + `xdg-desktop-portal-hyprland` + `xdg-desktop-portal-gtk` are active. Firefox can use **`hi556 [libcamera]` directly via PipeWire** (lower latency, no YUY2 conversion) or **`Virtual Camera`**.

---

## 5. Deployment Checklist (Run with `sudo`)

Configs saved in [configs/camera/](configs/camera/):
- [v4l2loopback.modprobe.conf](configs/camera/v4l2loopback.modprobe.conf) -> `/etc/modprobe.d/v4l2loopback.conf`
- [v4l2loopback.modules-load.conf](configs/camera/v4l2loopback.modules-load.conf) -> `/etc/modules-load.d/v4l2loopback.conf` *(optional; `/usr/lib/modules-load.d/v4l2-relayd.conf` already loads `v4l2loopback`)*
- [v4l2-relayd.conf](configs/camera/v4l2-relayd.conf) -> `/etc/v4l2-relayd.d/default.conf`
- [v4l2-relayd-override.conf](configs/camera/v4l2-relayd-override.conf) -> `/etc/systemd/system/v4l2-relayd@.service.d/override.conf`
- [hi556.yaml](configs/camera/hi556.yaml) -> `/usr/share/libcamera/ipa/simple/hi556.yaml` *(untracked by `pacman`; safe until upstream ships `hi556.yaml`)*

```bash
# 1. Install configs
sudo install -Dm644 ~/hp-8a28-linux/configs/camera/v4l2loopback.modprobe.conf /etc/modprobe.d/v4l2loopback.conf
sudo install -Dm644 ~/hp-8a28-linux/configs/camera/v4l2-relayd.conf /etc/v4l2-relayd.d/default.conf
sudo install -Dm644 ~/hp-8a28-linux/configs/camera/v4l2-relayd-override.conf /etc/systemd/system/v4l2-relayd@.service.d/override.conf
sudo install -Dm644 ~/hp-8a28-linux/configs/camera/hi556.yaml /usr/share/libcamera/ipa/simple/hi556.yaml
# Optional explicit modules-load (already handled by /usr/lib/modules-load.d/v4l2-relayd.conf):
# sudo install -Dm644 ~/hp-8a28-linux/configs/camera/v4l2loopback.modules-load.conf /etc/modules-load.d/v4l2loopback.conf

# 2. Reload v4l2loopback with exclusive_caps=1 and card_label="Virtual Camera"
sudo modprobe -r v4l2loopback && sudo modprobe v4l2loopback

# 3. Trigger v4l2-relayd-generator and start v4l2-relayd@default.service
sudo systemctl daemon-reload
sudo systemctl restart v4l2-relayd.service
# (Or explicitly: sudo systemctl enable --now v4l2-relayd@default.service)

# 4. Verify
v4l2-ctl -d /dev/video42 --all | head -n 20
cat /sys/module/v4l2loopback/parameters/exclusive_caps
systemctl status v4l2-relayd@default.service --no-pager
wpctl status | sed -n '/Video/,/Settings/p'
```

*(Open question for post-deploy check: re-run a quick preview with the privacy shutter **open** under room lighting to confirm orientation, AE brightness with `blackLevel: 4096`, and white balance — plus test that `v4l2-relayd@default.service` starts/stops `libcamerasrc` cleanly when opening/closing a WebRTC camera test page.)*
