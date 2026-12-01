#!/usr/bin/env bash
set -euo pipefail

echo "=== 1. Checking /sys/class/leds for keyboard backlight ==="
ls -la /sys/class/leds/ | grep -iE "kbd|backlight|hp" || echo "No keyboard backlight LED in /sys/class/leds/"

echo ""
echo "=== 2. Checking ec_sys (/sys/kernel/debug/ec/ec0/io) ==="
if [[ ! -e /sys/kernel/debug/ec/ec0/io ]]; then
    echo "ec_sys not loaded. Trying: sudo modprobe ec_sys write_support=1"
    if [[ $EUID -eq 0 ]]; then
        modprobe ec_sys write_support=1 || true
    else
        echo "Run as root (sudo $0) to load ec_sys and read EC0 registers."
        exit 0
    fi
fi

if [[ -r /sys/kernel/debug/ec/ec0/io ]]; then
    echo "EC0 bytes around KBBT (0x1F..0x2B):"
    dd if=/sys/kernel/debug/ec/ec0/io bs=1 skip=31 count=13 2>/dev/null | hexdump -C
else
    echo "Cannot read /sys/kernel/debug/ec/ec0/io"
fi
