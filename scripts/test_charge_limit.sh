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

BAT_STATUS=$(ls /sys/class/power_supply/BAT*/status 2>/dev/null | head -n 1)

read_2a() {
    dd if="$EC" bs=1 skip=$((0x2A)) count=1 2>/dev/null | od -An -tx1 | tr -d ' \n'
}

write_2a() {
    printf "\\x$1" | dd of="$EC" bs=1 seek=$((0x2A)) count=1 conv=notrunc 2>/dev/null
}

orig=$(read_2a)
orig_dec=$((0x$orig))
echo "Original EC0[0x2A] = 0x$orig | BAT status = $(cat "$BAT_STATUS")"

# Toggle BCLC (bit 7 = 0x80)
new_dec=$((orig_dec ^ 0x80))
new_hex=$(printf "%02x" "$new_dec")
echo "-> Toggling BCLC (0x80): 0x$orig -> 0x$new_hex"
write_2a "$new_hex"
sleep 2
echo "   BAT status now: $(cat "$BAT_STATUS") | EC0[0x2A]=0x$(read_2a)"

echo "Press Enter to restore EC0[0x2A] = 0x$orig..."
read -r
write_2a "$orig"
echo "Restored EC0[0x2A] = 0x$(read_2a)"
