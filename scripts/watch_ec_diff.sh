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

PREV=$(mktemp)
CURR=$(mktemp)
trap 'rm -f "$PREV" "$CURR"' EXIT

cp "$EC" "$PREV"
echo "Watching live EC0 changes (Ctrl+C to stop)..."

while true; do
    sleep 0.2
    cp "$EC" "$CURR"
    changes=$(cmp -l "$PREV" "$CURR" 2>/dev/null | awk '{
        off = $1 - 1
        # Skip known noisy sensor/battery/timer offsets
        if (off == 0xC6 || off == 0xC7 || (off >= 0xD0 && off <= 0xD3) || (off >= 0xE3 && off <= 0xE5) || off == 0xEF || off == 0xF1 || off == 0xF2) next
        printf "0x%02X:%02X->%02X ", off, strtonum("0"$2), strtonum("0"$3)
    }' || true)
    if [[ -n "$changes" ]]; then
        a1=$(dd if="$CURR" bs=1 skip=$((0xA1)) count=1 2>/dev/null | od -An -tx1 | tr -d ' \n')
        echo "$(date +%H:%M:%S) [0xA1=0x$a1] $changes"
    fi
    cp "$CURR" "$PREV"
done
