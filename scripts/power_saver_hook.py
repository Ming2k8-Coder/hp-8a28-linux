#!/usr/bin/env python3
"""Root system daemon: dynamic HP ENVY x360 (8A28) profile hook.

Watches D-Bus net.hadess.PowerProfiles (0% CPU when idle):
- power-saver:
    * intel_pstate/no_turbo -> 1 (disable Turbo Boost)
    * intel_pstate/max_perf_pct -> 50 (aggressive low-power cap)
    * intel_pstate/hwp_dynamic_boost -> 0
    * pcie_aspm -> powersave
    * hp-wmi hwmon pwm1_enable -> 2 (auto)
    * intel_lpmd_control ON (E-cores 4-11 only)
- balanced:
    * intel_pstate/no_turbo -> 0
    * intel_pstate/max_perf_pct -> 100
    * intel_pstate/hwp_dynamic_boost -> 0
    * pcie_aspm -> default
    * hp-wmi hwmon pwm1_enable -> 2 (auto)
    * intel_lpmd_control AUTO
- performance:
    * intel_pstate/no_turbo -> 0 (full 4.4 GHz Turbo Boost)
    * intel_pstate/max_perf_pct -> 100
    * intel_pstate/hwp_dynamic_boost -> 1
    * pcie_aspm -> performance
    * hp-wmi hwmon pwm1_enable -> 0 (max fan, if firmware supports 0x20008/0x27)
    * intel_lpmd_control OFF (all 12 threads P+E)
"""
import glob
import signal
import subprocess
import time

running = True


def _stop(_sig, _frame):
    global running
    running = False


def write_sysfs(path: str, value: str) -> None:
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(value + "\n")
    except OSError:
        pass


def set_hp_pwm_enable(value: str) -> None:
    for h in glob.glob("/sys/devices/platform/hp-wmi/hwmon/hwmon*/pwm1_enable"):
        write_sysfs(h, value)


def get_profile() -> str:
    try:
        return subprocess.check_output(
            ["/usr/bin/powerprofilesctl", "get"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return "balanced"


def apply_profile(profile: str) -> None:
    if profile == "power-saver":
        write_sysfs("/sys/module/pcie_aspm/parameters/policy", "powersave")
        write_sysfs("/sys/devices/system/cpu/intel_pstate/no_turbo", "1")
        write_sysfs("/sys/devices/system/cpu/intel_pstate/max_perf_pct", "50")
        write_sysfs("/sys/devices/system/cpu/intel_pstate/hwp_dynamic_boost", "0")
        set_hp_pwm_enable("2")
        subprocess.run(
            ["/usr/bin/intel_lpmd_control", "ON"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    elif profile == "performance":
        write_sysfs("/sys/devices/system/cpu/intel_pstate/no_turbo", "0")
        write_sysfs("/sys/devices/system/cpu/intel_pstate/max_perf_pct", "100")
        write_sysfs("/sys/devices/system/cpu/intel_pstate/hwp_dynamic_boost", "1")
        write_sysfs("/sys/module/pcie_aspm/parameters/policy", "performance")
        set_hp_pwm_enable("0")
        subprocess.run(
            ["/usr/bin/intel_lpmd_control", "OFF"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        write_sysfs("/sys/devices/system/cpu/intel_pstate/no_turbo", "0")
        write_sysfs("/sys/devices/system/cpu/intel_pstate/max_perf_pct", "100")
        write_sysfs("/sys/devices/system/cpu/intel_pstate/hwp_dynamic_boost", "0")
        write_sysfs("/sys/module/pcie_aspm/parameters/policy", "default")
        set_hp_pwm_enable("2")
        subprocess.run(
            ["/usr/bin/intel_lpmd_control", "AUTO"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    last_profile = get_profile()
    apply_profile(last_profile)

    while running:
        try:
            proc = subprocess.Popen(
                [
                    "/usr/bin/dbus-monitor",
                    "--system",
                    "type='signal',sender='net.hadess.PowerProfiles',interface='org.freedesktop.DBus.Properties',member='PropertiesChanged'",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                if not running:
                    break
                if "ActiveProfile" in line or "power-saver" in line or "balanced" in line or "performance" in line:
                    prof = get_profile()
                    if prof and prof != last_profile:
                        apply_profile(prof)
                        last_profile = prof
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            if running:
                time.sleep(2.0)


if __name__ == "__main__":
    main()
