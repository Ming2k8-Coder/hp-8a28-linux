# HP Envy x360 13-bf0xxx (Board `8A28`) Linux Support

Hardware:
- **Model**: HP ENVY x360 2-in-1 Laptop 13-bf0xxx
- **Board ID**: `8A28`
- **Audio Codec**: Realtek ALC245 (`0x10ec0245`, Subsystem `0x103c8a28`)

## Features to Integrate
1. **Audio Mute & Mic Mute LEDs** (ALC245 GPIO/COEF or EC/WMI)
2. **Thermal / Power Profiles** (`TMOD`, `PMOD`, `ODVX`)
3. **Tablet / On-table Mode** (`TABM`, `ONTB`, `INT33D2` / `INT33D3`)
4. **Keyboard Backlight** (`KBBT`, `KBLS`, `KBBO`)

## Findings

### 1. Audio & Mic Mute LEDs (ALC245 `0x10ec0245`, Subsystem `0x103c8a28`)
- **Mic Mute LED**: Controlled via **ALC245 `GPIO 0` (`0x01`)** (active-high: `SET_GPIO_DATA 0x01` = ON, `0x00` = OFF).
- **Speaker Mute LED**: Not on HDA GPIO 0..2, standard COEFs (`0x0b`, `0x10`, `0x19`), or VREF (`0x18..0x21`). Likely controlled via EC or PCH GPIO (TBD).

### 2. Keyboard Backlight
- EC0 `0xA1`: acts as an enable/gate bit (`0x00` = off, `0x01` = on) **only when the EC backlight mode is already enabled via the Fn key** (bright or dim). Toggling `0xA1` off (`0x00`) and back on (`0x01`) works, and re-enables it at the dim level. When the Fn key state is OFF, writing `0x01` alone does not turn it on.

### 3. Tablet Mode / Hinge / On-Table (ACPI + ISH)
- **EC0**: `KBLS` (`0x26` bit 0, Slate/Notebook), `TABM` (`0x26` bit 3), `ONTB` (`0x27`)
- **ACPI**: `HIDD.VGBS`, `ROLK` (`Notify 0xCC/0xCD`), `INT33D2` / `INT33D3`
- **Intel ISH**: `iio:device0..5` (`HID-SENSOR-INT-020b` Hinge Angle, ALS, Accel, Gyro)

### 4. Thermal / Power Profiles
- **EC0**: `TMOD` (`0x29` bits 0..2), `PMOD` (`0x26` bits 5..7)
- **ACPI**: `IETM.ODVX` (`ssdt.dsl`), `hp-wmi` (`platform-profile`, `hwmon`)

### 5. Camera Privacy (`WCCD` / `INT3537`)
- `INT3537_00::privacy_led` already exposed in `/sys/class/leds/`
- `WCCD` (`Notify 0xE0`) in `dsdt.dsl`

## Testing Audio/Mic Mute LEDs
Run the HDA GPIO/LED test script with `sudo`:
```bash
sudo ./scripts/test_hda_led.sh
```
