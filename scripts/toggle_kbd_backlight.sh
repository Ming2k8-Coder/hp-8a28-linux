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

cur=$(dd if="$EC" bs=1 skip=$((0xA1)) count=1 2>/dev/null | od -An -tx1 | tr -d ' \n')
if [[ "$cur" == "00" ]]; then
    printf '\x01' | dd of="$EC" bs=1 seek=$((0xA1)) count=1 conv=notrunc 2>/dev/null
    echo "0xA1: 0x00 -> 0x01 (ON)"
else
    printf '\x00' | dd of="$EC" bs=1 seek=$((0xA1)) count=1 conv=notrunc 2>/dev/null
    echo "0xA1: 0x$cur -> 0x00 (OFF)"
fi
