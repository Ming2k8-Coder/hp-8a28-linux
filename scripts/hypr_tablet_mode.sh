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

USER_NAME="${SUDO_USER:-tuanminh}"
USER_UID=$(id -u "$USER_NAME")
export XDG_RUNTIME_DIR="/run/user/$USER_UID"

find_hypr_sig() {
    ls -1t "$XDG_RUNTIME_DIR/hypr/" 2>/dev/null | head -n 1 || true
}

run_hyprctl() {
    local sig
    sig=$(find_hypr_sig)
    if [[ -n "$sig" ]]; then
        HYPRLAND_INSTANCE_SIGNATURE="$sig" sudo -u "$USER_NAME" XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" HYPRLAND_INSTANCE_SIGNATURE="$sig" hyprctl "$@" >/dev/null 2>&1 || true
    fi
}

last_state=""
echo "Monitoring EC0[0x26] for Hyprland mode switching..."

while true; do
    val=$(dd if="$EC" bs=1 skip=$((0x26)) count=1 2>/dev/null | od -An -tx1 | tr -d ' \n')
    if [[ "$val" != "$last_state" ]]; then
        case "$val" in
            00)
                echo "$(date +%H:%M:%S) -> Laptop mode (0x00)"
                run_hyprctl notify -1 2000 "rgb(89b4fa)" "Laptop Mode"
                # Example: enable internal keyboard/touchpad if disabled
                # run_hyprctl keyword 'device[at-translated-set-2-keyboard]:enabled' true
                ;;
            04)
                echo "$(date +%H:%M:%S) -> Tent/Stand mode (0x04)"
                run_hyprctl notify -1 2000 "rgb(f9e2af)" "Tent Mode"
                ;;
            01)
                echo "$(date +%H:%M:%S) -> Tablet mode (0x01)"
                run_hyprctl notify -1 2000 "rgb(a6e3a1)" "Tablet Mode"
                # Example: disable internal keyboard/touchpad
                # run_hyprctl keyword 'device[at-translated-set-2-keyboard]:enabled' false
                ;;
        esac
        last_state="$val"
    fi
    sleep 0.3
done
