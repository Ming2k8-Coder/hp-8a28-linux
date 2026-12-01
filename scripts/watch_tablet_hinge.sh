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

echo "Watching hp-wmi/tablet, ISH hinge, and EC0 (0x26, 0x27) (Ctrl+C to stop)..."
while true; do
    hp_tab=$(cat /sys/devices/platform/hp-wmi/tablet 2>/dev/null || echo "N/A")
    a0=$(cat /sys/bus/iio/devices/iio:device5/in_angl0_raw 2>/dev/null || echo "N/A")
    a1=$(cat /sys/bus/iio/devices/iio:device5/in_angl1_raw 2>/dev/null || echo "N/A")
    a2=$(cat /sys/bus/iio/devices/iio:device5/in_angl2_raw 2>/dev/null || echo "N/A")
    b26=$(dd if="$EC" bs=1 skip=$((0x26)) count=1 2>/dev/null | od -An -tx1 | tr -d ' \n')
    b27=$(dd if="$EC" bs=1 skip=$((0x27)) count=1 2>/dev/null | od -An -tx1 | tr -d ' \n')
    echo "$(date +%H:%M:%S) hp_wmi=$hp_tab | hinge=($a0, $a1, $a2) | EC0[0x26]=0x$b26 EC0[0x27]=0x$b27"
    sleep 0.5
done
