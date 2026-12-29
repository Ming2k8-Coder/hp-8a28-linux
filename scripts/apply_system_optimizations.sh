#!/usr/bin/env bash
# Safe, backup-first root system optimizer for HP ENVY x360 13-bf0xxx (8A28).
# Applies ONLY proven, low-risk fixes discovered during the 2026-12-29 RE audit.
#
# Run: sudo bash ~/hp-8a28-linux/scripts/apply_system_optimizations.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Please run as root: sudo $0"
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
CAM_DIR="$REPO_DIR/configs/camera"
SYS_DIR="$REPO_DIR/configs/systemd"
DESK_DIR="$REPO_DIR/configs/desktop"
BACKUP_DIR="/var/backups/hp-8a28-opt-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$BACKUP_DIR"
echo "Backups will be saved to: $BACKUP_DIR"

backup_if_exists() {
    local p="$1"
    if [[ -e "$p" || -L "$p" ]]; then
        cp -a "$p" "$BACKUP_DIR/" || true
    fi
}

echo ""
echo "=== [1/8] Camera: IPU6 hi556 + v4l2loopback (video_nr=42) + v4l2-relayd ==="
backup_if_exists /etc/modprobe.d/v4l2loopback.conf
backup_if_exists /etc/v4l2-relayd.d/default.conf
backup_if_exists /etc/systemd/system/v4l2-relayd@.service.d/override.conf
backup_if_exists /usr/share/libcamera/ipa/simple/hi556.yaml
install -Dm644 "$CAM_DIR/v4l2loopback.modprobe.conf" /etc/modprobe.d/v4l2loopback.conf
install -Dm644 "$CAM_DIR/v4l2-relayd.conf" /etc/v4l2-relayd.d/default.conf
install -Dm644 "$CAM_DIR/v4l2-relayd-override.conf" /etc/systemd/system/v4l2-relayd@.service.d/override.conf
install -Dm644 "$CAM_DIR/hi556.yaml" /usr/share/libcamera/ipa/simple/hi556.yaml
modprobe -r v4l2loopback 2>/dev/null || true
modprobe v4l2loopback
systemctl daemon-reload
systemctl restart v4l2-relayd.service
echo "  -> Installed configs, reloaded v4l2loopback (video_nr=42, exclusive_caps=1, Virtual Camera), restarted v4l2-relayd."

echo ""
echo "=== [2/8] Speaker + Mic Mute LEDs (F6 + F8): native hda_model=103c:8be5 ==="
if systemctl is-enabled hp-8a28-micmute-led.service >/dev/null 2>&1; then
    systemctl disable --now hp-8a28-micmute-led.service
fi
backup_if_exists /etc/modprobe.d/alsa-hp-led.conf
echo 'options snd_sof_intel_hda_generic hda_model=103c:8be5' > /etc/modprobe.d/alsa-hp-led.conf
echo "  -> Configured /etc/modprobe.d/alsa-hp-led.conf with hda_model=103c:8be5 (reboot to activate hda::mute & hda::micmute)."

echo ""
echo "=== [3/8] DNS / Tailscale MagicDNS fix (/etc/resolv.conf -> systemd-resolved stub) ==="
if systemctl is-active systemd-resolved.service >/dev/null 2>&1; then
    backup_if_exists /etc/resolv.conf
    ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
    systemctl restart systemd-resolved NetworkManager
    systemctl is-active tailscaled.service >/dev/null 2>&1 && systemctl restart tailscaled || true
    echo "  -> Symlinked /etc/resolv.conf to /run/systemd/resolve/stub-resolv.conf."
else
    echo "  -> Skipped (systemd-resolved not active)."
fi

echo ""
echo "=== [4/8] Remove conflicting /etc/sysctl.d/99-swappiness.conf (zram rule sets 150) ==="
if [[ -f /etc/sysctl.d/99-swappiness.conf ]]; then
    backup_if_exists /etc/sysctl.d/99-swappiness.conf
    rm -f /etc/sysctl.d/99-swappiness.conf
    echo "  -> Removed 99-swappiness.conf."
else
    echo "  -> Already clean."
fi

echo ""
echo "=== [5/8] Remove dead /etc/modprobe.d/alsa-hp-led.conf (wrong driver: snd-hda-intel) ==="
if [[ -f /etc/modprobe.d/alsa-hp-led.conf ]]; then
    cur_alsa=$(cat /etc/modprobe.d/alsa-hp-led.conf)
    if [[ "$cur_alsa" == *"snd-hda-intel"* ]]; then
        backup_if_exists /etc/modprobe.d/alsa-hp-led.conf
        rm -f /etc/modprobe.d/alsa-hp-led.conf
        echo "  -> Removed dead snd-hda-intel override: $cur_alsa"
    else
        echo "  -> Kept existing non-snd-hda-intel config: $cur_alsa"
    fi
else
    echo "  -> Already clean."
fi

echo ""
echo "=== [6/8] Disable no-op intel_lpmd (no F6_M154 Alder Lake profile, Mode=-1) ==="
if systemctl is-enabled intel_lpmd.service >/dev/null 2>&1; then
    systemctl disable --now intel_lpmd.service
    echo "  -> Disabled intel_lpmd.service."
else
    echo "  -> Already disabled/absent."
fi

echo ""
echo "=== [7/8] Cap systemd journald disk usage (200M disk / 50M runtime) ==="
install -Dm644 "$DESK_DIR/journald-size.conf" /etc/systemd/journald.conf.d/99-size.conf
systemctl restart systemd-journald
echo "  -> Configured /etc/systemd/journald.conf.d/99-size.conf."

echo ""
echo "=== [8/8] Optional runtime PCIe ASPM test (powersave, non-persistent until verified) ==="
if [[ -w /sys/module/pcie_aspm/parameters/policy ]]; then
    echo "  Current ASPM: $(cat /sys/module/pcie_aspm/parameters/policy)"
    echo powersave > /sys/module/pcie_aspm/parameters/policy && \
        echo "  -> Set runtime ASPM to powersave (verify Wi-Fi/NVMe/suspend before persisting pcie_aspm.policy=powersave)." || \
        echo "  -> Could not change ASPM policy."
fi

echo ""
echo "=== VERIFICATION SUMMARY ==="
echo "Camera /dev/video42 name:    $(cat /sys/class/video4linux/video42/name 2>/dev/null || echo N/A)"
echo "v4l2loopback exclusive_caps: $(cat /sys/module/v4l2loopback/parameters/exclusive_caps 2>/dev/null || echo N/A)"
echo "v4l2-relayd@default:         $(systemctl is-active v4l2-relayd@default.service 2>/dev/null || echo inactive)"
echo "hp-8a28-micmute-led:         $(systemctl is-active hp-8a28-micmute-led.service 2>/dev/null || echo inactive)"
echo "resolv.conf target:          $(readlink -f /etc/resolv.conf 2>/dev/null || echo N/A)"
if command -v tailscale >/dev/null 2>&1; then
    echo "tailscale health:"
    tailscale status 2>/dev/null | sed -n '/Health/,+4p' || true
fi
echo ""
echo "Next optional steps:"
echo "  1. Test Speaker Mute LED (F6, safe RMW): sudo bash $REPO_DIR/scripts/test_spk_mute_coef.sh"
echo "     If COEF 0x0b 0x08/0x04 works: echo 'options snd_sof_intel_hda_generic hda_model=103c:8e60' | sudo tee /etc/modprobe.d/alsa-hp-led.conf"
echo "  2. Install rtkit for PipeWire realtime audio scheduling: sudo pacman -S rtkit"
echo "  3. Enable Bluetooth battery % + fast reconnect: see $DESK_DIR/bluetooth-main.conf.snippet"
echo "  4. Enable Firefox Iris Xe VA-API hardware decode: cp $DESK_DIR/firefox-vaapi-user.js ~/.mozilla/firefox/*.default-release/user.js"
echo "  5. Check power/sleep telemetry: sudo bash $REPO_DIR/scripts/check_s2idle_and_power.sh"
echo "  6. Verify tablet switch polarity while folding hinge: evtest /dev/input/event17  and  evtest /dev/input/event25"
echo "  7. Check BIOS F.37 Adaptive Battery Optimizer (or hp-charge-limit-rs via acpi_call-dkms)."
