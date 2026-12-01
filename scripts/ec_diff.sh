#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Please run as root: sudo $0"
    exit 1
fi

EC="/sys/kernel/debug/ec/ec0/io"
if [[ ! -r "$EC" ]]; then
    modprobe ec_sys write_support=1
fi

TMP1=$(mktemp)
TMP2=$(mktemp)
trap 'rm -f "$TMP1" "$TMP2"' EXIT

cp "$EC" "$TMP1"
echo "Captured EC0 baseline. Now toggle Keyboard Backlight (or any EC feature), then press Enter..."
read -r
cp "$EC" "$TMP2"

echo "=== Changed EC0 bytes (offset: old -> new) ==="
cmp -l "$TMP1" "$TMP2" | awk '{printf "0x%02X: 0x%02X -> 0x%02X\n", $1-1, strtonum("0"$2), strtonum("0"$3)}' || echo "No changes detected."
