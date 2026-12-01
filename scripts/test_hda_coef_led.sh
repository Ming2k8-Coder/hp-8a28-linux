#!/usr/bin/env bash
set -euo pipefail

DEV="${1:-/dev/snd/hwC0D0}"

if [[ $EUID -ne 0 ]]; then
    echo "Please run as root: sudo $0 $DEV"
    exit 1
fi

test_coef() {
    local idx="$1"
    local val="$2"
    local desc="$3"
    echo "-> Testing COEF idx=$idx val=$val ($desc)"
    hda-verb "$DEV" 0x20 SET_COEF_INDEX "$idx"
    local orig
    orig=$(hda-verb "$DEV" 0x20 GET_PROC_COEF 0x00 | awk '/value =/{print $NF}')
    echo "   Original value: $orig"
    hda-verb "$DEV" 0x20 SET_COEF_INDEX "$idx"
    hda-verb "$DEV" 0x20 SET_PROC_COEF "$val"
    echo "   Check Speaker Mute LED, press Enter to restore..."
    read -r
    hda-verb "$DEV" 0x20 SET_COEF_INDEX "$idx"
    hda-verb "$DEV" 0x20 SET_PROC_COEF "$orig"
}

test_coef 0x0b 0x7770 "ALC245/ALC285 HP mute LED (0x0b = 0x7770)"
test_coef 0x0b 0x4000 "ALC285 HP mute LED bit 14"
test_coef 0x19 0x0008 "ALC245 HP mute LED (0x19 bit 3)"
test_coef 0x10 0x0020 "ALC245 HP mute LED (0x10 bit 5)"

echo "Done."
