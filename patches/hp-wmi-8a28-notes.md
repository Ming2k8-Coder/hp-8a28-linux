# `hp-wmi` & Battery Charge Limit Notes — HP ENVY x360 13-bf0xxx (`8A28`)

- **Hardware**: HP ENVY x360 2-in-1 Laptop 13-bf0xxx · Board `8A28` · `chassis_type=31` (Convertible)
- **CPU**: Intel Core i5-1230U (Alder Lake-UP4, `Family 6, Model 154, Stepping 4`)
- **Firmware / Kernel**: BIOS `F.37` · Linux `7.3.6-arch1-1-surface`
- **Target upstream file**: `drivers/platform/x86/hp/hp-wmi.c`
- **Related empirical audit**: [re_thermal_power_wmi.md](../re_thermal_power_wmi.md)

These are **reference patch notes** (not yet compiled, tested, or submitted upstream). Dump and inspect the `8A28` ACPI DSDT/SSDT (`WMAA`/`WQxx` handlers for `0x4c`, `0x20008/0x11`, and `0x20001`) before sending any patch to `platform-driver-x86`.

---

## 1. `platform_profile: Failed to get profile for handler hp-wmi` (`-EINVAL`)

### Root Cause
On Linux `7.3.6-arch1-1-surface`, board `8A28` matches none of the Omen/Victus DMI tables (`hp_wmi_feature_boards`, `omen_thermal_profile_boards`, `victus_thermal_profile_boards`). Probe falls through to the legacy consumer `HPWMI_THERMAL_PROFILE_QUERY (0x4c)` path in `thermal_profile_setup()` (inlined into `hp_wmi_bios_setup()`):

1. `tp = hp_wmi_read_int(HPWMI_THERMAL_PROFILE_QUERY /* 0x4c */);`
   - Only rejects **negative** return values (`if (tp < 0) return tp;`).
   - It never checks whether `tp` is a valid legacy thermal profile value (`0..3`).
   - It then writes that exact raw integer back with `HPWMI_WRITE` (`2`) and registers `hp_wmi_platform_profile_ops` via `devm_platform_profile_register()`.
2. `hp_wmi_platform_profile_probe()` unconditionally advertises `cool`, `quiet`, `balanced`, `performance`.
3. `hp_wmi_platform_profile_get()` queries `0x4c` again and maps only:
   - `0` → `PLATFORM_PROFILE_PERFORMANCE`
   - `1` → `PLATFORM_PROFILE_BALANCED`
   - `2` → `PLATFORM_PROFILE_COOL`
   - `3` → `PLATFORM_PROFILE_QUIET`
   - **Any `tp > 3` (or positive HP WMI BIOS error `ret > 0`) returns `-EINVAL` (`-22`).**

Live result on `8A28`:
- `/sys/class/platform-profile/platform-profile-0/choices` shows `cool quiet balanced performance`.
- Reading `/sys/firmware/acpi/platform_profile` (or `platform-profile-0/profile`) fails with `Invalid argument` and logs `platform_profile: Failed to get profile for handler hp-wmi`.

### Upstream Context
Recent upstream `platform/x86: hp-wmi` discussion (kernel `6.14+` regressions and newer OmniBook/Omen/Victus patches) covers three recurring themes:
- Dynamic probing / stopping blind registration of unsupported thermal profiles when `0x4c` is missing or errors.
- Firmware returning packed 32-bit values with status flags in upper bits (where masking the lower byte may recover the valid profile index — **must be confirmed via DSDT on `8A28` before masking**).
- DMI board-ID tables / quirk lists for boards whose firmware diverges from generic `0x4c` semantics.

### Reference Patch (Validate `tp <= 3` Before Registering)
In `drivers/platform/x86/hp/hp-wmi.c`, inside the legacy fallback branch of `thermal_profile_setup()`:

```diff
 	} else {
 		tp = hp_wmi_read_int(HPWMI_THERMAL_PROFILE_QUERY);
-		if (tp < 0)
+		/*
+		 * Only register the legacy platform_profile handler when
+		 * firmware reports a value accepted by
+		 * hp_wmi_platform_profile_get() (0=perf, 1=bal, 2=cool, 3=quiet).
+		 * Non-gaming boards such as HP ENVY x360 13-bf0xxx (8A28) can
+		 * return non-negative values > 3 (or fail subsequent reads) and
+		 * spam -EINVAL on every platform_profile read.
+		 */
+		if (tp < 0 || tp > 3)
 			return 0;
```

*(Illustrative pseudodiff; verify exact surrounding lines, helper function name, and enum constants such as `HP_THERMAL_PROFILE_QUIET` against the exact kernel tree being patched.)*

**Additional validation to verify after ACPI dump:**
- Confirm whether `0x4c` on `8A28` returns a value `> 3`, a packed status word whose low byte is valid (`tp & 0xff`), or changes to a positive WMI error code post-init.
- On `8A28`, thermal and power management already works natively via Intel DTT/IPF (`INTC1041:00`, `proc_thermal_pci`, `workload_request`, and `thermald --adaptive`). Skipping broken legacy `hp-wmi` `platform_profile` registration is preferable unless DSDT proves `0x4c` maps to working `{0, 1, 2, 3}` thermal modes.
- **Note**: If `tp` happens to be valid at probe time and only fails later with a positive BIOS error code, `tp < 0 || tp > 3` alone will not prevent registration; a DMI quirk entry would then be needed.

---

## 2. Unconditional `hwmon` (`0x20008 / 0x11`) Registration on Non-Gaming Boards

### Live Symptoms on `8A28`
`/sys/devices/platform/hp-wmi/hwmon/hwmon9` (`name=hp`) exposes:
- `fan1_input = 0`
- `fan2_input = 0`
- `pwm1_enable = 2` (driver-cached default `data->pwm_mode = 2`)

Both fans read `0` even when spinning. Writing `pwm1_enable=1` returns `-EOPNOTSUPP`; writing `0` or `2` sends gaming command `0x20008 / 0x27` and must **not** be used on an Envy x360.

### Root Cause
1. `hp_wmi_bios_setup()` calls `hp_wmi_hwmon_init()` / `devm_hwmon_device_register_with_info(..., "hp", ...)` unconditionally, even when `active_board_params == NULL` and the board is neither Omen nor Victus.
2. `hp_wmi_hwmon_is_visible()` exposes `fan1_input` and `fan2_input` whenever `hp_wmi_perform_query(0x11 /* HPWMI_FAN_SPEED_GET_QUERY */, 0x20008 /* HPWMI_GM */, &ch, 1, 4)` returns `0` — even if firmware returns an all-zero or `< 4`-byte buffer (which `hp_wmi_perform_query()` zero-pads).
3. `pwm1_enable` is unconditionally visible (`0644`) and reads back the software-cached `data->pwm_mode = 2`.

### Should `hwmon` Skip Gaming `0x20008 / 0x11` Registration on Non-Gaming Boards?
- **Yes for fan write / `pwm1_enable` control**, and **cautiously for `fan*_input`**:
  - Gating the entire `hp_wmi_hwmon_init()` strictly on `active_board_params != NULL || is_omen_thermal_profile() || is_victus_thermal_profile() || is_victus_s_board` cleanly eliminates bogus `0 RPM` fans and unsafe `0x20008 / 0x27` `pwm1_enable` writes on consumer Envy/Pavilion boards like `8A28`.
  - **Upstream caveat**: Check whether any unlisted consumer/workstation HP boards currently return *real* non-zero RPMs via `0x20008 / 0x11` before hard-gating `hwmon` registration globally. If upstream prefers preserving existing working read-only fan sensors:
    1. Gate `pwm1_enable` visibility on known gaming boards (`is_omen_thermal_profile() || is_victus_thermal_profile() || is_victus_s_board || active_board_params != NULL`).
    2. Gate `0x20008 / 0x11` fan queries on gaming boards, **or** skip registration via a non-gaming DMI quirk when DSDT confirms `0x20008 / 0x11` is stubbed on `8A28` (returning zero/short payload).

### Reference Guard Sketch
```c
/* Option A (strict gaming gate — safest if confirmed no unlisted boards rely on it): */
if (active_board_params || is_omen_thermal_profile() ||
    is_victus_thermal_profile() || is_victus_s_board) {
	err = hp_wmi_hwmon_init();
	if (err)
		return err;
}

/* Option B (conservative — keep read-only fans on working boards, drop bogus 8A28):
 *   - Require known gaming board for pwm1_enable visibility/write (0x20008/0x27).
 *   - Verify non-stub response / add 8A28 quirk to skip 0x20008/0x11.
 */
```

---

## 3. Do Not Blacklist `hp_wmi` Permanently
Blacklisting `hp_wmi` silences the `platform_profile` and `event_id 0x20001` (`131073`) messages, but disables HP WMI hotkeys, rfkill/wireless event handling, camera shutter switch (`SW_CAMERA_LENS_COVER`), and `/sys/devices/platform/hp-wmi/tablet`.

---

## 4. Battery Charge Limit — BIOS `F.37` & `hp-charge-limit-rs`

### Live `BAT1` State on `8A28`
- Model: `PABAS0241231` (Li-ion)
- Capacity: `54.60 Wh / 66.52 Wh` (**82.1% health**), `cycle_count=0` (unreported by EC)
- No native Linux sysfs threshold node (`/sys/class/power_supply/BAT1/charge_control_end_threshold` is absent).

### BIOS `F.37` — Battery Care Function vs Adaptive Battery Optimizer
- Consumer HP ENVY x360 models (including `13-bf0xxx` / `8A28` on `F.3x`/`F.37`) generally do **not** provide the business-line (EliteBook/ProBook/ZBook) manual 80% **Battery Care Function / Battery Health Manager** toggle.
- Instead, HP documents **Adaptive Battery Optimizer** under **F10 BIOS Setup → Configuration**: an automated firmware feature that monitors battery temperature, charging patterns, and time at high state-of-charge, dynamically lowering effective charge limits when needed.
- **How to verify on this laptop** (BIOS menu labels vary by sub-revision):
  1. Press **F10** at boot → **Configuration** → check for *Adaptive Battery Optimizer* (or *Battery Care Function* if present).
  2. Press **Esc → F2** (**HP PC Diagnostics UEFI**) → **Power → Battery → Run Once → Battery Details** → check status:
     - *Enabled/Not Activated* (on in BIOS; wear trigger not yet active)
     - *Enabled/Activated* (actively limiting charge parameters)
     - *Disabled/Not Activated*

### `kralonur/hp-charge-limit-rs` WMI / ACPI Method
- **Repository**: `https://github.com/kralonur/hp-charge-limit-rs` (Rust, Linux & Windows; also packaged on Arch AUR).
- **How it works**:
  - Windows backend: calls HP's BIOS WMI class `root\WMI:hpqBIntM` (standard HP BIOS WMI GUID `5FB7F034-2C63-45e9-BE91-3D44E2C707E4`).
  - Linux backend: uses the **`acpi_call` kernel module** (`/proc/acpi/call`, already installed on this machine via `acpi_call-dkms`) plus ACPICA/`iasl` to invoke the matching ACPI/WMI BIOS method directly.
  - Community/upstream reports document diagnostic readback command type `0x2B` and firmware charge-switch states such as `auto` (`0`), `hold` (`0x0300`), and `inhibit` (`0x0500`) — designed to pause charging at a target upper threshold (e.g. 80%) and optionally retain off-state charge inhibition across shutdown on compatible firmware (primarily validated on Victus/Omen boards).
- **Important caveat for `8A28`**:
  - Consumer Envy firmware does not universally implement the `inhibit`/`hold` WMI command.
  - Run read-only diagnostics (`hp-charge-limit-rs diagnose`) first; compatible calls are safely refused if unsupported.
  - Revert to firmware defaults anytime with `hp-charge-limit-rs set auto`.
- **Fallback in this repo**: [scripts/test_charge_limit.sh](../scripts/test_charge_limit.sh) tests toggling `EC0[0x2A]` bit 7 (`BCLC=0x80`). Only test when discharging or charging **below ~90% on AC** (at 100% `Full`, `BAT1/status` will not indicate whether charging was inhibited). Prefer BIOS `F.37` Adaptive Battery Optimizer and `hp-charge-limit-rs diagnose` before manual EC writes.

---

## Verified ACPI / DSDT / SSDT19 Findings (BIOS `F.37`, `2026-12-29`)

1. **No Manual MAX FAN (`0x20008` is stubbed)**:
   - `GC11` (`0x20008 / 0x11`, `HPWMI_FAN_SPEED_GET_QUERY`): returns empty `Buffer (0x04){}` (always `0` RPM).
   - `GC27` (`0x20008 / 0x27`, `pwm1_enable = 0` max fan): returns `{ Zero, Zero }` (no-op stub).
   - Fan curves are controlled solely by the EC via thermal profile (`0x4C` / `EC0[0x29] TMOD`).

2. **Root Cause of `platform_profile: Failed to get profile for handler hp-wmi` (`-EINVAL`)**:
   - `GTPS` (`0x4C` read) calls `GHWI(0x4C, 1)` and packs extra EC status bits into the same 32-bit DWORD:
     - bit 8 (`0x0100`): `!EC0.ONTB` (`MSOT`, On-Table)
     - bit 9 (`0x0200`): `EC0.INBG` (`MSIB`, In-Bag)
     - bit 10 (`0x0400`): `EC0.DSPI` (`EUDP`)
     - bit 11 (`0x0800`): `EC0.BTDR` (`PD5P`)
   - Because the returned `tp` is `>= 0x100` (`> 3`), Linux `hp_wmi_platform_profile_get()` rejects it with `-EINVAL` (missing mask `tp & 0x03`).
   - `STPS(Arg0)` (`0x4C` write) **is real**: calls `GHWI(0x4C, 2)` and sends `Notify(\_SB.IETM, 0x88)` to Intel DTT/IPF.

3. **Battery Charge Limit / Control (`CMD 0x2B`: `GBCO` / `SBCO` & `CMD 0x56`: `GABO`)**:
   - `GBCO()` returns `{ status, 4, [GBL0, 0xFF, 0x01, 0x00] }` (current battery control state `0..6`, or `0xFF` if battery absent).
   - `SBCO(Arg0)` switches on `Arg0 & 0x0F01` and writes EC0 flags directly (fully implemented on `8A28` BIOS `F.37`!):
     - `0x0000` / `0x0400`: Normal charging (`WACL=0, SBIS=0, SBTC=0, WPBS=0`)
     - `0x0100`: `WPBS=1` (pause/hold)
     - `0x0200`: `WACL=1, WPBS=1` (charge limit / AC mode)
     - `0x0300`: `SBTC=1, WPBS=1` (battery test/calibration)
     - `0x0500`: `SBIS=1, WPBS=1` (battery inhibit)
     - `0x0600` / `0x0700`: `EC0.CMDW(0x45, 0x20)` + `WTSM=1, WPBS=1`
   - `GABO()` (`0x56` read): queries Adaptive Battery Optimizer buffer via `GHWI(0x56, 1)`.
   - `EC0` also exposes `FANG`/`FANW` (`EIDR`/`EIDW`) and `ERRD`/`ERWT` for low-level EC access (use with caution).

---

## Additional Verified Hardware Controls (Sysfs + ACPI, `2026-12-29`)

### Sysfs Knobs (Safe & Immediately Usable)
- **Intel Iris Xe GPU frequency** (`/sys/class/drm/card1/gt/gt0/rps_{max,boost}_freq_mhz`): `100` (RPn) .. `300` (RP1) .. `850` (RP0) MHz.
- **Intel IPF `workload_type`** (`/sys/bus/pci/devices/0000:00:04.0/workload_request/workload_type`): `none`, `idle`, `semi_active`, `bursty`, `sustained`, `battery_life`.
- **RAPL PL1 / PL2** (`/sys/class/powercap/intel-rapl:0/` and `intel-rapl-mmio:0/`): factory `25W`/`20W` PL1, `29W` PL2 (base TDP of i5-1230U is `9W`).
- **TCC Offset** (`/sys/bus/pci/devices/0000:00:04.0/tcc_offset_degree_celsius`): factory `5` (throttle `95°C`).
- **USB-C PD** (`/sys/class/typec/port0..1`), **Camera Privacy LED** (`INT3537_00::privacy_led`), **CS35L41 DSP** (`L0`/`R0` `spk-prot`/`spk-cali`/`spk-diag`/`misc`).

### ACPI / WMI Extra Findings (`dsdt.dsl`, `ssdt16.dsl`, `ssdt19.dsl`)
- **`TMOD` (`EC0[0x29]` bits 0..2) → `ODVP()` / `ODVX[0]` (`ssdt16.dsl`)**: 6 thermal modes (`0..5`) dynamically mapped into Intel DTT/IPF based on `SADP`, `TCLT`, `DCMD`, and `ONTB` (`ODVX[1]`).
- **`CMD 0x52` (`GGPM`/`SGPM`)**: real BIOS WMI hook (`GHWI(0x52, 1/2)` — platform/GPU power mode).
- **`CMD 0x3F` (`SPMB`)**: real BIOS WMI hook (`GHWI(0x3F, 2)`).
- **`GICS`/`SICS` (`0x58`) & `GHTP` (`0x2E`)**: empty stubs.
- **`EC0._Qxx` event map**:
  - `_Q11`/`_Q12`: Brightness down/up (`GFX0.DD1F 0x87`/`0x86`)
  - `_Q15`: Lid + `PMOD` + Camera privacy (`WCCD 0xE0`)
  - `_Q28`: HP WMI hotkey (`0x04`)
  - `_Q2A`: Camera shutter (`0x1A`)
  - `_Q2C`: Thermal hotkey (`0x1D`)
  - `_Q37`: AC/Battery change (`0x03`)
  - `_Q47`/`_Q51`: Intel DTT/IPF update (`IETM 0x88`)
  - `_Q4A`: Emits `WEI1 = 0x00020001` (`131073` — source of `hp_wmi: Unknown event_id - 131073`)

---

## Verified `EC0` Fan Register Map & Write Test (`2026-12-29`)

| Offset | Bits | Name | Observed Value | Notes |
| --- | --- | --- | --- | --- |
| `0x0E` | `0..7` | `SADP` | `0x00` | AC adapter status/type |
| `0x0F` | bit `0` | `FANE` | `1` | Fan enable flag |
| `0x11` | `0..7` | **`FRPM`** | `0x1A` (26) / `0x00` | **Real readable fan RPM** (`×100` RPM → `2,600 RPM`) |
| `0x12` | `0..7` | **`FNMX`** | `0x34` (52) | **Max fan RPM** (`~5,200 RPM`) |
| `0x13` | `0..7` | `FNMN` | `0x2E` (46) | Min/threshold reference |
| `0x14` | `0..7` | `FWPM` | `0xFF` | AUTO mode; **live write test (`0x64`, `0x34`, `0x00`) with `ec_sys write_support=1` did NOT force manual fan spin-up** — keep at `0xFF` (AUTO). |
| `0x16..0x1B` | `0..7` | `CPTV..HDTV` | `0xFF` | Unused/unpopulated on `8A28` |
| `0x24` | `0..7` | `TDPV` | `0x28` (40) | EC TDP value |
| `0x26` | bit `0/3/5..7` | `KBLS`/`TABM`/`PMOD` | `0x01` | Slate/tablet/power mode |
| `0x28` | bit `0/1` | `INBG`/`ONTB` | `0x46` | In-bag / On-table flags |
| `0x29` | bits `0..2` | `TMOD` | `0x41` (`1`) | Active thermal mode (`balanced`) |

---

## Verified Battery Telemetry in `EC0` (`2026-12-29`)

Linux `BAT1/cycle_count` reports `0`, but the real battery telemetry is readable from `EC0 ERAM`:

| Offset | Type | Name | Verified Live Reading | Meaning |
| --- | --- | --- | --- | --- |
| `0x58` | bit `0` / `1` | `ABES` / `ABEA` | `0x43` (`ABES=1`, `ABEA=1`) | Adaptive Battery Optimizer enabled & active |
| `0xE3..0xEA` | 4× `u16` LE | `BCV1..BCV4` | `[4223, 4223, 0, 0]` | Individual cell voltages in mV (2S pack balanced to 0 mV) |
| `0xFD..0xFE` | `u16` LE | `CYC0` | `283` | Real battery cycle count |
| `CMD 0x2C` | WMI | `GTCS`/`STCS` | — | Battery maintenance/storage mode (`EC0.MBMS`/`STMS`) |
