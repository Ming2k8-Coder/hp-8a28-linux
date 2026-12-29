# HP ENVY x360 13-bf0xxx (`8A28`) — Thermal, Power, Sleep & `hp-wmi` Reverse-Engineering Report

- **Hardware**: HP ENVY x360 2-in-1 Laptop 13-bf0xxx · Board `8A28` · `chassis_type=31` (Convertible)
- **CPU**: 12th Gen Intel Core i5-1230U (Alder Lake-UP4, `Family 6, Model 154, Stepping 4`, microcode `0x43b`, 2P+8E / 12 threads, 400–4400 MHz, 9 W base / 29 W turbo)
- **Firmware / OS**: BIOS `F.37` (`10/28/2026`, latest per `fwupdmgr`) · Kernel `7.3.6-arch1-1-surface` · Dual-boot Windows 11 (`nvme0n1p3`)
- **Scope**: Read-only system audit and disassembly of `hp-wmi.ko.zst`. No `sudo` commands were run and no files under `/etc/` or `~/.config/hypr/` were modified.

---

## Executive Summary

1. **`platform_profile: Failed to get profile for handler hp-wmi` (`-EINVAL`)**: Board `8A28` is absent from all `hp-wmi` DMI/board tables. During probe, `hp-wmi` falls through to the legacy `0x4c` WMI thermal-profile path, which only rejects **negative** return values (`js`). Because `8A28` responds without a negative error, `hp-wmi` wrongly registers `platform_profile` with `cool quiet balanced performance`. When read, `hp_wmi_platform_profile_get()` rejects any firmware value outside `{0, 1, 2, 3}` (or any positive WMI error) with **`-EINVAL` (`-22`)**.
2. **Stuck `* performance` & high idle temps**: `/var/lib/power-profiles-daemon/state.ini` persists `Profile=performance`, forcing `energy_performance_preference=performance` across all 12 CPU policies even though `scaling_governor=powersave`. (The earlier 94 °C spike was primarily `touch_feed.py`; it is no longer running, and idle CPU temperature dropped to ~50–64 °C, spiking briefly to 78–83 °C during active Python workloads.)
3. **`fan1_input=0`, `fan2_input=0`, `pwm1_enable=2`**: `hp-wmi` unconditionally registers the `"hp"` hwmon device even when `active_board_params == NULL`. For non-Omen/Victus boards it queries gaming WMI command `0x20008 / 0x11` (`HPWMI_FAN_SPEED_GET_QUERY`). `8A28` returns success with zeros/short buffer, so both fans read `0` even when spinning. `pwm1_enable=2` is a driver-cached default (`data->pwm_mode = 2`).
4. **`hp_wmi: Unknown event_id - 131073 - 0x0` (`0x20001`)**: `0x20001` is not in `hp_wmi_notify()`'s handled switch or ignored bitmask (`0x81bf80`). It fires ~6 s after boot and ~10 s after `s2idle` resume. Community/HP firmware evidence identifies `0x20001` as an EC power-source / USB-C PD notification — benign/cosmetic on Linux.
5. **Major power/config findings**:
   - `intel_lpmd` is active, **but ships no `F6_M154` (Alder Lake) config** and runs with `<Mode>-1</Mode>` and all `*Def` = `-1` (no-op).
   - `pcie_aspm` policy is `[default]` instead of `powersave` / `powersupersave`.
   - `tailscale` MagicDNS warning is caused by `/etc/resolv.conf` being a regular NetworkManager-generated file instead of a symlink to `/run/systemd/resolve/stub-resolv.conf` (even though `dns=systemd-resolved` is already configured in `/usr/lib/NetworkManager/conf.d/dns.conf`).
   - `/etc/kernel/cmdline` itself duplicates `splash rw rootflags=subvol=/@ root=UUID=...`.
   - `/etc/sysctl.d/99-swappiness.conf` (`10`) is shadowed by `/usr/lib/udev/rules.d/30-zram.rules` (`150`, actually optimal for `zram`).

---

## 1. `hp-wmi.ko` Disassembly Findings (`7.3.6-arch1-1-surface`)

Extracted from `/lib/modules/7.3.6-arch1-1-surface/kernel/drivers/platform/x86/hp/hp-wmi.ko.zst` (112,616 B) to scratch directory and disassembled via `objdump -d -r` / `readelf`.

### 1.1 Global State & Board-Table Membership on `8A28`

| Symbol | `.bss`/`.rodata` Offset | State on `8A28` | Evidence |
| --- | --- | --- | --- |
| `hp_wmi_feature_boards` | `.init.rodata` | No match | `strings` confirms neither `8A28`, `ENVY`, `Spectre`, nor `Pavilion` exists anywhere in `hp-wmi.ko`. |
| `is_victus_s_board` | `.bss+0xe8` (reloc `+0xe3`) | `0` (`false`) | Only set to `1` at `.init.text+0x53c` after `dmi_first_match(hp_wmi_feature_boards)` succeeds. |
| `active_board_params` | `.bss+0xf0` (reloc `+0xec`) | `NULL` | Only populated when `dmi_first_match(hp_wmi_feature_boards)` matches. |
| `omen_thermal_profile_boards` | `.rodata+0x1740` (57 entries) | No match | Contains gaming boards (`84DA`..`8E41`, including `8A15`, `8A17`, `8A42`, `8A43`, `8BAD`, `8C58`, `8E41`, `8607`..`874A`). No `8A28`. |
| `victus_thermal_profile_boards` | `.rodata+0x16c0` (2 entries) | No match | Only `88F8`, `8A25`. |
| `omen_timed_thermal_profile_boards` | `.rodata+0x16e0` (4 entries) | No match | Only `8A15`, `8A17`, `8A42`, `8BAD`. |
| `omen_thermal_profile_force_v0_boards` | `.rodata+0x1700` (6 entries) | No match | Only `8607`, `8746`, `8747`, `8748`, `8749`, `874A`. |
| `tablet_chassis_types` | `.rodata+0x1580` (3 entries) | **Match (`"31"`)** | Contains `"30"`, `"31"`, `"32"`. Matches `8A28` `chassis_type=31`. |
| `zero_insize_support` | `.bss+0x90` (reloc `+0x8b`/`+0x8c`) | `0` or `1` | `.init.text+0x303..0x32d` probes `HPWMI_HARDWARE_QUERY (0x4)` (`insize=4, outsize=4`); sets `1` if firmware returns `0x5`. Controls `insize = (!zero_insize_support) << 2`. |

> Note: `is_omen_thermal_profile()` (`.text+0x130`) calls `dmi_get_system_info(0xe)` (`DMI_BOARD_NAME`) and `match_string(omen_thermal_profile_boards, 0x39, board)`. `is_victus_thermal_profile()` (`.text+0x180`) does the same with `victus_thermal_profile_boards` (len `0x2`). Both return `0` on `8A28`.

### 1.2 Why `platform_profile: Failed to get profile for handler hp-wmi` Occurs

Trace of the registration and read failure:

1. **Registration bug in `hp_wmi_bios_setup()` (inlined `thermal_profile_setup`, `.init.text+0x9fe..0xb33`)**:
   - `is_omen_thermal_profile()` → `0`, `is_victus_thermal_profile()` → `0`, `is_victus_s_board` → `0`.
   - Falls through to the generic legacy consumer path at `.init.text+0xad9`:
     ```text
     ad9: mov $0x4c, %edi          ; HPWMI_THERMAL_PROFILE_QUERY (0x4c)
     ade: call hp_wmi_read_int     ; returns tp if ret==0, -EINVAL if ret>0, ret if ret<0
     ae3: test %eax, %eax
     ae5: js   0xb38               ; ONLY skips registration if negative!
     ...
     af9: mov $0x4c, %edi          ; writes that exact value back (HPWMI_WRITE = 2, insize = 4, outsize = 0)
     b02: call hp_wmi_perform_query
     b07: test %eax, %eax
     b09: jne  0xb38
     b0b: mov $hp_wmi_platform_profile_ops, %rcx   ; .rodata+0x1480
     b1f: call devm_platform_profile_register
     ```
   - `hp_wmi_read_int(0x4c)` (`.text+0x560`) returns the firmware's raw 32-bit `tp` integer whenever WMI status is `0`, even if `tp > 3`! The probe **never validates that `tp` is in `{0, 1, 2, 3}`**, and writes it straight back unchanged. Because both calls returned `0` (non-negative), `hp-wmi` registered `hp_wmi_platform_profile_ops` (`probe=0x1720`, `get=0x20b0`, `set=0x12b0`).

2. **`choices` populated unconditionally in `hp_wmi_platform_profile_probe()` (`.text+0x1720..0x17a8`)**:
   - Fails Omen check, fails Victus check, `is_victus_s_board == 0`, so hits `.text+0x17a4`:
     - `lock orb $0x04, (%rbx)` → `quiet` (bit 2)
     - `lock orb $0x02, (%rbx)` → `cool` (bit 1)
     - `lock orb $0x08, (%rbx)` → `balanced` (bit 3)
     - `lock orb $0x20, (%rbx)` → `performance` (bit 5)
   - Matches live sysfs: `/sys/class/platform-profile/platform-profile-0/choices` = `cool quiet balanced performance`.

3. **Read returns `-EINVAL` in `hp_wmi_platform_profile_get()` (`.text+0x20b0..0x215c`)**:
   - Executes `hp_wmi_perform_query(0x4c, HPWMI_READ=1, &tp, (!zero_insize_support)<<2, 4)`.
   - On `ret == 0`:
     - `tp < 0` → returns `tp` (`js 0x2152`)
     - `tp == 0` → `*profile = 5` (`performance`)
     - `tp == 1` → `*profile = 3` (`balanced`)
     - `tp == 2` → `*profile = 1` (`cool`)
     - `tp == 3` → `*profile = 2` (`quiet`)
     - **Any `tp > 3` → jumps to `0x212e: mov $0xffffffea, %eax` (`-EINVAL`, `-22`).**
   - On `ret > 0` (positive HP WMI BIOS error code) → also jumps to `0x212e` (`-EINVAL`).
   - On `ret < 0` → returns `ret`.
   - Live result: `cat /sys/class/platform-profile/platform-profile-0/profile` fails with `Invalid argument` and logs `platform_profile: Failed to get profile for handler hp-wmi` (observed at boot `04:59:19`/`04:59:21` and on every query at `09:49:56`, `09:51:20`, `09:53:21`).

4. **Write path (`hp_wmi_platform_profile_set()`, `.text+0x12b0..0x1336`)**:
   - Maps `cool(1)→2`, `quiet(2)→3`, `balanced(3)→1`, `performance(5)→0`, anything else → `-EOPNOTSUPP (-95)`.
   - Calls `hp_wmi_perform_query(0x4c, HPWMI_WRITE=2, &tp, 4, 0)`.

**Should `hp-wmi` even register `platform_profile` on `8A28`?**
- **No — not via the unvalidated legacy `0x4c` fallback**, unless DSDT inspection proves `0x4c` actually maps to valid `{0,1,2,3}` thermal modes (unlikely given the `-EINVAL` read failure; most likely `8A28`'s `0x4c` returns a value `> 3` or changes to a positive error code post-init).
- On HP ENVY x360 13-bf0xxx (Alder Lake), **actual thermal & power management runs through Intel DTT/IPF + ACPI + EC**:
  - `INTC1041:00` (`int3400 thermal`, `data_vault` 2,374 B, `odvp0..11`, `current_uuid=42A441D6-AE6A-462b-A84B-4A8CE79027D3`)
  - `INTC1046:00..02` (`int3403 thermal`: `SEN2`, `SEN3`, `SEN4`)
  - `0000:00:04.0` (`proc_thermal_pci`, Alder Lake IPF Processor Participant) exposing `power_limits`, `tcc_offset_degree_celsius=5`, and `workload_request/workload_type`
  - `thermald --adaptive` (actively owns all 10 thermal zones with `policy=user_space`)
  - Per [README.md](README.md), `ssdt.dsl`/`dsdt.dsl` also expose `IETM.ODVX`, `EC0[0x29]` bits 0..2 (`TMOD`), and `EC0[0x26]` bits 5..7 (`PMOD`). *(No `.dsl` dump was present in `~` during this audit, so `0x4c`'s AML handler remains unverified — see Section 4.)*

### 1.3 Why `hwmon9: hp` Reports `fan1_input=0`, `fan2_input=0`, `pwm1_enable=2`

- **`hp_wmi_bios_setup()` (`.init.text+0x8f9..0x9f4`)** unconditionally registers `devm_hwmon_device_register_with_info(..., "hp", ...)` even when `active_board_params == NULL`.
- **`hp_wmi_setup_fan_settings()` (`.text+0x34c0`)** writes `data->pwm_mode = 2` (`0x1a(%rbx)`) unconditionally at `0x34ea`, sees `active_board_params == NULL` at `0x34f7`, and returns `0`.
- **`hp_wmi_hwmon_is_visible()` (`.text+0x2460`)**:
  - `pwm1_enable` (`type=9, attr=1`): unconditionally returns `0644` (`0x1a4`). (`pwm1`, `attr=0`, stays hidden because `active_board_params == NULL`.)
  - `fan1_input` / `fan2_input` (`type=8`, `channel=0,1`): falls through to `0x2507` and calls `hp_wmi_perform_query(0x11 /* HPWMI_FAN_SPEED_GET_QUERY */, 0x20008 /* HPWMI_GM */, &ch, 1, 4)`. Because both files are visible (`0444`), **`8A28` returned `0` (no WMI error) for both channels**.
- **`hp_wmi_hwmon_read()` (`.text+0x2570`)**:
  - `fan*_input` (`0x269e..0x26e3`): sends the same `0x20008 / 0x11` query (`insize=1, outsize=4`) and decodes big-endian `u16` from response bytes `[2..3]` (`movzwl 0xe(%rsp), %eax; rol $8, %ax`). `hp_wmi_perform_query()` zero-pads any short firmware response (`.text+0x32e..0x44a`). Because `8A28` is a consumer Envy (not Omen/Victus), the firmware returns zeros or `< 4` bytes → **`0` RPM on both `fan1_input` and `fan2_input`**. This does **not** mean the fan is stopped.
  - `pwm1_enable` (`0x26e8..0x2718`): simply returns the software-cached byte `data->pwm_mode` (`2`).
- **`hp_wmi_hwmon_write()` / `hp_wmi_apply_fan_settings()` (`.text+0x2760`, `.text+0x2180`)**:
  - Writing `pwm1_enable=1` (manual) fails with `-EOPNOTSUPP (-95)`.
  - Writing `0` (max) or `2` (auto) sends gaming command `0x20008 / 0x27` — do not rely on this on an Envy x360.

### 1.4 Why `hp_wmi: Unknown event_id - 131073 - 0x0` (`0x20001`) Occurs

- **`hp_wmi_notify()` (`.text+0x2f20..0x341b`)** validates `type == ACPI_TYPE_BUFFER (3)` and size `8` or `16`, extracts `(event_id, event_data)`, and only handles:
  - `0x01`: Dock (`SW_DOCK` via `0x04`) and Tablet (`SW_TABLET_MODE` via `hp_wmi_get_tablet_mode()`)
  - `0x02`, `0x03`: silently ignored
  - `0x04`: Hotkey (`0x0c` query + `sparse_keymap_report_event`)
  - `0x05`: Wireless/rfkill refresh
  - `0x07..0x0d`, `0x0f`, `0x10`, `0x17` (bitmask `0x81bf80` at `.text+0x321d`): silently ignored
  - `0x1a`: Camera shutter (`SW_CAMERA_LENS_COVER`, `0xfe`/`0xff`)
  - `0x1b`: `platform_profile_cycle()`
  - `0x1d`: Hotkey/thermal event (`0x0c` query; if `event_data == 0`, logs 3-cell battery throttle message)
  - `0x21`: silently ignored
- Any other `event_id` jumps to `hp_wmi_notify.cold+0x56` (`0x3700`, printk at `0x370f`) and prints `hp_wmi: Unknown event_id - %d - 0x%x\n` (`KERN_INFO`).
- `131073` = **`0x20001`**, logged twice this boot: `04:59:25` (~6 s after boot) and `07:51:22` (~10 s after `s2idle` resume).
- **Meaning**: External HP Linux/firmware reports identify `0x20001` as an EC power-source / USB-C Power Delivery notification (often fired on boot, resume, or PD renegotiation/hard reset). *(Not yet DSDT-verified on `8A28`, but completely benign unless paired with USB-C charging drops.)*

### 1.5 `hp_wmi_get_tablet_mode()` (`.text+0xa10..0xab3`)

- Checks `DMI_CHASSIS_TYPE (0x13)` against `tablet_chassis_types` (`"30"`, `"31"`, `"32"`). `8A28` is `"31"` → **passes**.
- Calls `hp_wmi_perform_query(0x40 /* HPWMI_SYSTEM_DEVICE_MODE */, 1, &buf, insize, 4)`.
- Returns `(buf[0] == 0x06)` on `ret >= 0`, else negative error.
- Live sysfs: `/sys/devices/platform/hp-wmi/tablet` returns `0` cleanly (no error). Whether it actually flips to `1` when folded past 180° should be tested physically against the known working sensors (`iio:device5: hinge` and `EC0[0x26]` bit 3 `TABM` noted in [README.md](README.md)).

---

## 2. Current Power, Thermal, Sleep & System Audit

| Subsystem | Observed State | Assessment |
| --- | --- | --- |
| **CPU / Temp** | i5-1230U (`F6_M154_S4`, ucode `0x43b`). Package temp 50–64 °C idle (78–83 °C during transient `python3` burst; `touch_feed.py` no longer running). | Healthy baseline once EPP is fixed. |
| **PPD / `intel_pstate` / EPP** | `power-profiles-daemon 0.30-3` active; `state.ini` has `Profile=performance`, `battery_aware=true`. `intel_pstate=active`, `scaling_governor=powersave`, **`energy_performance_preference=performance` on all 12 policies**, `hwp_dynamic_boost=0`, `no_turbo=0`, `min_perf_pct=10`, `max_perf_pct=100`. | **Fix #1**: Switch away from `performance`! |
| **RAPL / Intel DTT** | `intel-rapl:0`: PL1=25 W (`tau=28 s`), PL2=29 W (`tau=2.44 ms`), peak=123 W. `intel-rapl-mmio:0`: PL1=23 W (`tau=976 us`), PL2=29 W. `0000:00:04.0` (`proc_thermal_pci`): `power_limit_0_max_uw=9 W` (base TDP), `power_limit_1_max_uw=29 W`, `tcc_offset=5 °C`, `workload_type=none`. | Firmware/DTT permits high PL1 (23–25 W) vs 9 W nominal; `thermald` manages limits. |
| **`thermald`** | `2:2.5.13-1.1`, active with `--systemd --dbus-enable --adaptive`. `DataVaultFromFileSystem=1`. All 10 `thermal_zone*` show `policy=user_space`. Trips: `TCPU` 103–110 °C, `SEN2`/`SEN4` 40–80 °C, `SEN3` 65–80 °C, `acpitz` 40–105 °C. | Working properly. |
| **`intel_lpmd`** | `0.1.1-11`, enabled & active. **No `F6_M154` XML exists in `/etc/intel_lpmd/`** (only `F6_M170..M213`, `F18_M1`). Default `intel_lpmd_config.xml` has `<Mode>-1</Mode>`, `<PerformanceDef>-1</PerformanceDef>`, `<BalancedDef>-1</BalancedDef>`, `<PowersaverDef>-1</PowersaverDef>`, `<HfiLpmEnable>0</HfiLpmEnable>`. `intel_lpmd_focus_helper.desktop` has `OnlyShowIn=KDE;`. | **Currently a no-op** on Alder Lake + Hyprland. |
| **`scx_loader` / `ananicy-cpp`** | Both enabled & active. `scx_loader` has no `default_sched` configured (idle D-Bus daemon). `ananicy-cpp` uses `cachyos-ananicy-rules`. | Low overhead; harmless. |
| **C-states (`cpuidle`)** | `intel_idle` / `menu`. `POLL`, `C1E`, `C6`, `C8`, `C10` all enabled. `C10` usage = 8.66M; `low_power_idle_system_residency_us` = 522 s. | Good baseline. |
| **PCIe ASPM** | `[default] performance powersave powersupersave` | **Opportunity**: Test `powersave` (or `powersupersave`). |
| **NVMe / APST / I/O** | Micron 3400 512 GB (`MTFDKBA512TFH-1BC1AABHA`, fw `HPS0043`). `default_ps_max_latency_us=100000` (100 ms APST active). `queue/scheduler=[none]`, `read_ahead_kb=128`. `01:00.0` `power/control=on`. | Already well tuned (APST active, `none` scheduler). |
| **`i915` / `xe`** | `i915` drives `card1-eDP-1` (`2880x1800`). Logs confirm `GuC 70.49.5` (submission, SLPC, RC enabled) & `HuC 7.9.3` (authenticated). All tuning params at default (`-1` auto). `xe` module loaded with refcount `0`. | Good; `xe` is unused (do not force `xe` on ADL without testing). |
| **Wi-Fi (`iwlwifi`/`iwlmvm`)** | `iw dev wlan0 get power_save` → **`on`**. `iwlmvm.power_scheme=2` (balanced), `uapsd_disable=3`, `bt_coex_active=Y`. (`iwlwifi.power_save=N` is legacy/non-MVM param.) | Already good on `iwlmvm`. |
| **Audio PM** | `snd_hda_intel`: `power_save=10`, `power_save_controller=Y`. `/etc/modprobe.d/alsa-hp-led.conf` sets `model=hp-gpio-led`. | Already good. |
| **PCI Runtime PM** | Most idle devices (`00:05.0`, `00:07.x`, `00:08.0`, `00:10.0`, `00:14.2`, `00:15.x`, `00:16.0`, `00:19.x`, `00:1c.0`, `00:1e.0`, `00:1f.4`, `7c:00.0` SD reader) are `auto / suspended`. Active `on` devices: host bridge `00:00.0`, PMT `00:0a.0`, `ithc` `00:10.6`, ISH `00:12.0`, LPC `00:1f.0`, NVMe `01:00.0`. | Good (`00:10.6`/`00:12.0` stay on for touch/sensors). |
| **USB Autosuspend** | `usbcore.autosuspend=2`. Hubs (`05e3:*`) are `auto`. Peripherals `0b95:1790` AX88179B, `2b89:0043` UGREEN Receiver, `04d9:1603` USB Keyboard are `on`. | Expected for external dock/input; `auto` on `0b95:1790` optional if unused. |
| **Sleep (`mem_sleep`)** | `[s2idle] deep`. Wakeup enabled: `PEG0`, `XHCI`, `RP06`, `TXHC`, `TDM0`, `TRP0`, `TRP1`, `AWAC`, `PWRB`. 1 suspend/resume cycle logged (`07:42:26` → `07:51:12`). | Alder Lake-U is silicon-designed for `s2idle` / S0ix. Check `slp_s0_residency_usec` with `sudo` before touching `deep`. |
| **Battery / Charge Limit** | `BAT1` (`PABAS0241231`): `54.60 Wh / 66.52 Wh` (**82.1% health**), `cycle_count=0` (unreported), no `charge_control_end_threshold`. `acpi_call-dkms` is already installed. | [test_charge_limit.sh](scripts/test_charge_limit.sh) toggles `EC0[0x2A]` bit 7 (`BCLC=0x80`) — must be tested **while discharging < 95% on AC**, not at 100% `Full`. |
| **Btrfs / Swap / Sysctl** | `nvme0n1p6` btrfs: `rw,noatime,compress=zstd:1,ssd,discard=async,space_cache=v2`. `fstrim.timer` enabled (harmless/redundant alongside `discard=async`). `zram0` = 15.3 GiB (`zstd`, prio 100, ~4.7:1 ratio). Effective sysctls: `vm.swappiness=150`, `vm.dirty_writeback_centisecs=500`, `vm.vfs_cache_pressure=50`, `kernel.nmi_watchdog=0`. | **Config mismatch**: `/etc/sysctl.d/99-swappiness.conf` (`10`) is overwritten by `/usr/lib/udev/rules.d/30-zram.rules` (`150`). `150` is actually ideal for `zram`; remove the misleading `99-swappiness.conf`. |
| **DNS / Tailscale** | `/usr/lib/NetworkManager/conf.d/dns.conf` has `dns=systemd-resolved`, `systemd-resolved` is active, **but `/etc/resolv.conf` is a regular file** (`# Generated by NetworkManager`, `resolv.conf mode: foreign`). | **Fix**: Replace with symlink to `/run/systemd/resolve/stub-resolv.conf`. |
| **Kernel Cmdline** | `/etc/kernel/cmdline` contains duplicate `splash rw rootflags=subvol=/@ root=UUID=...`; `/proc/cmdline` also appends duplicate `nowatchdog quiet splash`. (`/boot` unreadable non-root.) | Cosmetic/messy; clean up `/etc/kernel/cmdline` + bootloader config. |
| **Kernels / `ithc`** | `linux-surface 7.3.6.arch1-1` (has `ithc.ko.zst`); `linux-cachyos 7.3.9-1` & `6.18.67-1-cachyos-lts` (no `ithc`, only DKMS `acpi_call` + `v4l2loopback`). `paru` is installed. | Stay on `linux-surface` for built-in `ithc`, or install AUR `ithc-dkms` if switching to `linux-cachyos`. |
| **Other Errors** | `systemctl --failed`: **0 failed units**. `journalctl -b -p err` (excl. `ec0/io` sudo spam): `hp-wmi` `platform_profile` (×6), `auxiliary intel_ipu6.psys.40: Failed to get runtime PM` (post-resume), `dbus-broker-launch` duplicate `org.kde.FileManager1`, `bluetoothd` HFP `ENOTCONN` on disconnect, `wpa_supplicant` multicast RX unsupported, `qs` PAM `no default config other`. | No critical system failures; IPU6 post-resume runtime PM error may hurt `s2idle` power if `psys` stays awake. |
| **Extra Enabled Services** | `waydroid-container`, `cups`, `sshd`, `bluetooth`, `bolt`, `iio-sensor-proxy`. | Consider disabling `waydroid-container` / `cups` if unused to cut wakeups/RAM. |

---

## 3. Windows-Parity Power, Thermal & Sleep Optimization Plan

### Tier A — Safe / Low-Risk (Apply First)

1. **Unstick `power-profiles-daemon` from `performance` (biggest immediate thermal/power win)**
   ```bash
   powerprofilesctl set balanced     # or: powerprofilesctl set power-saver on battery
   # Verify EPP changed from "performance":
   cat /sys/devices/system/cpu/cpufreq/policy*/energy_performance_preference | sort | uniq -c
   ```
   *(If `hp-wmi`'s broken `platform_profile` causes PPD to fail switching, mask only the `platform_profile` driver inside PPD via drop-in `systemctl edit power-profiles-daemon` — verify first with `--block-action` or `ExecStart=/usr/lib/power-profiles-daemon --block-action=platform_profile`? Check `power-profiles-daemon --help` first; note `0.30` supports `--block-action` for actions, whereas disabling `hp-wmi`'s platform_profile cleanly requires a kernel quirk/patch, or switching to `power-saver`/`balanced` which still updates `intel_pstate` EPP even if `platform_profile` errors.)*

2. **Fix `NetworkManager` + `systemd-resolved` + Tailscale MagicDNS**
   ```bash
   sudo ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
   sudo systemctl restart systemd-resolved NetworkManager tailscaled
   tailscale status   # MagicDNS health check warning should disappear
   resolvectl status | head -n 10   # should show "resolv.conf mode: stub"
   ```

3. **Remove misleading `/etc/sysctl.d/99-swappiness.conf` (`10`)**
   Effective value is already `150` from `/usr/lib/udev/rules.d/30-zram.rules` (ideal for 15.3 GiB `zram` + `zstd`). Removing the conflicting file keeps config honest:
   ```bash
   sudo rm /etc/sysctl.d/99-swappiness.conf
   ```

4. **Stop wasting a daemon on no-op `intel_lpmd` (until an Alder Lake config is tested)**
   Since `/etc/intel_lpmd/` has no `F6_M154` profile and `<Mode>-1</Mode>` disables cpuset steering:
   ```bash
   sudo systemctl disable --now intel_lpmd.service
   ```
   *(Alternatively, see Tier B #2 if you explicitly want to test custom Alder Lake E-core pinning.)*

5. **Disable unused always-on daemons (only if not needed)**
   ```bash
   # Review each before running:
   sudo systemctl disable --now waydroid-container.service   # if Waydroid isn't used every boot
   sudo systemctl disable --now cups.service                 # if no local printer
   ```

6. **Clean up duplicate kernel cmdline**
   Edit `/etc/kernel/cmdline` so it contains only one copy:
   ```text
   quiet nowatchdog splash rw rootflags=subvol=/@ root=UUID=<ROOT_UUID>
   ```
   Inspect `/boot` (`sudo ls -la /boot` — likely Limine `limine.conf` or `systemd-boot`) and remove duplicate `nowatchdog quiet splash` tokens if present there too, then regenerate boot config if required.

7. **Optional: PCIe ASPM `powersave`**
   Start with runtime testing before making persistent via kernel cmdline:
   ```bash
   echo powersave | sudo tee /sys/module/pcie_aspm/parameters/policy
   ```
   If Wi-Fi, NVMe, and TB4 remain stable across suspend/resume, add `pcie_aspm.policy=powersave` to cmdline (or wait to test `powersupersave` in Tier B).

8. **Battery charge limit (safest order)**
   - First reboot into **BIOS `F.37`** and check for **Battery Care Function / Adaptive Battery Optimizer** (80% cap natively in firmware).
   - If absent, check `hp-charge-limit-rs` (uses `acpi_call-dkms`, which is already installed!) before manually poking raw EC bytes.

---

### Tier B — Moderate / Measure & Test Before Persisting

1. **Test `s2idle` S0ix residency (keep `s2idle`, do NOT force `deep` blindly)**
   Run a 5–10 minute suspend test and check `pmc_core`:
   ```bash
   sudo cat /sys/kernel/debug/pmc_core/slp_s0_residency_usec
   sudo cat /sys/kernel/debug/pmc_core/substate_residencies   # confirms S0i2.x/S0i3.x blockers
   sudo rtcwake -m mem -s 600
   sudo cat /sys/kernel/debug/pmc_core/slp_s0_residency_usec
   ```
   - On i5-1230U, `s2idle` is the silicon-supported mode. If `slp_s0_residency_usec` does not advance (~500M+ µs over 600 s), inspect `substate_status_registers` and note the post-resume error `auxiliary intel_ipu6.psys.40: Failed to get runtime PM` — **IPU6 `psys` may block PC10/S0ix** (test blacklisting `intel_ipu6_psys` only if camera isn't needed).
   - Also check `cat /sys/power/suspend_stats/*` and `/proc/acpi/wakeup` (disable `RP06` / `TXHC` / `TDM0` / `TRP0` / `TRP1` only if spurious wakes occur).

2. **Optional: Tune `intel_lpmd` for Alder Lake (`F6_M154`)**
   Instead of disabling it (Tier A #4), you can test creating `/etc/intel_lpmd/intel_lpmd_config_F6_M154.xml` targeting the 8 Gracemont E-cores (`cpuset` `4-11` — verify with `lscpu -e` first!), `<Mode>0</Mode>` (cgroup v2), `<BalancedDef>0</BalancedDef>` (auto), `<PowersaverDef>1</PowersaverDef>` (force LP), `<PerformanceDef>-1</PerformanceDef>`, and test idle package watt draw with `sudo turbostat`. Only keep if it measurably beats baseline without desktop stutter.

3. **Optional: `pcie_aspm.policy=powersupersave` & `powertop` inspection**
   Test `echo powersupersave | sudo tee /sys/module/pcie_aspm/parameters/policy` only after confirming `powersave` is rock-solid; check `sudo powertop --time=10` for remaining wakeups/tunables (avoid blindly running `powertop --auto-tune`, which can autosuspend USB keyboard/mouse/dongles!).

4. **Optional: `i915` PSR / FBC verification**
   `modinfo i915` defaults (`enable_psr=-1`, `enable_fbc=-1`, `enable_dc=-1`) auto-enable supported features on Alder Lake. Verify live status as root:
   ```bash
   sudo cat /sys/kernel/debug/dri/*/i915_edp_psr_status /sys/kernel/debug/dri/*/i915_fbc_status
   ```
   Do **not** override `enable_psr=2` or `enable_dc=4` unless verified free of panel flicker on the `2880x1800` eDP-1 panel.

5. **Optional: Test `EC0[0x2A]` bit 7 (`BCLC`) via `test_charge_limit.sh`**
   Only test when battery is **discharging or charging below ~90% on AC** (at 100% `Full`, `BAT1/status` won't reveal whether charge inhibition toggled!). Monitor `BAT1/status` and `BAT1/power_now`, and confirm restore on exit.

6. **Optional: Kernel choice (`linux-surface` vs `linux-cachyos`)**
   - Staying on `linux-surface` keeps `ithc.ko.zst` in-tree with zero DKMS maintenance.
   - If you ever switch to `linux-cachyos 7.3.9` (for BORE/EEVDF + LTO), install AUR `ithc-dkms` via `paru` first (you already have `linux-cachyos-headers` and `dkms` installed) and verify `dkms status` before rebooting.

---

### Tier C — Risky / Do Not Blindly Do

- **Do NOT blindly force `mem_sleep_default=deep` (S3)**: On Alder Lake-U, S3 ACPI tables are often incomplete/untested in BIOS `F.37`; forcing `deep` commonly causes hang-on-resume, black screens, or higher drain than working S0ix. Only test `echo deep | sudo tee /sys/power/mem_sleep` interactively with unsaved work closed, if `s2idle` fails residency tests.
- **Do NOT write blindly to `EC0[0x26]` (`PMOD`), `EC0[0x29]` (`TMOD`), or `hp-wmi` `hwmon9/pwm1_enable`**: Unknown bit interactions can lock fans or conflict with `thermald`/IPF. Dump and read AML methods first.
- **Do NOT run `powertop --auto-tune` unconditionally at boot**: It flips `power/control=auto` on USB input devices (`04d9:1603`, `2b89:0043`) and `0b95:1790` Ethernet dongle, causing lag/dropped keystrokes/disconnects.
- **Do NOT blacklist `hp_wmi` permanently**: Doing so suppresses the `platform_profile` and `0x20001` log spam, **but breaks HP WMI hotkeys (`event17`), airplane/rfkill handling, and `SW_CAMERA_LENS_COVER`**. (Only useful for a short diagnostic A/B test.)
- **Do NOT force `xe` DRM driver on Alder Lake-UP4** while `i915` already has working GuC/SLPC/RC/HuC authentication.
- **Do NOT disable `thermald`**: With firmware allowing PL1=23–25 W on a 9 W TDP ultrabook chassis, disabling `thermald` risks sustained skin overheating / hard thermal throttling.

---

## 4. Recommended Next Diagnostic Commands (Requires `sudo`)

1. **Dump ACPI tables to verify `0x4c`, `0x20001`, `TMOD`/`PMOD`, and `BCLC` (`0x2A`)**:
   ```bash
   sudo acpidump -o ~/hp-8a28-linux/acpidump.dat && acpixtract -a ~/hp-8a28-linux/acpidump.dat
   ```
   *(Checking `WMAA`/`WQxx` for `0x4c` will confirm whether to send an upstream `hp-wmi` quirk patch blocking `platform_profile` registration on `8A28`.)*
2. **Baseline active idle power & C-states**:
   ```bash
   sudo turbostat --quiet --show PkgWatt,CorWatt,GFXWatt,CPU%c1,CPU%c6,CPU%c10,Pkg%c2,Pkg%c6,Pkg%c8,Pkg%c10 sleep 10
   ```
3. **Physical tablet-mode comparison**:
   Fold the hinge past 180° and compare `/sys/devices/platform/hp-wmi/tablet` vs `iio:device5` (`hinge`) to confirm whether `hp-wmi`'s `0x40` query actually tracks tablet mode on `8A28`.
