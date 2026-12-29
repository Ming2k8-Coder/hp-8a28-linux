#!/usr/bin/env python3
"""Zero-polling, event-driven, resume-safe Mic Mute LED daemon for HP ENVY x360 13-bf0xxx (103c:8a28).

Hardware (confirmed on ALC245, AFG node 0x01, GPIO io=3):
  - Mic Mute LED is wired to GPIO 0 (bit mask 0x01), active-high:
      SET_GPIO_MASK      |= 0x01
      SET_GPIO_DIRECTION |= 0x01
      SET_GPIO_DATA       = (cur | 0x01) when muted, (cur & ~0x01) when unmuted
  - Uses Read-Modify-Write (RMW) via `hda-verb` so GPIO 1/2 bits are never clobbered.

Permission model (verified against Linux 7.3.6 `hda_hwdep_open`):
  - Opening `/dev/snd/hwC0D0` checks `capable(CAP_SYS_RAWIO)` when
    `CONFIG_SND_DEBUG_VERBOSE` is disabled, returning `-EACCES` even when ACLs grant rw.
  - Run as a hardened systemd system service with `CapabilityBoundingSet=CAP_SYS_RAWIO`
    (see `configs/systemd/hp-8a28-micmute-led.service`), NOT via `setcap` on `hda-verb`.

Backends:
  - `alsa` (default for system service): monitors `alsactl monitor hw:<card>` and reads
    `amixer -c <card> cget name='<control>'` (default: `Dmic0 Capture Switch`).
    Works system-wide (login screen, TTYs, multi-user), 0% CPU when idle.
    Note: tracks the internal digital mic ALSA switch; it does not reflect software-only
    mute on Bluetooth/USB/virtual PipeWire sources.
  - `pipewire`: monitors `pactl subscribe` and reads `pactl get-source-mute @DEFAULT_SOURCE@`.
    Tracks Bluetooth/USB/virtual default sources as well, if run inside a session context
    that has both Pulse/PipeWire socket access and `CAP_SYS_RAWIO`.
  - `auto`: selects `pipewire` if a PipeWire/Pulse socket env var is configured and `pactl`
    is present, otherwise `alsa`.

Resume safety:
  - Monitors `org.freedesktop.login1.Manager.PrepareForSleep` on the system DBus via
    `gdbus monitor` (zero polling, stdlib-only). On `(false,)` (wake), schedules a
    non-blocking one-shot re-sync to restore GPIO 0 after codec reset/D3 resume.
"""

from __future__ import annotations

import argparse
import errno
import logging
import os
import re
import selectors
import shutil
import signal
import subprocess
import sys
import time
from typing import Optional

EX_NOPERM = 77
LOG = logging.getLogger("hp-8a28-micmute-led")

_HEX_VALUE_RE = re.compile(r"value\s*=\s*(0x[0-9a-fA-F]+|\d+)")
_AMIXER_NUMID_RE = re.compile(r"\bnumid=(\d+),")
_AMIXER_VALUES_RE = re.compile(r":\s*values=([^\s]+)")
_PACTL_MUTE_RE = re.compile(r"Mute:\s*(yes|no)\b", re.IGNORECASE)
_PACTL_EVENT_RE = re.compile(
    r"Event\s+'(change|new|remove)'\s+on\s+(source|server)\b"
)
_SLEEP_EVENT_RE = re.compile(r"PrepareForSleep\s*\(\s*(true|false)\s*,?\s*\)")


def _clean_env() -> dict[str, str]:
    """Return subprocess environment pinned to LC_ALL=C for locale-safe parsing."""
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return env


class VerbError(Exception):
    """Error issuing an HDA verb."""

    def __init__(self, message: str, *, permission_denied: bool = False) -> None:
        super().__init__(message)
        self.permission_denied = permission_denied


class AudioReadError(Exception):
    """Error reading mute state from ALSA or PipeWire."""


class LogOnceTracker:
    """Suppresses repeated identical warnings during transient error streaks."""

    def __init__(self) -> None:
        self._last_error: dict[str, str] = {}

    def warn(self, key: str, message: str) -> None:
        if self._last_error.get(key) != message:
            self._last_error[key] = message
            LOG.warning("%s", message)

    def clear(self, key: str, recovery_message: Optional[str] = None) -> None:
        if key in self._last_error:
            del self._last_error[key]
            if recovery_message:
                LOG.info("%s", recovery_message)


def _format_hex(val: int) -> str:
    return f"0x{val:02x}"


def _run_cmd(
    cmd: list[str], *, env: dict[str, str], timeout: float = 5.0
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


class HdaGpioLed:
    """Read-Modify-Write controller for a single ALC245 AFG GPIO LED bit."""

    def __init__(
        self,
        *,
        device: str,
        node: int,
        gpio_bit: int,
        active_low: bool,
        dry_run: bool,
        env: dict[str, str],
        hda_verb_bin: str,
    ) -> None:
        self.device = device
        self.node = node
        self.mask = 1 << gpio_bit
        self.active_low = active_low
        self.dry_run = dry_run
        self.env = env
        self.hda_verb_bin = hda_verb_bin

    def _verb(self, verb: str, param: int) -> int:
        cmd = [
            self.hda_verb_bin,
            self.device,
            hex(self.node),
            verb,
            hex(param),
        ]
        try:
            proc = _run_cmd(cmd, env=self.env, timeout=3.0)
        except OSError as exc:
            perm = exc.errno in (errno.EACCES, errno.EPERM)
            raise VerbError(f"failed to exec {self.hda_verb_bin}: {exc}", permission_denied=perm) from exc
        except subprocess.TimeoutExpired as exc:
            raise VerbError(f"hda-verb timed out on {verb} ({self.device})") from exc

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
            lowered = detail.lower()
            perm = "permission denied" in lowered or "operation not permitted" in lowered
            raise VerbError(f"hda-verb {verb} failed on {self.device}: {detail}", permission_denied=perm)

        match = _HEX_VALUE_RE.search(proc.stdout)
        if not match:
            raise VerbError(
                f"unexpected hda-verb output for {verb}: {proc.stdout.strip()!r}"
            )
        return int(match.group(1), 0)

    def set_muted(self, muted: bool) -> None:
        led_on = (not muted) if self.active_low else muted
        bit = self.mask
        bit_hex = _format_hex(bit)

        if self.dry_run:
            action = f"data |= {bit_hex}" if led_on else f"data &= ~{bit_hex}"
            LOG.info(
                "[dry-run] muted=%s -> led_on=%s | %s node=%s: "
                "RMW GET/SET_GPIO_MASK(|=%s), GET/SET_GPIO_DIRECTION(|=%s), GET/SET_GPIO_DATA(%s)",
                muted,
                led_on,
                self.device,
                hex(self.node),
                bit_hex,
                bit_hex,
                action,
            )
            return

        cur_mask = self._verb("GET_GPIO_MASK", 0)
        new_mask = cur_mask | bit
        if new_mask != cur_mask:
            self._verb("SET_GPIO_MASK", new_mask)

        cur_dir = self._verb("GET_GPIO_DIRECTION", 0)
        new_dir = cur_dir | bit
        if new_dir != cur_dir:
            self._verb("SET_GPIO_DIRECTION", new_dir)

        cur_data = self._verb("GET_GPIO_DATA", 0)
        new_data = (cur_data | bit) if led_on else (cur_data & ~bit)
        if new_data != cur_data:
            self._verb("SET_GPIO_DATA", new_data)

        LOG.debug(
            "applied muted=%s led_on=%s (mask=%s->%s dir=%s->%s data=%s->%s)",
            muted,
            led_on,
            hex(cur_mask),
            hex(new_mask),
            hex(cur_dir),
            hex(new_dir),
            hex(cur_data),
            hex(new_data),
        )


def _escape_amixer_name(name: str) -> str:
    return name.replace("'", "'\"'\"'")


class AlsaSourceMonitor:
    """Event-driven ALSA capture switch monitor using `alsactl monitor` + `amixer`."""

    name = "alsa"

    def __init__(
        self,
        *,
        card: str,
        control: str,
        env: dict[str, str],
        alsactl_bin: str,
        amixer_bin: str,
    ) -> None:
        self.card = card
        self.control = control
        self.env = env
        self.alsactl_bin = alsactl_bin
        self.amixer_bin = amixer_bin
        self._numid: Optional[str] = None
        self._name_re = re.compile(
            rf"(?:^|[\s,'(]){re.escape(control)}(?:$|[\s,')])"
        )

    def spawn_command(self) -> list[str]:
        ctl = self.card if ":" in self.card else f"hw:{self.card}"
        return [self.alsactl_bin, "monitor", ctl]

    def reset(self) -> None:
        self._numid = None

    def is_relevant_event(self, line: str) -> bool:
        if "REMOVE" in line or "ADD" in line:
            if self._numid is not None and f"#{self._numid} " in line:
                self._numid = None
                return True
            if self._name_re.search(line):
                self._numid = None
                return True
            return False
        if self._numid is not None and re.search(rf"#{re.escape(self._numid)}(?:\s|,|$)", line):
            return True
        return bool(self._name_re.search(line))

    def read_muted(self) -> bool:
        escaped = _escape_amixer_name(self.control)
        cmd = [self.amixer_bin, "-c", self.card, "cget", f"name='{escaped}'"]
        try:
            proc = _run_cmd(cmd, env=self.env, timeout=3.0)
        except OSError as exc:
            raise AudioReadError(f"failed to exec {self.amixer_bin}: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise AudioReadError(f"amixer timed out reading {self.control!r}") from exc

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
            raise AudioReadError(f"amixer failed for {self.control!r} on card {self.card}: {detail}")

        numid_match = _AMIXER_NUMID_RE.search(proc.stdout)
        if numid_match:
            self._numid = numid_match.group(1)

        values_match = _AMIXER_VALUES_RE.search(proc.stdout)
        if not values_match:
            raise AudioReadError(
                f"could not parse values for {self.control!r}: {proc.stdout.strip()!r}"
            )
        vals = [v.strip().lower() for v in values_match.group(1).split(",") if v.strip()]
        if not vals or any(v not in ("on", "off") for v in vals):
            raise AudioReadError(
                f"control {self.control!r} is not boolean on/off: {values_match.group(1)!r}"
            )
        # Matches snd_ctl_led follow-mute: muted only when all channels are off.
        return all(v == "off" for v in vals)


class PipeWireSourceMonitor:
    """Event-driven PipeWire/Pulse default-source mute monitor using `pactl`."""

    name = "pipewire"

    def __init__(self, *, source: str, env: dict[str, str], pactl_bin: str) -> None:
        self.source = source
        self.env = env
        self.pactl_bin = pactl_bin

    def spawn_command(self) -> list[str]:
        return [self.pactl_bin, "subscribe"]

    def reset(self) -> None:
        pass

    def is_relevant_event(self, line: str) -> bool:
        return bool(_PACTL_EVENT_RE.search(line))

    def read_muted(self) -> bool:
        cmd = [self.pactl_bin, "get-source-mute", self.source]
        try:
            proc = _run_cmd(cmd, env=self.env, timeout=3.0)
        except OSError as exc:
            raise AudioReadError(f"failed to exec {self.pactl_bin}: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise AudioReadError(f"pactl timed out reading {self.source!r}") from exc

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
            raise AudioReadError(f"pactl failed for {self.source!r}: {detail}")

        match = _PACTL_MUTE_RE.search(proc.stdout)
        if not match:
            raise AudioReadError(
                f"unexpected pactl output for {self.source!r}: {proc.stdout.strip()!r}"
            )
        return match.group(1).lower() == "yes"


class LineProcess:
    """Non-blocking line-buffered subprocess reader for selectors."""

    def __init__(self, cmd: list[str], env: dict[str, str]) -> None:
        self.cmd = cmd
        self.proc = subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        assert self.proc.stdout is not None
        assert self.proc.stderr is not None
        os.set_blocking(self.proc.stdout.fileno(), False)
        os.set_blocking(self.proc.stderr.fileno(), False)
        self._out_buf = b""
        self._err_tail = ""

    @property
    def stdout_fd(self) -> int:
        assert self.proc.stdout is not None
        return self.proc.stdout.fileno()

    @property
    def stderr_fd(self) -> int:
        assert self.proc.stderr is not None
        return self.proc.stderr.fileno()

    def read_stdout_lines(self) -> tuple[list[str], bool]:
        """Return (complete_lines, eof)."""
        try:
            chunk = os.read(self.stdout_fd, 4096)
        except BlockingIOError:
            return [], False
        except OSError:
            return [], True
        if not chunk:
            return [], True
        self._out_buf += chunk
        parts = self._out_buf.split(b"\n")
        self._out_buf = parts.pop()
        return [p.decode("utf-8", errors="replace").strip() for p in parts if p.strip()], False

    def drain_stderr(self) -> None:
        try:
            chunk = os.read(self.stderr_fd, 4096)
        except (BlockingIOError, OSError):
            return
        if chunk:
            text = chunk.decode("utf-8", errors="replace").strip()
            if text:
                self._err_tail = text.splitlines()[-1][:240]

    @property
    def last_stderr(self) -> str:
        return self._err_tail

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2.0)
        for pipe in (self.proc.stdout, self.proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass


def _select_backend(requested: str) -> str:
    if requested != "auto":
        return requested
    has_pulse_env = bool(
        os.environ.get("PULSE_SERVER") or os.environ.get("PIPEWIRE_RUNTIME_DIR")
    )
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not has_pulse_env and xdg_runtime:
        has_pulse_env = os.path.exists(os.path.join(xdg_runtime, "pulse", "native"))
    if has_pulse_env and shutil.which("pactl"):
        return "pipewire"
    return "alsa"


def _build_monitor(args: argparse.Namespace, env: dict[str, str]):
    backend = _select_backend(args.backend)
    if backend == "pipewire":
        pactl_bin = shutil.which("pactl")
        if not pactl_bin:
            raise RuntimeError("backend 'pipewire' requires `pactl` in PATH")
        return PipeWireSourceMonitor(
            source=args.source, env=env, pactl_bin=pactl_bin
        )

    alsactl_bin = shutil.which("alsactl")
    amixer_bin = shutil.which("amixer")
    if not alsactl_bin or not amixer_bin:
        raise RuntimeError("backend 'alsa' requires `alsactl` and `amixer` in PATH")
    return AlsaSourceMonitor(
        card=args.card,
        control=args.control,
        env=env,
        alsactl_bin=alsactl_bin,
        amixer_bin=amixer_bin,
    )


def _sync_once(
    monitor,
    led: HdaGpioLed,
    tracker: LogOnceTracker,
    *,
    last_muted: Optional[bool],
    force: bool,
) -> tuple[Optional[bool], bool, bool]:
    """Read mute state and apply LED if changed or forced.

    Returns (current_muted, applied_ok, permission_denied).
    """
    try:
        muted = monitor.read_muted()
        tracker.clear("read", f"recovered reading mute state via {monitor.name}")
    except AudioReadError as exc:
        tracker.warn("read", str(exc))
        return last_muted, False, False

    if not force and last_muted is not None and muted == last_muted:
        return muted, True, False

    try:
        led.set_muted(muted)
        tracker.clear("verb", f"recovered HDA GPIO LED control on {led.device}")
        return muted, True, False
    except VerbError as exc:
        if exc.permission_denied:
            LOG.error(
                "%s (kernel hda_hwdep_open requires CAP_SYS_RAWIO when "
                "CONFIG_SND_DEBUG_VERBOSE is disabled)",
                exc,
            )
            return last_muted, False, True
        tracker.warn("verb", str(exc))
        return last_muted, False, False


def _unregister_process(sel: selectors.BaseSelector, proc: Optional[LineProcess]) -> None:
    if proc is None:
        return
    for fd in (proc.stdout_fd, proc.stderr_fd):
        try:
            sel.unregister(fd)
        except (KeyError, ValueError):
            pass
    proc.stop()


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Event-driven, resume-safe ALC245 GPIO Mic Mute LED sync daemon."
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "alsa", "pipewire"),
        default="auto",
        help="Mute-state backend (default: auto; system unit uses alsa).",
    )
    parser.add_argument(
        "--device",
        default=os.environ.get("HP8A28_HDA_DEVICE", "/dev/snd/hwC0D0"),
        help="HDA hwdep device path (default: /dev/snd/hwC0D0).",
    )
    parser.add_argument(
        "--node",
        type=lambda s: int(s, 0),
        default=0x01,
        help="HDA AFG node ID (default: 0x01).",
    )
    parser.add_argument(
        "--gpio-bit",
        type=int,
        default=0,
        choices=range(0, 8),
        metavar="0..7",
        help="GPIO bit index for Mic Mute LED (default: 0 -> mask 0x01).",
    )
    parser.add_argument(
        "--active-low",
        action="store_true",
        help="Invert LED polarity (default: active-high for 103c:8a28 GPIO 0).",
    )
    parser.add_argument(
        "--card",
        default=os.environ.get("HP8A28_ALSA_CARD", "0"),
        help="ALSA card index or name for alsa backend (default: 0).",
    )
    parser.add_argument(
        "--control",
        default=os.environ.get("HP8A28_ALSA_CONTROL", "Dmic0 Capture Switch"),
        help="ALSA boolean capture switch name (default: 'Dmic0 Capture Switch').",
    )
    parser.add_argument(
        "--source",
        default=os.environ.get("HP8A28_PA_SOURCE", "@DEFAULT_SOURCE@"),
        help="Pulse/PipeWire source name for pipewire backend (default: @DEFAULT_SOURCE@).",
    )
    parser.add_argument(
        "--resume-delay",
        type=float,
        default=0.6,
        help="Seconds to wait after PrepareForSleep(false) before re-applying LED (default: 0.6).",
    )
    parser.add_argument(
        "--no-logind",
        action="store_true",
        help="Disable systemd-logind PrepareForSleep resume listener.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not invoke hda-verb; log RMW operations that would be issued.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Read mute state once, apply (or dry-run log) LED state, and exit.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s: %(message)s",
    )

    if args.resume_delay < 0:
        LOG.error("--resume-delay must be >= 0")
        return 2

    env = _clean_env()
    hda_verb_bin = shutil.which("hda-verb")
    if not args.dry_run and not hda_verb_bin:
        LOG.error("`hda-verb` not found in PATH (install alsa-tools)")
        return 1

    try:
        monitor = _build_monitor(args, env)
    except RuntimeError as exc:
        LOG.error("%s", exc)
        return 1

    led = HdaGpioLed(
        device=args.device,
        node=args.node,
        gpio_bit=args.gpio_bit,
        active_low=args.active_low,
        dry_run=args.dry_run,
        env=env,
        hda_verb_bin=hda_verb_bin or "hda-verb",
    )
    tracker = LogOnceTracker()

    if args.once:
        _, ok, perm_denied = _sync_once(
            monitor, led, tracker, last_muted=None, force=True
        )
        if perm_denied:
            return EX_NOPERM
        return 0 if ok else 1

    stop_requested = False
    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_r, False)
    os.set_blocking(wake_w, False)

    def _handle_signal(signum: int, _frame) -> None:
        nonlocal stop_requested
        stop_requested = True
        try:
            os.write(wake_w, b"\x01")
        except OSError:
            pass

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    gdbus_bin = None if args.no_logind else shutil.which("gdbus")
    if not args.no_logind and not gdbus_bin:
        LOG.warning("`gdbus` not found; resume re-sync listener disabled")

    LOG.info(
        "starting (backend=%s, device=%s, node=%s, gpio_bit=%d, active_low=%s, dry_run=%s, logind=%s)",
        monitor.name,
        led.device,
        hex(led.node),
        args.gpio_bit,
        args.active_low,
        args.dry_run,
        bool(gdbus_bin),
    )

    sel = selectors.DefaultSelector()
    sel.register(wake_r, selectors.EVENT_READ, ("wake", "ctl"))
    audio_proc: Optional[LineProcess] = None
    logind_proc: Optional[LineProcess] = None

    last_muted: Optional[bool] = None
    audio_backoff = 2.0
    logind_backoff = 2.0
    next_audio_spawn: Optional[float] = None
    next_logind_spawn: Optional[float] = 0.0 if gdbus_bin else None
    pending_sync_at: Optional[float] = None
    pending_sync_retries = 0
    force_sync = True

    def _spawn_audio() -> None:
        nonlocal audio_proc, next_audio_spawn, force_sync, pending_sync_at
        monitor.reset()
        cmd = monitor.spawn_command()
        try:
            proc = LineProcess(cmd, env)
        except OSError as exc:
            tracker.warn("audio_spawn", f"failed to start {cmd[0]}: {exc}")
            next_audio_spawn = time.monotonic() + audio_backoff
            return
        audio_proc = proc
        sel.register(proc.stdout_fd, selectors.EVENT_READ, ("audio", "out"))
        sel.register(proc.stderr_fd, selectors.EVENT_READ, ("audio", "err"))
        tracker.clear("audio_spawn", f"event monitor started: {' '.join(cmd)}")
        next_audio_spawn = None
        force_sync = True
        pending_sync_at = time.monotonic()

    def _spawn_logind() -> None:
        nonlocal logind_proc, next_logind_spawn
        assert gdbus_bin is not None
        cmd = [
            gdbus_bin,
            "monitor",
            "--system",
            "--dest",
            "org.freedesktop.login1",
            "--object-path",
            "/org/freedesktop/login1",
        ]
        try:
            proc = LineProcess(cmd, env)
        except OSError as exc:
            tracker.warn("logind_spawn", f"failed to start gdbus monitor: {exc}")
            next_logind_spawn = time.monotonic() + logind_backoff
            return
        logind_proc = proc
        sel.register(proc.stdout_fd, selectors.EVENT_READ, ("logind", "out"))
        sel.register(proc.stderr_fd, selectors.EVENT_READ, ("logind", "err"))
        tracker.clear("logind_spawn", "systemd-logind PrepareForSleep listener active")
        next_logind_spawn = None

    _spawn_audio()
    if gdbus_bin:
        _spawn_logind()

    exit_code = 0
    try:
        while not stop_requested:
            now = time.monotonic()

            if audio_proc is None and next_audio_spawn is not None and now >= next_audio_spawn:
                _spawn_audio()
            if (
                gdbus_bin
                and logind_proc is None
                and next_logind_spawn is not None
                and now >= next_logind_spawn
            ):
                _spawn_logind()

            if pending_sync_at is not None and now >= pending_sync_at:
                pending_sync_at = None
                last_muted, ok, perm_denied = _sync_once(
                    monitor, led, tracker, last_muted=last_muted, force=force_sync
                )
                if perm_denied:
                    exit_code = EX_NOPERM
                    break
                if ok:
                    force_sync = False
                    pending_sync_retries = 0
                elif pending_sync_retries < 2:
                    # Bounded one-shot retry for transient suspend/resume/boot races.
                    pending_sync_retries += 1
                    pending_sync_at = time.monotonic() + (1.5 * pending_sync_retries)

            # Compute next one-shot deadline (None => block indefinitely at 0% CPU).
            deadlines = [
                d
                for d in (pending_sync_at, next_audio_spawn, next_logind_spawn)
                if d is not None
            ]
            timeout = None if not deadlines else max(0.0, min(deadlines) - time.monotonic())

            try:
                events = sel.select(timeout=timeout)
            except InterruptedError:
                continue

            for key, _mask in events:
                kind, stream = key.data
                if kind == "wake":
                    try:
                        os.read(wake_r, 64)
                    except OSError:
                        pass
                    continue
                proc = audio_proc if kind == "audio" else logind_proc
                if proc is None:
                    continue

                if stream == "err":
                    proc.drain_stderr()
                    continue

                lines, eof = proc.read_stdout_lines()
                if lines:
                    if kind == "audio":
                        audio_backoff = 2.0
                        if any(monitor.is_relevant_event(line) for line in lines):
                            last_muted, ok, perm_denied = _sync_once(
                                monitor,
                                led,
                                tracker,
                                last_muted=last_muted,
                                force=force_sync,
                            )
                            if perm_denied:
                                exit_code = EX_NOPERM
                                stop_requested = True
                                break
                            if ok:
                                force_sync = False
                                pending_sync_retries = 0
                            elif pending_sync_retries < 2:
                                pending_sync_retries += 1
                                pending_sync_at = time.monotonic() + (
                                    1.5 * pending_sync_retries
                                )
                    else:
                        logind_backoff = 2.0
                        for line in lines:
                            match = _SLEEP_EVENT_RE.search(line)
                            if match and match.group(1) == "false":
                                LOG.info(
                                    "system resumed; scheduling LED re-sync in %.2fs",
                                    args.resume_delay,
                                )
                                force_sync = True
                                pending_sync_retries = 0
                                pending_sync_at = time.monotonic() + args.resume_delay

                if eof and not stop_requested:
                    proc.drain_stderr()
                    detail = proc.last_stderr or "unexpected EOF"
                    _unregister_process(sel, proc)
                    if kind == "audio":
                        audio_proc = None
                        tracker.warn(
                            "audio_eof",
                            f"{monitor.name} monitor exited ({detail}); retrying in {audio_backoff:.0f}s",
                        )
                        next_audio_spawn = time.monotonic() + audio_backoff
                        audio_backoff = min(audio_backoff * 2.0, 30.0)
                    else:
                        logind_proc = None
                        tracker.warn(
                            "logind_eof",
                            f"gdbus monitor exited ({detail}); retrying in {logind_backoff:.0f}s",
                        )
                        next_logind_spawn = time.monotonic() + logind_backoff
                        logind_backoff = min(logind_backoff * 2.0, 30.0)
    finally:
        _unregister_process(sel, audio_proc)
        _unregister_process(sel, logind_proc)
        try:
            sel.unregister(wake_r)
        except (KeyError, ValueError):
            pass
        for fd in (wake_r, wake_w):
            try:
                os.close(fd)
            except OSError:
                pass
        sel.close()

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
