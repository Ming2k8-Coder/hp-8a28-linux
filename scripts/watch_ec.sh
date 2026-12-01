#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Please run as root: sudo $0 [offset_hex ...]"
    exit 1
fi

EC="/sys/kernel/debug/ec/ec0/io"
if [[ ! -r "$EC" ]]; then
    modprobe ec_sys write_support=1
fi

OFFSETS=("${@:-0xA1}")

echo "Watching EC0 offsets: ${OFFSETS[*]} (Ctrl+C to stop)"
while true; do
    line="$(date +%H:%M:%S)"
    for off in "${OFFSETS[@]}"; do
        dec=$((off))
        val=$(dd if="$EC" bs=1 skip="$dec" count=1 2>/dev/null | od -An -tx1 | tr -d ' \n')
        line="$line  $off=0x$val"
    done
    echo "$line"
    sleep 0.3
done
