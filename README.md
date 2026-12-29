# HP Envy x360 13-bf0xxx (Board `8A28`, `Woodford`) Linux Support & Optimization

Community reverse-engineering documentation, kernel patch references, hardened daemons, and verified configs for running Linux smoothly on the **HP ENVY x360 2-in-1 Laptop 13-bf0xxx**.

## Hardware Profile
- **Model / Board**: HP ENVY x360 2-in-1 Laptop 13-bf0xxx (Board ID `8A28`, codename `Woodford`, BIOS `F.37`)
- **CPU / GPU**: Intel Core i5-1230U (Alder Lake-UP4, `F6_M154`, 2P `0-3` + 8E `4-11`) / Intel Iris Xe (`8086:46aa`, `i915` GuC+HuC, VA-API H.264/HEVC/VP9/AV1)
- **Display**: 2880×1800@60 OLED (`eDP-1`, 10-bit `XRGB2101010`)
- **Audio**: Intel SOF (`sof-audio-pci-intel-tgl`) + Realtek ALC245 (`10ec:0245`, SSID `103c:8a28`) + dual I2C Cirrus Logic CS35L41 (`CSC3551:00`)
- **Camera**: Intel IPU6 (`8086:465d`) + SK Hynix `hi556` (`INT3537:00`) via `libcamera` SoftISP *(IR `OVTI00AB` / `TXNW3643` unsupported upstream)*
- **Touch / Stylus**: Intel Touch Host Controller (`8086:51d0`, `ithc` in-tree on `linux-surface`) + Synaptics `SYNA32CF` touchpad
- **Sensors**: Intel ISH (`iio:device0..5`: `gravity`, `relative_orientation`, `gyro_3d`, `als`, `accel_3d`, `hinge`)

## Reverse-Engineering Reports
- [re_audio_led.md](re_audio_led.md) — `snd-hda-codec-alc269.ko` disassembly (`103c:8a28` → fixup `285`, COEF `0x0b` mask `0x0c`, GPIO 0 active-high, zero-compile `hda_model=103c:8e60` safety proof).
- [re_thermal_power_wmi.md](re_thermal_power_wmi.md) — `hp-wmi.ko` disassembly (`platform_profile` `-EINVAL` bug, `fan*_input=0`, `event_id 0x20001`), thermal/RAPL/C-state/ASPM/`s2idle`/DNS/cmdline audit.
- [re_camera_ipu6.md](re_camera_ipu6.md) — `hi556` capture measurements, `hi556.yaml` SoftISP black-level fix (`4096`), `v4l2-relayd` caps & sandbox traps (`LimitNPROC=1`, `dma_heap`/`udmabuf`), PipeWire/WebRTC routing.
- [re_input_2in1.md](re_input_2in1.md) — `ithc` touch/stylus capabilities, `event25` vs `event17` `SW_TABLET_MODE` conflict, scaled ALS curve, Hyprland/OLED/Caelestia audit.

## Patches & Technical Notes
- [patches/alc269-hp-8a28-mute-leds.patch](patches/alc269-hp-8a28-mute-leds.patch) — Verified Linux 7.3 reference patch for `sound/hda/codecs/realtek/alc269.c` (COEF `0x0b` + GPIO 0 active-high + CS35L41 chain; pending live COEF `0x0b` confirmation).
- [patches/hi556-camera-notes.md](patches/hi556-camera-notes.md) — `hi556.ko` controls/fwnode gap (`0x009a0922`, rotation), `CameraSensorHelperHi556`, `video_nr=42` boot-race fix, `v4l2-relayd` & `privacy_led` notes.
- [patches/hp-wmi-8a28-notes.md](patches/hp-wmi-8a28-notes.md) — `hp-wmi.c` legacy `0x4c` & `hwmon` patch notes, BIOS `F.37` Adaptive Battery Optimizer vs `hp-charge-limit-rs` (`acpi_call`).

## Ready-to-Deploy Configs
- **Camera (`configs/camera/`)**: `v4l2loopback.modprobe.conf` (`video_nr=42`, `exclusive_caps=1`, `"Virtual Camera"`), `v4l2-relayd.conf`, `v4l2-relayd-override.conf`, `hi556.yaml` (verified on `libcamera 0.7.2`).
- **Systemd (`configs/systemd/`)**: `hp-8a28-micmute-led.service` (hardened `CAP_SYS_RAWIO` unit for Mic Mute LED daemon).
- **Thermal (`configs/thermal/`)**: `intel_lpmd_config_F6_M154.xml` (*experimental* Alder Lake-UP4 P-core `0-3` / E-core `4-11` config — measure with `turbostat` before enabling).
- **Desktop (`configs/desktop/`)**: `journald-size.conf`, `bluetooth-main.conf.snippet`, `firefox-vaapi-user.js`.

## Scripts
- [scripts/apply_system_optimizations.sh](scripts/apply_system_optimizations.sh) — Safe, backup-first root installer for all proven system fixes.
- [scripts/mic_mute_led_sync.py](scripts/mic_mute_led_sync.py) — Zero-polling, resume-safe Mic Mute LED daemon (`alsactl monitor` + `logind` `PrepareForSleep` + RMW on ALC245 GPIO 0 `0x01`).
- [scripts/test_spk_mute_coef.sh](scripts/test_spk_mute_coef.sh) — Safe RMW `hda-verb` test for Speaker Mute LED (COEF `0x0b` mask `0x0c` / `0x07` / `0x34`).
- [scripts/check_s2idle_and_power.sh](scripts/check_s2idle_and_power.sh) — Read-only telemetry check (temps, PPD/EPP, RAPL, C-states, LPI/S0ix, ASPM, NVMe APST, Wi-Fi PS, battery health, DNS/Tailscale).
- Earlier research/test helpers: `ec_diff.sh`, `watch_ec.sh`, `watch_ec_diff.sh`, `watch_tablet_hinge.sh`, `hypr_tablet_mode.sh`, `expose_hi556_v4l2.sh`, `test_charge_limit.sh`, `test_hda_led.sh`, `test_hda_coef_led.sh` *(superseded by `test_spk_mute_coef.sh`)*, `test_hda_vref_led.sh`, `test_kbd_backlight.sh`, `toggle_kbd_backlight.sh`.

## Quick Start
```bash
# 1. Apply proven root-level optimizations (with backup under /var/backups/hp-8a28-opt-*)
#    Includes Camera (video42 + hi556.yaml), native Speaker+Mic Mute LEDs (hda_model=103c:8be5),
#    Tailscale/systemd-resolved DNS, journald cap, disable no-op intel_lpmd, runtime ASPM powersave.
sudo bash scripts/apply_system_optimizations.sh

# 2. Check power, thermal, and S0ix sleep residency
sudo bash scripts/check_s2idle_and_power.sh
```

## Key Hardware Discoveries
- **Mic Mute LED (F8)**: **CONFIRMED** on **ALC245 `GPIO 2` (`0x04`), active-low (`micmute_led_polarity = 1`)** (`0x04` = OFF, `0x00`/`0x01`/`0x02` = ON) — earlier README mistakenly said GPIO 0 active-high.
- **Speaker Mute LED (F6)**: **CONFIRMED** working via **COEF `0x0b` mask `0x0c`** (`0x08`/`0x04`).
- **One-line zero-compile fix (both LEDs + dual CS35L41 amps)**: `options snd_sof_intel_hda_generic hda_model=103c:8be5` (reuses upstream fixup `360` `ALC245_FIXUP_CS35L41_MUTE_MICMUTE` → `285` `cs35l41_fixup_i2c_two`; exposes native `hda::mute` and `hda::micmute`).
- **S0ix Sleep (`s2idle`)**: Achieves **~99.997%** hardware low-power idle residency (`522.02s / 522.04s`) — keep `[s2idle]`, do **not** force `deep`.
- **Keyboard Backlight**: EC0 `0xA1` acts as an enable/gate bit (`0x00`/`0x01`) only when Fn backlight mode is already enabled.
- **Tablet Mode / Hinge**: **CONFIRMED** — Intel ISH `hinge` (`iio:device5`) reports live **0°–360° angles at 10 Hz** via IIO buffered mode (`buffer/enable=1`, 12 bytes/sample LE `u16`: `hinge`, `screen`, `keyboard`; tested live `97° → 264° → 170°`). Sysfs `in_angl*_raw` returns `0` only because ISH requires the buffer enabled. EC0 also exposes `KBLS` (`0x26` bit 0), `TABM` (`0x26` bit 3), `ONTB` (`0x28` bit 1).
- **Camera Privacy LED**: `INT3537_00::privacy_led` exposed in `/sys/class/leds/` (`root:video 0664`, software indicator).
- **EC0 Fan & Thermal (`dsdt.dsl` shared HP template)**:
  - **Working / real on `8A28`**: `FRPM [0x11]` (fan RPM `×100`), `FNMX [0x12]` (`0x34` ≈ `5,200 RPM`), `WPBS [0x21]`, `BCLR/BMNC/BCLC [0x2A]` (`SBCO`/`GBCO` battery control), `KBLS/TABM/PMOD [0x26]`, `INBG/ONTB [0x28]`, `TMOD [0x29]`.
  - **Unpopulated / locked on `8A28`**: `CPTV..HDTV [0x16..0x1B]` read `0xFF`; `FWPM [0x14]` ignores manual writes (`0x64`, `0x34`, `0x00`) — keep at `0xFF` (AUTO). `0x20008` (`GC11`/`GC27`) gaming WMI fan commands are stubs.
