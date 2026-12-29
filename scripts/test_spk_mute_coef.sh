#!/usr/bin/env bash
# Safe Read-Modify-Write (RMW) hda-verb test for HP ENVY x360 13-bf0xxx (103c:8a28)
# Speaker Mute LED.
#
# Replaces the old test_hda_coef_led.sh, which overwrote the full 16-bit COEF word
# with 0x7770 / 0x4000 (both have bits 2 & 3 = 0, completely missing ALC245 mask 0x0c!).
set -euo pipefail

DEV="${1:-/dev/snd/hwC0D0}"

if [[ $EUID -ne 0 ]]; then
    echo "Please run as root: sudo $0 $DEV"
    exit 1
fi

rmw_test() {
    local idx="$1" mask="$2" val="$3" label="$4"
    hda-verb "$DEV" 0x20 SET_COEF_INDEX "$idx" >/dev/null
    local orig
    orig=$(hda-verb "$DEV" 0x20 GET_PROC_COEF 0x00 | awk '/value =/{print $NF}')
    local new
    new=$(printf "0x%04x" $(( (orig & ~mask) | (val & mask) )))
    echo ""
    echo "-> COEF $idx mask=$(printf '0x%04x' "$mask"): $orig -> $new  [$label]"
    hda-verb "$DEV" 0x20 SET_COEF_INDEX "$idx" >/dev/null
    hda-verb "$DEV" 0x20 SET_PROC_COEF "$new" >/dev/null
    read -r -p "   Check Speaker Mute LED (F6), then press Enter to restore..."
    hda-verb "$DEV" 0x20 SET_COEF_INDEX "$idx" >/dev/null
    hda-verb "$DEV" 0x20 SET_PROC_COEF "$orig" >/dev/null
    echo "   Restored $orig"
}

echo "=== HP ENVY x360 13-bf0 (103c:8a28) Speaker Mute LED RMW Test ==="
echo "Device: $DEV"

rmw_test 0x0b 0x0c 0x08 "ALC245 coefbit/v1/v2 ON (bit 3=1, bit 2=0)"
rmw_test 0x0b 0x0c 0x04 "ALC245 coefbit OFF / inverted ON (bit 2=1, bit 3=0)"
rmw_test 0x0b 0x0c 0x00 "ALC245 v1 OFF (bits 2,3=0)"
rmw_test 0x0b 0x0c 0x0c "ALC245 both bits 2,3=1"
rmw_test 0x0b 0x18 0x10 "ALC295 coefbit11 ON (bit 4=1, bit 3=0)"
rmw_test 0x0b 0x18 0x08 "ALC295 coefbit11 OFF (bit 3=1, bit 4=0)"
rmw_test 0x07 0x01 0x01 "ALC236 coefbit2 ON (bit 0=1)"
rmw_test 0x34 0x20 0x20 "ALC236 hp_mute_led ON (bit 5=1)"

echo ""
echo "Done. Note which COEF index/value lit the Speaker Mute LED."
echo "If COEF 0x0b 0x08 turned it ON and 0x04 turned it OFF, immediate fix is:"
echo "  echo 'options snd_sof_intel_hda_generic hda_model=103c:8e60' | sudo tee /etc/modprobe.d/alsa-hp-led.conf"
