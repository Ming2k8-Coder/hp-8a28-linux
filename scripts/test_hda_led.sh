#!/usr/bin/env bash
set -euo pipefail

DEV="${1:-/dev/snd/hwC0D0}"

if [[ $EUID -ne 0 ]]; then
    echo "Please run as root: sudo $0 $DEV"
    exit 1
fi

echo "Testing ALC245 GPIO 0, 1, 2 on $DEV..."
echo "Watch the Speaker Mute LED (F5/F6) and Mic Mute LED!"

# Enable all 3 GPIOs as outputs
hda-verb "$DEV" 0x01 SET_GPIO_MASK 0x07
hda-verb "$DEV" 0x01 SET_GPIO_DIRECTION 0x07

for bit in 1 2 4; do
    echo "-> Setting GPIO mask bit $bit HIGH (press Enter to continue)"
    hda-verb "$DEV" 0x01 SET_GPIO_DATA "$bit"
    read -r
    echo "-> Setting GPIO mask bit $bit LOW (press Enter to continue)"
    hda-verb "$DEV" 0x01 SET_GPIO_DATA 0x00
    read -r
done

echo "Done."
