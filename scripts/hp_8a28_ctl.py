#!/usr/bin/env python3
"""Clean Linux CLI wrapper for verified HP ENVY x360 13-bf0xxx (8A28) controls.

Uses verified BIOS F.37 ACPI methods via acpi_call (/proc/acpi/call) plus
standard Linux sysfs / powerprofilesctl / intel_lpmd_control interfaces.
"""
import argparse
import os
import subprocess
import sys

ACPI_CALL = "/proc/acpi/call"
CHARGE_MODES = {
    "normal": "0x0000",
    "hold": "0x0100",
    "limit": "0x0200",
    "inhibit": "0x0500",
}


def acpi_exec(expr: str) -> str:
    if not os.path.exists(ACPI_CALL):
        subprocess.run(["modprobe", "acpi_call"], stderr=subprocess.DEVNULL)
    if not os.path.exists(ACPI_CALL):
        raise RuntimeError("/proc/acpi/call not available (load acpi_call with sudo)")
    with open(ACPI_CALL, "w", encoding="utf-8") as f:
        f.write(expr)
    with open(ACPI_CALL, "r", encoding="utf-8") as f:
        return f.read().strip().rstrip("\x00")


def read_sysfs(path: str, default: str = "N/A") -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return default


def cmd_status(_args) -> int:
    prof = subprocess.check_output(
        ["powerprofilesctl", "get"], text=True, stderr=subprocess.DEVNULL
    ).strip()
    bat_status = read_sysfs("/sys/class/power_supply/BAT1/status")
    bat_cap = read_sysfs("/sys/class/power_supply/BAT1/capacity")
    pwr_uw = read_sysfs("/sys/class/power_supply/BAT1/power_now", "0")
    pwr_w = int(pwr_uw) / 1_000_000 if pwr_uw.isdigit() else 0.0
    no_turbo = read_sysfs("/sys/devices/system/cpu/intel_pstate/no_turbo")
    max_pct = read_sysfs("/sys/devices/system/cpu/intel_pstate/max_perf_pct")
    cpuset = read_sysfs("/sys/fs/cgroup/user.slice/cpuset.cpus.effective")
    aspm = read_sysfs("/sys/module/pcie_aspm/parameters/policy")

    print(f"Profile   : {prof}")
    print(f"Battery   : {bat_status} {bat_cap}% ({pwr_w:.2f} W)")
    print(f"CPU       : no_turbo={no_turbo} max_perf_pct={max_pct}% cpuset={cpuset}")
    print(f"PCIe ASPM : {aspm}")

    if os.geteuid() == 0:
        try:
            print(f"GBCO      : {acpi_exec(r'\_SB.WMID.GBCO')}")
        except Exception as e:
            print(f"GBCO      : error ({e})")
    else:
        print("GBCO      : run with sudo to query ACPI \\_SB.WMID.GBCO")
    return 0


def cmd_charge(args) -> int:
    if os.geteuid() != 0:
        print("Error: charge control requires root (run with sudo).", file=sys.stderr)
        return 1
    if args.mode == "get":
        print(acpi_exec(r"\_SB.WMID.GBCO"))
        return 0
    code = CHARGE_MODES[args.mode]
    res = acpi_exec(rf"\_SB.WMID.SBCO {code}")
    print(f"SBCO({code}) [{args.mode}] -> {res}")
    print(f"GBCO -> {acpi_exec(r'\_SB.WMID.GBCO')}")
    return 0


def cmd_ecore(args) -> int:
    if os.geteuid() != 0:
        print("Error: intel_lpmd_control requires root (run with sudo).", file=sys.stderr)
        return 1
    return subprocess.call(["/usr/bin/intel_lpmd_control", args.state.upper()])


def cmd_profile(args) -> int:
    return subprocess.call(["powerprofilesctl", "set", args.name])


def main() -> int:
    p = argparse.ArgumentParser(description="HP ENVY x360 13-bf0xxx (8A28) Linux control CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("status", help="Show power, battery, CPU, and ACPI GBCO status")
    sp.set_defaults(func=cmd_status)

    sc = sub.add_parser("charge", help="Control battery charging via ACPI \\_SB.WMID.SBCO/GBCO")
    sc.add_argument("mode", choices=["get", "normal", "hold", "limit", "inhibit"])
    sc.set_defaults(func=cmd_charge)

    se = sub.add_parser("ecore", help="Control intel_lpmd E-core steering")
    se.add_argument("state", choices=["on", "off", "auto"])
    se.set_defaults(func=cmd_ecore)

    spr = sub.add_parser("profile", help="Switch power-profiles-daemon profile")
    spr.add_argument("name", choices=["power-saver", "balanced", "performance"])
    spr.set_defaults(func=cmd_profile)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
