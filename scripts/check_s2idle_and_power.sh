#!/usr/bin/env bash
# Read-only diagnostic snapshot for s2idle, thermal, power, battery, and DNS/Tailscale.
# Safe to run without root; run with sudo for pmc_core, i915 PSR/FBC, wakeup_sources,
# and optional turbostat sampling (--turbostat).
set -u
export LC_ALL=C

RUN_TURBOSTAT=0
for arg in "$@"; do
    case "$arg" in
        --turbostat) RUN_TURBOSTAT=1 ;;
        -h|--help)
            echo "Usage: $(basename "$0") [--turbostat]"
            echo "  Read-only power/thermal/s2idle diagnostic (no changes made)."
            echo "  --turbostat  Run a 5s turbostat snapshot when root and installed."
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 2
            ;;
    esac
done

IS_ROOT=0
[[ $EUID -eq 0 ]] && IS_ROOT=1

read_sys() {
    local path="$1"
    if [[ ! -e "$path" ]]; then
        echo "N/A"
    elif [[ ! -r "$path" ]]; then
        echo "(unreadable; requires root)"
    else
        cat "$path" 2>/dev/null || echo "(read error)"
    fi
}

section() {
    printf '\n=== %s ===\n' "$1"
}

section "System & Firmware"
printf 'Kernel       : %s\n' "$(uname -r)"
printf 'Product      : %s\n' "$(read_sys /sys/devices/virtual/dmi/id/product_name)"
printf 'Board / BIOS : %s / %s\n' \
    "$(read_sys /sys/devices/virtual/dmi/id/board_name)" \
    "$(read_sys /sys/devices/virtual/dmi/id/bios_version)"
printf 'ACPI pm_prof : %s\n' "$(read_sys /sys/firmware/acpi/pm_profile)"
printf 'mem_sleep    : %s\n' "$(read_sys /sys/power/mem_sleep)"
printf 'hp-wmi tab   : %s\n' "$(read_sys /sys/devices/platform/hp-wmi/tablet)"
printf 'plat_prof    : %s (choices: %s)\n' \
    "$(read_sys /sys/firmware/acpi/platform_profile)" \
    "$(read_sys /sys/firmware/acpi/platform_profile_choices)"

section "Temperatures & Fans"
for z in /sys/class/thermal/thermal_zone*; do
    [[ -d "$z" ]] || continue
    ztype="$(read_sys "$z/type")"
    ztemp="$(read_sys "$z/temp")"
    if [[ "$ztemp" =~ ^-?[0-9]+$ ]]; then
        awk -v n="$(basename "$z")" -v t="$ztype" -v v="$ztemp" \
            'BEGIN { printf "  %-14s %-16s %5.1f C\n", n, t, v / 1000.0 }'
    else
        printf '  %-14s %-16s %s\n' "$(basename "$z")" "$ztype" "$ztemp"
    fi
done
for h in /sys/class/hwmon/hwmon*; do
    [[ -r "$h/name" ]] || continue
    if [[ "$(cat "$h/name" 2>/dev/null)" == "hp" ]]; then
        printf '  hp-wmi hwmon : %s fan1=%s fan2=%s pwm1_enable=%s (0 RPM is expected/stubbed on 8A28)\n' \
            "$(basename "$h")" \
            "$(read_sys "$h/fan1_input")" \
            "$(read_sys "$h/fan2_input")" \
            "$(read_sys "$h/pwm1_enable")"
    fi
done

section "PPD, intel_pstate & EPP"
if command -v powerprofilesctl >/dev/null 2>&1; then
    printf 'PPD active   : %s\n' "$(powerprofilesctl get 2>/dev/null || echo 'error')"
else
    printf 'PPD active   : powerprofilesctl not installed\n'
fi
printf 'driver/gov   : %s / %s\n' \
    "$(read_sys /sys/devices/system/cpu/cpufreq/policy0/scaling_driver)" \
    "$(read_sys /sys/devices/system/cpu/cpufreq/policy0/scaling_governor)"
printf 'EPP counts   : '
awk 'FNR==1 { print $0 }' /sys/devices/system/cpu/cpufreq/policy*/energy_performance_preference 2>/dev/null \
    | sort | uniq -c | awk '{ printf "%s(%s) ", $2, $1 }'
echo
printf 'pstate       : status=%s no_turbo=%s hwp_dyn_boost=%s min=%s%% max=%s%%\n' \
    "$(read_sys /sys/devices/system/cpu/intel_pstate/status)" \
    "$(read_sys /sys/devices/system/cpu/intel_pstate/no_turbo)" \
    "$(read_sys /sys/devices/system/cpu/intel_pstate/hwp_dynamic_boost)" \
    "$(read_sys /sys/devices/system/cpu/intel_pstate/min_perf_pct)" \
    "$(read_sys /sys/devices/system/cpu/intel_pstate/max_perf_pct)"
printf 'workload_req : %s\n' \
    "$(read_sys /sys/devices/pci0000:00/0000:00:04.0/workload_request/workload_type)"

section "RAPL Power Limits (PL1 / PL2 / Peak)"
for dom in /sys/class/powercap/intel-rapl:0 /sys/class/powercap/intel-rapl-mmio:0; do
    [[ -d "$dom" ]] || continue
    printf '  %s\n' "$(basename "$dom")"
    for i in 0 1 2; do
        [[ -r "$dom/constraint_${i}_name" ]] || continue
        cname="$(read_sys "$dom/constraint_${i}_name")"
        lim="$(read_sys "$dom/constraint_${i}_power_limit_uw")"
        win="$(read_sys "$dom/constraint_${i}_time_window_us")"
        if [[ "$lim" =~ ^[0-9]+$ && "$win" =~ ^[0-9]+$ ]]; then
            awk -v idx="$i" -v n="$cname" -v l="$lim" -v w="$win" \
                'BEGIN { printf "    c%d %-12s %6.2f W  (tau: %.3f ms)\n", idx, n, l/1e6, w/1e3 }'
        elif [[ "$lim" =~ ^[0-9]+$ ]]; then
            awk -v idx="$i" -v n="$cname" -v l="$lim" \
                'BEGIN { printf "    c%d %-12s %6.2f W  (tau: N/A)\n", idx, n, l/1e6 }'
        else
            printf '    c%d %-12s limit=%s tau=%s\n' "$i" "$cname" "$lim" "$win"
        fi
    done
done

section "C-States, LPI & s2idle Residency"
for s in /sys/devices/system/cpu/cpu0/cpuidle/state*; do
    [[ -d "$s" ]] || continue
    sname="$(read_sys "$s/name")"
    sdis="$(read_sys "$s/disable")"
    suse="$(read_sys "$s/usage")"
    stime="$(read_sys "$s/time")"
    if [[ "$stime" =~ ^[0-9]+$ ]]; then
        awk -v n="$sname" -v d="$sdis" -v u="$suse" -v t="$stime" \
            'BEGIN { printf "  cpu0 %-6s disable=%s usage=%-10s time=%8.2f s\n", n, d, u, t/1e6 }'
    else
        printf '  cpu0 %-6s disable=%s usage=%s time=%s\n' "$sname" "$sdis" "$suse" "$stime"
    fi
done
lpi_cpu="$(read_sys /sys/devices/system/cpu/cpuidle/low_power_idle_cpu_residency_us)"
lpi_sys="$(read_sys /sys/devices/system/cpu/cpuidle/low_power_idle_system_residency_us)"
printf '  LPI cpu_res_us : %s\n' "$lpi_cpu"
printf '  LPI sys_res_us : %s\n' "$lpi_sys"
printf '  suspend_stats  : success=%s fail=%s last_hw_sleep_us=%s total_hw_sleep_us=%s\n' \
    "$(read_sys /sys/power/suspend_stats/success)" \
    "$(read_sys /sys/power/suspend_stats/fail)" \
    "$(read_sys /sys/power/suspend_stats/last_hw_sleep)" \
    "$(read_sys /sys/power/suspend_stats/total_hw_sleep)"

if [[ $IS_ROOT -eq 1 && -d /sys/kernel/debug/pmc_core ]]; then
    printf '  pmc_core slp_s0_residency_usec: %s\n' \
        "$(read_sys /sys/kernel/debug/pmc_core/slp_s0_residency_usec)"
    for f in substate_residencies package_cstate_show substate_status_registers; do
        if [[ -r "/sys/kernel/debug/pmc_core/$f" ]]; then
            printf '  --- pmc_core/%s ---\n' "$f"
            head -n 20 "/sys/kernel/debug/pmc_core/$f" | sed 's/^/    /'
        fi
    done
else
    printf '  pmc_core       : (requires root: /sys/kernel/debug/pmc_core/*)\n'
fi

if [[ $RUN_TURBOSTAT -eq 1 ]]; then
    if [[ $IS_ROOT -ne 1 ]]; then
        printf '  turbostat      : skipped (requires root)\n'
    elif ! command -v turbostat >/dev/null 2>&1; then
        printf '  turbostat      : not installed\n'
    else
        printf '  --- turbostat (5s sample) ---\n'
        turbostat --quiet --show PkgWatt,CorWatt,GFXWatt,CPU%c1,CPU%c6,CPU%c10,Pkg%c2,Pkg%c6,Pkg%c8,Pkg%c10 sleep 5 2>&1 | sed 's/^/    /'
    fi
elif command -v turbostat >/dev/null 2>&1; then
    printf '  turbostat      : available (pass --turbostat as root to sample 5s)\n'
else
    printf '  turbostat      : not installed\n'
fi

section "Display (i915) PSR / FBC"
printf '  GPU 00:02.0 runtime_status : %s\n' \
    "$(read_sys /sys/bus/pci/devices/0000:00:02.0/power/runtime_status)"
if [[ $IS_ROOT -eq 1 ]]; then
    found_dri=0
    for f in /sys/kernel/debug/dri/*/i915_edp_psr_status /sys/kernel/debug/dri/*/i915_fbc_status; do
        [[ -r "$f" ]] || continue
        found_dri=1
        printf '  --- %s ---\n' "$f"
        head -n 12 "$f" | sed 's/^/    /'
    done
    [[ $found_dri -eq 0 ]] && printf '  i915 debugfs   : no readable i915_edp_psr_status/i915_fbc_status entries\n'
else
    printf '  i915 debugfs   : (requires root: /sys/kernel/debug/dri/*/i915_edp_psr_status)\n'
fi

section "PCIe ASPM, NVMe APST, Wi-Fi & Audio PM"
printf '  pcie_aspm      : %s\n' "$(read_sys /sys/module/pcie_aspm/parameters/policy)"
printf '  nvme0          : model=%s state=%s\n' \
    "$(read_sys /sys/class/nvme/nvme0/model | sed 's/[[:space:]]*$//')" \
    "$(read_sys /sys/class/nvme/nvme0/state)"
printf '  nvme APST      : default_ps_max_latency_us=%s force_apst=%s pri_ms=%s sec_ms=%s\n' \
    "$(read_sys /sys/module/nvme_core/parameters/default_ps_max_latency_us)" \
    "$(read_sys /sys/module/nvme_core/parameters/force_apst)" \
    "$(read_sys /sys/module/nvme_core/parameters/apst_primary_timeout_ms)" \
    "$(read_sys /sys/module/nvme_core/parameters/apst_secondary_timeout_ms)"
wifi_iface="$(ls /sys/class/net 2>/dev/null | grep -E '^wl' | head -n 1 || true)"
if [[ -n "$wifi_iface" ]] && command -v iw >/dev/null 2>&1; then
    printf '  %s ps      : %s\n' "$wifi_iface" "$(iw dev "$wifi_iface" get power_save 2>/dev/null || echo 'unknown')"
fi
printf '  iwlwifi/iwlmvm : power_save=%s uapsd_disable=%s power_scheme=%s\n' \
    "$(read_sys /sys/module/iwlwifi/parameters/power_save)" \
    "$(read_sys /sys/module/iwlwifi/parameters/uapsd_disable)" \
    "$(read_sys /sys/module/iwlmvm/parameters/power_scheme)"
printf '  snd_hda_intel  : power_save=%s power_save_controller=%s\n' \
    "$(read_sys /sys/module/snd_hda_intel/parameters/power_save)" \
    "$(read_sys /sys/module/snd_hda_intel/parameters/power_save_controller)"

section "PCI Runtime PM Summary"
printf '  control        : '
awk 'FNR==1 { print $0 }' /sys/bus/pci/devices/*/power/control 2>/dev/null \
    | sort | uniq -c | awk '{ printf "%s=%s ", $2, $1 }'
echo
printf '  runtime_status : '
awk 'FNR==1 { print $0 }' /sys/bus/pci/devices/*/power/runtime_status 2>/dev/null \
    | sort | uniq -c | awk '{ printf "%s=%s ", $2, $1 }'
echo
printf '  Devices pinned "on":\n'
for d in /sys/bus/pci/devices/*; do
    [[ "$(cat "$d/power/control" 2>/dev/null || true)" == "on" ]] || continue
    drv="none"
    [[ -L "$d/driver" ]] && drv="$(basename "$(readlink "$d/driver")")"
    printf '    %s  %s:%s  class=%s  driver=%s\n' \
        "$(basename "$d")" \
        "$(read_sys "$d/vendor")" \
        "$(read_sys "$d/device")" \
        "$(read_sys "$d/class")" \
        "$drv"
done

section "s2idle Wakeup Sources"
printf '  ACPI /proc/acpi/wakeup (enabled):\n'
if [[ -r /proc/acpi/wakeup ]]; then
    grep '\*enabled' /proc/acpi/wakeup | sed 's/^/    /' || echo "    (none)"
else
    echo "    (unreadable)"
fi
if [[ $IS_ROOT -eq 1 && -r /sys/kernel/debug/wakeup_sources ]]; then
    printf '  Active debugfs wakeup_sources (active_count > 0, top 15 by active_time):\n'
    awk 'NR>1 && $2>0 { print }' /sys/kernel/debug/wakeup_sources \
        | sort -k7 -nr | head -n 15 | sed 's/^/    /'
else
    printf '  debugfs wakeup : (requires root: /sys/kernel/debug/wakeup_sources)\n'
fi

section "Battery (BAT1) & AC"
BAT="/sys/class/power_supply/BAT1"
if [[ -d "$BAT" ]]; then
    ef="$(read_sys "$BAT/energy_full")"
    ed="$(read_sys "$BAT/energy_full_design")"
    vn="$(read_sys "$BAT/voltage_now")"
    pn="$(read_sys "$BAT/power_now")"
    printf '  Model          : %s\n' "$(read_sys "$BAT/model_name")"
    printf '  Status / Cap   : %s / %s%%\n' "$(read_sys "$BAT/status")" "$(read_sys "$BAT/capacity")"
    printf '  AC online      : %s\n' "$(read_sys /sys/class/power_supply/ACAD/online)"
    if [[ "$ef" =~ ^[0-9]+$ && "$ed" =~ ^[0-9]+$ && "$ed" -gt 0 ]]; then
        awk -v f="$ef" -v d="$ed" \
            'BEGIN { printf "  Health         : %.2f Wh / %.2f Wh (%.1f%%)\n", f/1e6, d/1e6, (100.0*f)/d }'
    fi
    if [[ "$vn" =~ ^[0-9]+$ && "$pn" =~ ^[0-9]+$ ]]; then
        awk -v v="$vn" -v p="$pn" \
            'BEGIN { printf "  Voltage / Rate : %.2f V / %.2f W\n", v/1e6, p/1e6 }'
    fi
    printf '  cycle_count    : %s\n' "$(read_sys "$BAT/cycle_count")"
    printf '  charge_limit   : %s\n' "$(read_sys "$BAT/charge_control_end_threshold")"
else
    echo "  BAT1 not found"
fi

section "DNS / Tailscale Stub Mode"
if [[ -L /etc/resolv.conf ]]; then
    printf '  /etc/resolv.conf : symlink -> %s\n' "$(readlink /etc/resolv.conf)"
else
    printf '  /etc/resolv.conf : regular file (NOT symlinked to stub-resolv.conf)\n'
fi
if command -v resolvectl >/dev/null 2>&1; then
    mode_line="$(resolvectl status 2>/dev/null | grep -m1 'resolv.conf mode:' | sed 's/^[[:space:]]*//' || true)"
    printf '  %s\n' "${mode_line:-resolv.conf mode: unknown}"
fi
if command -v tailscale >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1; then
    ts_json="$(tailscale status --json 2>/dev/null || true)"
    TS_JSON="$ts_json" python3 - <<'PY' || true
import json, os
raw = os.environ.get("TS_JSON", "")
if not raw:
    print("  tailscale        : status unavailable")
    raise SystemExit(0)
try:
    d = json.loads(raw)
except Exception as exc:
    print(f"  tailscale        : parse error ({exc})")
    raise SystemExit(0)
state = d.get("BackendState", "unknown")
health = d.get("Health") or []
print(f"  tailscale state  : {state}")
if health:
    for item in health:
        print(f"  tailscale health : {item}")
else:
    print("  tailscale health : ok")
PY
fi

section "Key Services & hp-wmi Boot Log Counts"
for svc in power-profiles-daemon thermald intel_lpmd systemd-resolved tailscaled; do
    printf '  %-24s : %s (%s)\n' "$svc" \
        "$(systemctl is-active "$svc" 2>/dev/null || echo 'unknown')" \
        "$(systemctl is-enabled "$svc" 2>/dev/null || echo 'unknown')"
done
if command -v journalctl >/dev/null 2>&1; then
    pp_errs="$(journalctl -k -b --no-pager 2>/dev/null | grep -c 'platform_profile: Failed to get profile for handler hp-wmi' || true)"
    ev_cnt="$(journalctl -k -b --no-pager 2>/dev/null | grep -c 'hp_wmi: Unknown event_id - 131073' || true)"
    printf '  hp-wmi profile -EINVAL   : %s occurrences this boot\n' "$pp_errs"
    printf '  hp-wmi event 0x20001     : %s occurrences this boot\n' "$ev_cnt"
fi
