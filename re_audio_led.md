# HP Envy x360 13-bf0xxx (`103c:8a28` / `Woodford`) — Audio & Mute LED Reverse-Engineering Report

**Environment verified:**
- Kernel: `7.3.6-arch1-1-surface`
- Audio controller: `00:1f.3` `8086:51cc` (SSID `103c:8a28`), driver `sof-audio-pci-intel-tgl` (machine driver `skl_hda_dsp_generic`)
- Codec: Realtek ALC245 (`0x10ec0245`, SSID `0x103c8a28`, rev `0x100001`), driver `snd_hda_codec_alc269`, `GPIO: io=3` (GPIO 0..2), node `0x20` (`ncoeff=142`)
- Smart amps: Dual I2C Cirrus Logic CS35L41 (`i2c-CSC3551:00-cs35l41-hda.{0,1}`), firmware `cirrus/cs35l41-dsp1-spk-prot-103c8a28.wmfw` + `spkid1-{l0,r0}.bin` (`R0=10413` / `10330`, `Gain: 17`, `FW EN: 1`, tuning tag `HP_Woodford_103C8A28`)
- Userspace: `pipewire 1:1.6.12-1`, `wireplumber 0.5.21-1.1`, `alsa-utils 1.2.16-1.1`

---

## 1. Root Cause: Why Both Mute LEDs Are Dead

From binary disassembly of `/lib/modules/7.3.6-arch1-1-surface/kernel/sound/hda/codecs/realtek/snd-hda-codec-alc269.ko.zst`:

- In kernel 7.3, `struct snd_pci_quirk` is **12 bytes** (no `name` field, which is why `dmesg` prints two spaces: `ALC245: picked fixup  for PCI SSID 103c:8a28`), with `1,241` entries in `alc269_fixup_tbl`.
- `struct hda_fixup` is **24 bytes** (`375` entries in `alc269_fixups`).
- **`103c:8a28` maps to fixup ID `285` (`cs35l41_fixup_i2c_two`, unchained)** — it initializes both I2C CS35L41 amps via `hda_component_manager_init(..., "i2c", "CSC3551", "-%s:00-cs35l41-hda.%d", 2)` and registers **zero** speaker mute or mic mute LED handlers.

### Neighboring `103c:8a20..8a35` and Key HP/CS35L41 Quirk Entries

| PCI SSID | Fixup ID | Fixup Chain | Mute LED | Mic Mute LED |
| :--- | ---: | :--- | :--- | :--- |
| `103c:8a20` | `214` | `alc236_fixup_hp_mute_led_coefbit2` | COEF `0x07` mask `0x01` (`on=0x01`, `off=0x00`) | None |
| `103c:8a25`, `8a26`, `8a34` | `314` | `alc245_fixup_hp_mute_led_coefbit` | COEF `0x0b` mask `0x0c` (`on=0x08`, `off=0x04`) | None |
| **`103c:8a28` (this machine)**, `8a29`–`8a2d`, `8a30` | **`285`** | **`cs35l41_fixup_i2c_two`** | **None** | **None** |
| `103c:8a2e`, `8a31`, `8be8`, `8d9c` | `287` | `cs35l41_fixup_i2c_two` → `317` → `253` | COEF `0x0b` mask `0x0c` (`on=0x08`, `off=0x04`) | GPIO 2 (`0x04`), active-low (`pol=1`) |
| `103c:8e60` | `359` | `alc245_fixup_hp_mute_led_coefbit` → `285` | COEF `0x0b` mask `0x0c` (`on=0x08`, `off=0x04`) | None |
| `103c:8be5` | `360` | `alc245_fixup_cs35l41_mute_micmute` → `285` | COEF `0x0b` mask `0x0c` (`on=0x08`, `off=0x04`) | GPIO 2 (`0x04`), active-low (`pol=1`) |
| `103c:8be9`, `8da8` | `362` | `cs35l41_fixup_i2c_two` → `317` → `253` | COEF `0x0b` mask `0x0c` (`on=0x08`, `off=0x04`) | GPIO 2 (`0x04`), active-low (`pol=1`) |

*(Upstream context: `103c:8a28`–`8a2d` correspond to Envy 13/15/16 boards added with `ALC287_FIXUP_CS35L41_I2C_2` only; `103c:8a2e`/`8a31` are Envy 15/16 variants chained with mute/micmute LEDs; `103c:8be5` is Envy 16-h1xxx using `ALC245_FIXUP_CS35L41_MUTE_MICMUTE`.)*

---

## 2. Disassembly Matrix of All ALC245 / HP Mute LED Functions

From `snd-hda-codec-alc269.ko` and `snd-hda-codec-realtek-lib.ko`:

### Polarity Semantics (Verified from Assembly)
- **`coef_mute_led_set` (`alc269.ko+0x440`):** computes `cl = (brightness != 0)`, `dl = (mute_led_polarity != 0)`. Selects `mute_led_coef.on` (`spec+0x17ac`) when `cl != dl`, else `.off` (`spec+0x17b0`), then calls `alc_update_coefex_idx(codec, 0x20, index, mask, val)`. Thus **`mute_led_polarity = 0` sends `.on` when LED is ON and `.off` when LED is OFF.**
- **`micmute_led_set` (`realtek_lib.ko+0x1880`):** computes `r9b = (brightness == 0)`, `sil = (micmute_led_polarity != 0)`. Sets bit (`gpio_data |= mask`) when `r9b == sil`, else clears bit (`gpio_data &= ~mask`). Thus:
  - **`micmute_led_polarity = 0` → Active-HIGH** (`brightness=1` sets bit `1`, `brightness=0` clears bit `0`).
  - **`micmute_led_polarity = 1` → Active-LOW** (`brightness=1` clears bit `0`, `brightness=0` sets bit `1`).
  - Since `103c:8a28` Mic Mute LED on GPIO 0 (`0x01`) is **active-high** (`SET_GPIO_DATA 0x01` = ON, `0x00` = OFF), it requires **`micmute_led_polarity = 0`**.

### Complete Function Matrix

| Function (`alc269.ko`) | Fixup ID | Speaker Mute LED (COEF / GPIO / Pin) | Mic Mute LED (COEF / GPIO / Pin) | Polarity |
| :--- | ---: | :--- | :--- | :--- |
| `alc245_fixup_hp_mute_led_coefbit` | `314`, `317`, `359` | COEF `0x0b`, mask `0x0c`, `on=0x08`, `off=0x04` | — | `mute_pol=0` |
| `alc245_fixup_hp_mute_led_v1_coefbit` | `315` | COEF `0x0b`, mask `0x0c`, `on=0x08`, `off=0x00` | — | `mute_pol=0` |
| `alc245_fixup_hp_mute_led_v2_coefbit` *(alias `alc285_fixup_hp_mute_led_coefbit`)* | `316` | COEF `0x0b`, mask `0x08`, `on=0x08`, `off=0x00` | — | `mute_pol=0` |
| `alc245_hp_spk_mute_led_update` | *(callback)* | COEF `0x0b`, mask `0x0c`, `on=0x08`, `off=0x04` | — | direct |
| `alc245_hp_spk_mute_led_update_inverted` | *(callback)* | COEF `0x0b`, mask `0x0c`, `on=0x04`, `off=0x08` | — | inverted |
| `alc245_fixup_hp_gpio_led` | `253` | — | GPIO 2 (`0x04`) | `mic_pol=1` (active-low) |
| `alc245_fixup_hp_envy_x360_mute_led` | `212` | COEF `0x0b`, mask `0x0c`, `on=0x08`, `off=0x00` | GPIO 2 (`0x04`) | `mute_pol=0`, `mic_pol=1` |
| `alc245_fixup_cs35l41_mute_micmute` | `360` (→`285`) | COEF `0x0b`, mask `0x0c`, `on=0x08`, `off=0x04` | GPIO 2 (`0x04`) | `mute_pol=0`, `mic_pol=1` |
| `alc245_fixup_hp_zbook_firefly_g12a` | `329` | COEF `0x0b`, mask `0x0c`, `on=0x08`, `off=0x04` | COEF `0x19`, mask `0x2000`, `on=0x2000`, `off=0x0000` | `mute_pol=0` |
| `alc245_fixup_hp_spectre_x360_eu0xxx` | `327` | COEF `0x0b`, mask `0x0c`, `on=0x08`, `off=0x04` | GPIO 2 (`0x04`) | `mute_pol=0`, `mic_pol=1` |
| `alc245_fixup_hp_spectre_x360_16_aa0xxx` | `328` | COEF `0x0b`, mask `0x0c`, `on=0x08`, `off=0x04` | GPIO 2 (`0x04`) (+ GPIO 0 100ms amp reset pulse) | `mute_pol=0`, `mic_pol=1` |
| `alc245_tas2781_i2c_hp_fixup_muteled` | `352` | COEF `0x0b`, mask `0x0c`, `on=0x08`, `off=0x04` *(init cb inverted `0x04`/`0x08`)* | COEF `0x19`, mask `0x2000`, `on=0x2000`, `off=0x0000` | `mute_pol=0` |
| `alc245_tas2781_i2c_hp_fixup_muteled_inverted` | `353` | `alc245_hp_spk_mute_led_update_inverted` (`0x0b`, `0x0c`, `0x04`/`0x08`) | COEF `0x19`, mask `0x2000`, `on=0x2000`, `off=0x0000` | inverted |
| `alc245_tas2781_spi_hp_fixup_muteled` | `351` | GPIO 2 (`0x04`) | COEF `0x19`, mask `0x2000`, `on=0x2000`, `off=0x0000` | default |
| `alc245_fixup_hp_x360_amp` | `100` (→`253`) | — | (via chain `253`: GPIO 2 `0x04`) + GPIO 0 100ms pulse | `mic_pol=1` |
| `alc285_fixup_hp_mute_led` | `210` | COEF `0x0b`, mask `0x08`, `on=0x08`, `off=0x00` | COEF `0x19`, mask `0x2000`, `on=0x2000`, `off=0x0000` | `mute_pol=0` |
| `alc285_fixup_hp_spectre_x360_mute_led` | `211` | COEF `0x0b`, mask `0x08`, `on=0x08`, `off=0x00` | GPIO 2 (`0x04`) | `mute_pol=0`, `mic_pol=1` |
| `alc285_fixup_hp_coef_micmute_led` | `358` | — | COEF `0x19`, mask `0x2000`, `on=0x2000`, `off=0x0000` | default |
| `alc285_fixup_hp_gpio_led` | `209` | GPIO 2 (`0x04`) | GPIO 0 (`0x01`) | default |
| `alc236_fixup_hp_mute_led` | `216` | COEF `0x34`, mask `0x20`, `on=0x20`, `off=0x00` | COEF `0x35`, mask `0x0c`, `on=0x08`, `off=0x04` | `mute_pol=0` |
| `alc236_fixup_hp_mute_led_coefbit2` | `214` | COEF `0x07`, mask `0x01`, `on=0x01`, `off=0x00` | — | `mute_pol=0` |
| `alc236_fixup_hp_mute_led_micmute_gpio` | `355` | COEF `0x07`, mask `0x01`, `on=0x01`, `off=0x00` | GPIO 0 (`0x01`) | `mute_pol=0`, `mic_pol=1` |
| `alc236_fixup_hp_mute_led_micmute_vref` | `217` | COEF `0x34`, mask `0x20`, `on=0x20`, `off=0x00` | Pin `0x1a` VREF | `mute_pol=0` |
| `alc295_fixup_hp_mute_led_coefbit11` | `70` | COEF `0x0b`, mask `0x18`, `on=0x10`, `off=0x08` | — | `mute_pol=0` |
| `hp_8bb6_speaker_mute_led_set` | *(callback)* | Pin `0x1a` pin-ctl `0x25` / `0x21` | — | direct |
| `alc269_fixup_hp_gpio_led` | `30` | GPIO 3 (`0x08`) *(invalid on ALC245!)* | GPIO 4 (`0x10`) *(invalid on ALC245!)* | default |
| `alc286_fixup_hp_gpio_led` | `95` | GPIO 1 (`0x02`) | GPIO 5 (`0x20`) *(invalid on ALC245!)* | default |
| `alc236_fixup_hp_gpio_led` | `215` | GPIO 1 (`0x02`) | GPIO 0 (`0x01`) | default |
| `alc287_fixup_hp_gpio_led` | `251` | GPIO 4 (`0x10`) *(invalid on ALC245!)* | — | default |

**Critical finding:** **Every single** `alc245_*` fixup that uses `alc_fixup_hp_gpio_led` hardcodes **GPIO 2 (`0x04`)** with `micmute_led_polarity = 1`. **No** existing fixup combines `cs35l41_fixup_i2c_two` + COEF `0x0b` speaker mute LED + **GPIO 0 (`0x01`)** active-high mic mute LED.

---

## 3. Why `test_hda_coef_led.sh` Missed the Speaker Mute LED

In [test_hda_coef_led.sh](scripts/test_hda_coef_led.sh#L29-L32):
```bash
test_coef 0x0b 0x7770 "ALC245/ALC285 HP mute LED (0x0b = 0x7770)"
test_coef 0x0b 0x4000 "ALC285 HP mute LED bit 14"
test_coef 0x19 0x0008 "ALC245 HP mute LED (0x19 bit 3)"
test_coef 0x10 0x0020 "ALC245 HP mute LED (0x10 bit 5)"
```
- **`0x7770`** = `0b0111_0111_0111_0000` → **bits 2 (`0x04`) and 3 (`0x08`) are BOTH `0`!**
- **`0x4000`** = `0b0100_0000_0000_0000` → **bits 2 (`0x04`) and 3 (`0x08`) are BOTH `0`!**
- All ALC245 HP speaker mute LED fixups use **COEF `0x0b` bits 2 and 3 (`mask = 0x0c`)**: `0x08` (bit 3 = 1) vs `0x04` (bit 2 = 1) vs `0x00`.
- Also, `test_hda_coef_led.sh` overwrote the full 16-bit COEF word instead of doing a read-modify-write (RMW) under `mask`.

---

## 4. Safe 10-Second `hda-verb` Test (Read-Modify-Write)

Run as root with `sudo` to test COEF `0x0b` bits 2 & 3 (plus fallback HP COEF indices `0x07`, `0x34`, and `0x0b` bits 3..4) while preserving all other bits and restoring the original value:

```bash
sudo bash -c '
DEV=/dev/snd/hwC0D0
rmw_test() {
  local idx=$1 mask=$2 val=$3 label=$4
  hda-verb "$DEV" 0x20 SET_COEF_INDEX "$idx" >/dev/null
  local orig=$(hda-verb "$DEV" 0x20 GET_PROC_COEF 0x00 | awk "/value =/{print \$NF}")
  local new=$(printf "0x%04x" $(( (orig & ~mask) | (val & mask) )))
  printf "COEF %s mask=0x%02x: %s -> %s (%s)  [Enter to continue] " "$idx" "$mask" "$orig" "$new" "$label"
  hda-verb "$DEV" 0x20 SET_COEF_INDEX "$idx" >/dev/null
  hda-verb "$DEV" 0x20 SET_PROC_COEF "$new" >/dev/null
  read -r
  hda-verb "$DEV" 0x20 SET_COEF_INDEX "$idx" >/dev/null
  hda-verb "$DEV" 0x20 SET_PROC_COEF "$orig" >/dev/null
}
rmw_test 0x0b 0x0c 0x08 "ALC245 coefbit/v1/v2 ON (bit 3=1, bit 2=0)"
rmw_test 0x0b 0x0c 0x04 "ALC245 coefbit OFF / inverted ON (bit 2=1, bit 3=0)"
rmw_test 0x0b 0x0c 0x00 "ALC245 v1 OFF (bits 2,3=0)"
rmw_test 0x0b 0x0c 0x0c "ALC245 both bits 2,3=1"
rmw_test 0x0b 0x18 0x10 "ALC295 coefbit11 ON (bit 4=1, bit 3=0)"
rmw_test 0x0b 0x18 0x08 "ALC295 coefbit11 OFF (bit 3=1, bit 4=0)"
rmw_test 0x07 0x01 0x01 "ALC236 coefbit2 ON (bit 0=1)"
rmw_test 0x34 0x20 0x20 "ALC236 hp_mute_led ON (bit 5=1)"
'
```

*(Note: if `0x0b` changes the speaker mute LED, record which of `0x08` vs `0x04` turns it ON and whether `0x00` turns it OFF. If none of the above toggles it, fall back to probing EC0 bytes during mute toggle under Windows or via `scripts/watch_ec_diff.sh`.)*

---

## 5. Does `hda_model=` Work Immediately Without Breaking CS35L41?

Disassembly of `snd-sof-intel-hda-generic.ko` (`hda_dsp_probe_early+0x107`) confirms `hda_model` IS copied straight into `hbus->core.modelname`. Disassembly of `snd-hda-codec.ko` (`snd_hda_pick_fixup+0x109`) confirms two lookup modes:
1. Named models in `alc269_fixup_models` (136 entries) — **NO entry invokes `cs35l41_fixup_i2c_two`.**
   - `model=hp-gpio-led` in `/etc/modprobe.d/alsa-hp-led.conf` is currently **completely ignored** because `snd_hda_intel` is not bound to `00:1f.3`.
   - Switching it to `options snd_sof_intel_hda_generic hda_model=hp-gpio-led` would hit `alc269_fixup_models[10]` (`id=30`, `alc269_fixup_hp_gpio_led`, invalid GPIOs 3 & 4) and **override `103c:8a28` → skip `cs35l41_fixup_i2c_two` → BREAK INTERNAL SPEAKERS!**
   - `hda_model=alc245-hp-x360-amp` (`id=100`) also skips `cs35l41_fixup_i2c_two`, pulses GPIO 0 for 100 ms on init/resume, and binds micmute to GPIO 2 (`0x04`).
2. **Hex SSID override (`%04x:%04x` at `.rodata+0x296e` in `snd_hda_pick_fixup`):**
   - **`options snd_sof_intel_hda_generic hda_model=103c:8e60`** selects fixup **`359`** = `alc245_fixup_hp_mute_led_coefbit` (COEF `0x0b` mask `0x0c`, `0x08`/`0x04`) **chained to `285` (`cs35l41_fixup_i2c_two`)**.
   - **It preserves dual CS35L41 speakers AND does NOT touch GPIO 2 (`0x04`).**
   - Limitation: It fixes the **Speaker Mute LED only** (assuming Section 4 confirms COEF `0x0b` `0x08`/`0x04`); it does **not** drive the Mic Mute LED on GPIO 0 (`0x01`).
   - Do **not** use `103c:8be5` (`360`) or `103c:8a2e` (`287`), because both claim GPIO 2 (`0x04`) instead of GPIO 0 (`0x01`).

---

## 6. Proposed Kernel Patch (`sound/hda/codecs/realtek/alc269.c`, Kernel 7.3)

*(Assuming Section 4 confirms Speaker Mute LED on COEF `0x0b`, mask `0x0c`, `on=0x08`, `off=0x04`. If inverted, swap `0x08`/`0x04`. If `off=0x00`, use `0x00`. Verified Mic Mute LED = GPIO 0 `0x01`, active-high → `micmute_led_polarity = 0`.)*

```c
/* New fixup enum (insert alongside ALC245_FIXUP_CS35L41_MUTE_MICMUTE): */
ALC245_FIXUP_HP_8A28_MUTE_MICMUTE_LED,

/* New fixup function: */
static void alc245_fixup_hp_8a28_mute_micmute_led(struct hda_codec *codec,
						  const struct hda_fixup *fix,
						  int action)
{
	struct alc_spec *spec = codec->spec;

	if (action == HDA_FIXUP_ACT_PRE_PROBE) {
		spec->mute_led_coef.index = 0x0b;
		spec->mute_led_coef.mask = 0x0c;
		spec->mute_led_coef.on = 0x08;
		spec->mute_led_coef.off = 0x04;
		spec->gen.mute_led_polarity = 0;
		snd_hda_gen_add_mute_led_cdev(codec, coef_mute_led_set);
		spec->gen.micmute_led_polarity = 0; /* active-high: GPIO0=1 ON */
	}
	alc_fixup_hp_gpio_led(codec, action, 0, 0x01); /* GPIO 0 (0x01) */
}

/* In alc269_fixups[]: */
[ALC245_FIXUP_HP_8A28_MUTE_MICMUTE_LED] = {
	.type = HDA_FIXUP_FUNC,
	.v.func = alc245_fixup_hp_8a28_mute_micmute_led,
	.chained = true,
	.chain_id = ALC287_FIXUP_CS35L41_I2C_2,
},

/* In alc269_fixup_tbl[] — change existing 0x103c:0x8a28 entry from
 * ALC287_FIXUP_CS35L41_I2C_2 to: */
SND_PCI_QUIRK(0x103c, 0x8a28, "HP Envy x360 13-bf0xxx",
	      ALC245_FIXUP_HP_8A28_MUTE_MICMUTE_LED),
```

---

## 7. ALSA / PipeWire / WirePlumber / Modprobe Audit & Recommendations

| Item | Current State | Recommendation |
| :--- | :--- | :--- |
| `/etc/modprobe.d/alsa-hp-led.conf` | `options snd-hda-intel model=hp-gpio-led` (dead; wrong module, and wrong model string if moved to SOF!) | Replace with either removal (if using custom kernel/userspace LED script) **or** `options snd_sof_intel_hda_generic hda_model=103c:8e60` **only after** Section 4 confirms COEF `0x0b` `0x08`/`0x04` (preserves CS35L41, enables speaker mute LED only). Remember to regenerate initramfs (`mkinitcpio -P`) if modified. |
| `~/.config/hypr/config/autostart.lua:11` | `hl.exec_cmd("easyeffects --gapplication-service")`, but neither `easyeffects` nor `lsp-plugins` / `calf` / `zam-plugins` is installed | Remove line 11. The CS35L41 smart amps already load official HP `Woodford` speaker-protection & tuning firmware (`cs35l41-dsp1-spk-prot-103c8a28-spkid1-{l0,r0}.bin`, `R0=10413`/`10330`, `Gain: 17`, `FW EN: 1`), so EasyEffects is unnecessary for speaker protection/EQ (only install `easyeffects` + `lsp-plugins-lv2` if you specifically want custom DSP/voice FX). |
| `Master` / `Speaker` / `Headphone` | `Master`: `87/87` (`0.00 dB`, on); `Speaker`: `87/87` (`0.00 dB`, on); `Headphone`: `84/87` (`-2.25 dB`, off); `Auto-Mute Mode`: `Disabled` | Clean defaults; no clipping. Leave `Auto-Mute Mode` as-is under SOF/UCM unless headphone jack switching misbehaves. |
| `Dmic0 Capture Volume` | `68/70` (`+18.00 dB`, PipeWire vol `0.94`, on) | Acceptable for dual digital mics; drop to `~58–62` (`+8 to +12 dB`) if ambient hiss/clipping occurs in calls. |
| `Capture Volume` (3.5 mm analog mic) | `38/63` (`+11.25 dB`, `off`), `Mic Boost Volume`: `0/3` (`0 dB`) | Fine (unplugged). |
| Power saving | `snd_hda_intel/parameters/power_save = 10` (unused by `sof-audio-pci-intel-tgl`); `ehdaudio0D0/power/control = auto`, currently `suspended`; `card0/device/power/runtime_status = unsupported` | Expected for SOF. No action needed unless you hear wake pops; if pops occur, test setting `ehdaudio0D0/power/control` to `on` via udev rule. |
| `EQIIR*` / `PGA*` controls | `EQIIR10.0`, `EQIIR11.0`, `EQIIR2.0` exposed by `sof-hda-generic-2ch.tplg`; `PGA1/7/8/9/30/31` at `32/32` (`0 dB`), `PGA2.0 Capture` at `50/80` (`0 dB`) | Unity gain (`0 dB`) throughout — optimal. Leave untouched. |
| `wireplumber.conf.d/50-disable-ipu6-v4l2.conf` | Disables raw IPU6 V4L2 node (keeps `hi556` libcamera) | Unrelated to audio; clean. |
