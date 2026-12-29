#!/usr/bin/env python3
"""Root system daemon: dynamic HP ENVY x360 (8A28) profile hook.

Watches D-Bus net.hadess.PowerProfiles (0% CPU when idle):
- power-saver:
    * intel_pstate: no_turbo=1, max_perf_pct=50, hwp_dynamic_boost=0
    * Iris Xe GPU: rps_max/boost_freq_mhz=300 (RP1)
    * Intel IPF: workload_type=battery_life, tcc_offset=15 (85°C)
    * RAPL PL1/PL2: 9W / 12W
    * pcie_aspm: powersave
    * intel_lpmd_control ON (E-cores 4-11 only)
- balanced:
    * intel_pstate: no_turbo=0, max_perf_pct=100, hwp_dynamic_boost=0
    * Iris Xe GPU: rps_max/boost_freq_mhz=850 (RP0)
    * Intel IPF: workload_type=none, tcc_offset=5 (95°C)
    * RAPL PL1/PL2: 15W / 25W
    * pcie_aspm: default
    * intel_lpmd_control AUTO
- performance:
    * intel_pstate: no_turbo=0, max_perf_pct=100, hwp_dynamic_boost=1
    * Iris Xe GPU: rps_max/boost_freq_mhz=850 (RP0)
    * Intel IPF: workload_type=sustained, tcc_offset=2 (98°C)
    * RAPL PL1/PL2: 25W / 29W
    * pcie_aspm: performance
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


def set_gpu_max(mhz: str) -> None:
    for p in (
        "/sys/class/drm/card1/gt/gt0/rps_max_freq_mhz",
        "/sys/class/drm/card1/gt/gt0/rps_boost_freq_mhz",
    ):
        write_sysfs(p, mhz)


def set_rapl(pl1_uw: str, pl2_uw: str) -> None:
    for base in (
        "/sys/class/powercap/intel-rapl:0",
        "/sys/class/powercap/intel-rapl-mmio:0",
    ):
        write_sysfs(f"{base}/constraint_0_power_limit_uw", pl1_uw)
        write_sysfs(f"{base}/constraint_1_power_limit_uw", pl2_uw)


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
    ipf = "/sys/bus/pci/devices/0000:00:04.0"
    if profile == "power-saver":
        write_sysfs("/sys/module/pcie_aspm/parameters/policy", "powersave")
        write_sysfs("/sys/devices/system/cpu/intel_pstate/no_turbo", "1")
        write_sysfs("/sys/devices/system/cpu/intel_pstate/max_perf_pct", "50")
        write_sysfs("/sys/devices/system/cpu/intel_pstate/hwp_dynamic_boost", "0")
        set_gpu_max("300")
        set_rapl("9000000", "12000000")
        write_sysfs(f"{ipf}/tcc_offset_degree_celsius", "15")
        write_sysfs(f"{ipf}/workload_request/workload_type", "battery_life")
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
        set_gpu_max("850")
        set_rapl("25000000", "29000000")
        write_sysfs(f"{ipf}/tcc_offset_degree_celsius", "2")
        write_sysfs(f"{ipf}/workload_request/workload_type", "sustained")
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
        set_gpu_max("850")
        set_rapl("15000000", "25000000")
        write_sysfs(f"{ipf}/tcc_offset_degree_celsius", "5")
        write_sysfs(f"{ipf}/workload_request/workload_type", "none")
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
