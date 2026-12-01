#!/usr/bin/env bash
set -euo pipefail

DEV="${1:-/dev/snd/hwC0D0}"

if [[ $EUID -ne 0 ]]; then
    echo "Please run as root: sudo $0 $DEV"
    exit 1
fi

for nid in 0x18 0x19 0x1a 0x1b 0x1d 0x1e 0x21; do
    orig=$(hda-verb "$DEV" "$nid" GET_PIN_WIDGET_CONTROL 0x00 | awk '/value =/{print $NF}')
    echo "-> Pin $nid (orig=$orig): setting VREF 80% (0x24)..."
    hda-verb "$DEV" "$nid" SET_PIN_WIDGET_CONTROL 0x24 >/dev/null
    echo "   Check Speaker Mute LED, press Enter to restore..."
    read -r
    hda-verb "$DEV" "$nid" SET_PIN_WIDGET_CONTROL "$orig" >/dev/null
done

echo "Done."
