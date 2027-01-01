"""Native App Manager: on-target native test payloads.

Discovers native test applications installed under a directory
(default ``/opt/ecu/native_apps``, env ``ECU_NATIVE_APPS_DIR``), each
in its own subfolder with a ``manifest.json`` (see ``native_apps/``
in the repository). A manifest declares the app name, entry binary,
supported targets, parameter ranges and safety limits, and is
stamped at build time with ``built_target`` {os, arch}.

Why a separate component instead of the Execution Manager: platform
applications are in-process Python objects with start()/stop();
native payloads are external subprocesses with manifests, target
compatibility checks, parameter caps, timeouts and captured results.
The Execution Manager still supervises this manager as a platform
application; this manager supervises the payload processes.

Safety rules enforced here, regardless of tester input:
  * manifest built_target must match the running platform os/arch
  * parameters are validated against the manifest ranges (and the
    binary re-checks its own hard caps)
  * one instance per app; hard timeout = duration + grace, then kill
  * start/stop require extended session + SecurityAccess unlock
    (enforced by the Diagnostic Manager, RoutineControl 0xFF10)

State per app: idle -> running -> finished | failed | stopped.
The last run's result JSON (last JSON line on the app's stdout),
exit code and stderr tail are kept for DID 0xF104 readback.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import threading
import time
from pathlib import Path

# Parameter name -> CLI flag passed to the native binary.
PARAM_FLAGS = {
    "duration_sec": "--duration-sec",
    "threads": "--threads",
    "intensity_percent": "--intensity-percent",
}
TIMEOUT_GRACE_SEC = 10.0
STOP_GRACE_SEC = 3.0


class NativeAppError(Exception):
    """Base error; ``nrc`` is the UDS negative response code to use."""

    nrc = 0x22  # conditionsNotCorrect


class UnknownNativeApp(NativeAppError):
    nrc = 0x31  # requestOutOfRange


class IncompatibleNativeApp(NativeAppError):
    nrc = 0x22  # conditionsNotCorrect


class NativeAppAlreadyRunning(NativeAppError):
    nrc = 0x22  # conditionsNotCorrect


class InvalidNativeAppParameters(NativeAppError):
    nrc = 0x31  # requestOutOfRange


def _normalise_arch(machine: str) -> str:
    machine = machine.lower()
    if machine in ("x86_64", "amd64"):
        return "x86_64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    return machine


def _normalise_os(system: str) -> str:
    system = system.lower()
    if system.startswith("linux"):
        return "linux"
    if system.startswith("qnx"):
        return "qnx"
    return system


class _NativeAppRecord:
    def __init__(self, manifest: dict, directory: Path) -> None:
        self.manifest = manifest
        self.directory = directory
        self.state = "idle"  # idle|running|finished|failed|stopped
        self.process: subprocess.Popen | None = None
        self.result: dict | None = None
        self.exit_code: int | None = None
        self.stderr_tail: str = ""
        self.started_at: float | None = None
        self.parameters: dict = {}
        self.run_count = 0
        self.last_error: str | None = None
        self.stop_requested = False


class NativeAppManager:
    def __init__(
        self,
        apps_dir: str = "/opt/ecu/native_apps",
        platform_os: str | None = None,
        platform_arch: str | None = None,
        dlt=None,
        health=None,
    ) -> None:
        self._apps_dir = Path(apps_dir)
        self.platform_os = _normalise_os(platform_os or platform.system())
        self.platform_arch = _normalise_arch(
            platform_arch or platform.machine()
        )
        self._dlt = dlt
        self._health = health
        self._fault_memory = None
        self._records: dict[str, _NativeAppRecord] = {}
        self._lock = threading.RLock()
        self._running = False

    def bind_fault_memory(self, fault_memory) -> None:
        self._fault_memory = fault_memory

    # -- lifecycle (Execution Manager application interface) ----------
    def start(self) -> None:
        self._running = True
        apps = self.discover()
        self._log(
            f"native app manager up: platform "
            f"{self.platform_os}/{self.platform_arch}, "
            f"{len(apps)} app(s) in {self._apps_dir}"
        )

    def stop(self) -> None:
        self._running = False
        with self._lock:
            records = list(self._records.values())
        for record in records:
            if record.state == "running":
                self._terminate(record)
        self._log("native app manager stopped")

    # -- discovery ------------------------------------------------------
    def discover(self) -> list[dict]:
        """Rescan the apps directory; return app info dicts."""
        found: dict[str, _NativeAppRecord] = {}
        if self._apps_dir.is_dir():
            for manifest_path in sorted(
                self._apps_dir.glob("*/manifest.json")
            ):
                try:
                    manifest = json.loads(
                        manifest_path.read_text(encoding="utf-8")
                    )
                except (OSError, ValueError) as exc:
                    self._log(
                        f"ignoring bad manifest {manifest_path}: {exc}"
                    )
                    continue
                name = manifest.get("name")
                if not name:
                    continue
                with self._lock:
                    existing = self._records.get(name)
                if existing is not None:
                    existing.manifest = manifest
                    existing.directory = manifest_path.parent
                    found[name] = existing
                else:
                    found[name] = _NativeAppRecord(
                        manifest, manifest_path.parent
                    )
        with self._lock:
            # Keep records for apps that vanished while running so
            # their result stays readable; drop idle ghosts.
            for name, record in self._records.items():
                if name not in found and record.state == "running":
                    found[name] = record
            self._records = found
        return [self._info(record) for record in found.values()]

    def _compatible(self, manifest: dict) -> bool:
        built = manifest.get("built_target") or {}
        if built:
            return (
                _normalise_os(str(built.get("os", ""))) == self.platform_os
                and _normalise_arch(str(built.get("arch", "")))
                == self.platform_arch
            )
        # Unstamped manifest (hand-installed): fall back to the
        # declared supported targets.
        return any(
            _normalise_os(str(t.get("os", ""))) == self.platform_os
            and _normalise_arch(str(t.get("arch", "")))
            == self.platform_arch
            for t in manifest.get("supported_targets", [])
        )

    def _info(self, record: _NativeAppRecord) -> dict:
        manifest = record.manifest
        return {
            "name": manifest.get("name"),
            "version": manifest.get("version"),
            "description": manifest.get("description"),
            "entry": manifest.get("entry"),
            "built_target": manifest.get("built_target"),
            "supported_targets": manifest.get("supported_targets", []),
            "compatible": self._compatible(manifest),
            "state": record.state,
            "parameters": record.parameters,
            "result": record.result,
            "exit_code": record.exit_code,
            "run_count": record.run_count,
            "last_error": record.last_error,
        }

    def status(self) -> dict:
        """DID 0xF104 payload: platform + every installed app."""
        return {
            "platform": {
                "os": self.platform_os,
                "arch": self.platform_arch,
            },
            "apps_dir": str(self._apps_dir),
            "apps": self.discover(),
        }

    # -- start / stop -----------------------------------------------------
    def _record(self, name: str) -> _NativeAppRecord:
        self.discover()
        with self._lock:
            record = self._records.get(name)
        if record is None:
            raise UnknownNativeApp(f"unknown native app {name!r}")
        return record

    def _validate_parameters(
        self, record: _NativeAppRecord, parameters: dict
    ) -> dict:
        declared = record.manifest.get("parameters", {})
        validated: dict = {}
        for key, value in parameters.items():
            if key not in declared:
                raise InvalidNativeAppParameters(
                    f"unknown parameter {key!r} for "
                    f"{record.manifest.get('name')}"
                )
            spec = declared[key]
            if spec.get("type") == "integer":
                if not isinstance(value, int) or isinstance(value, bool):
                    raise InvalidNativeAppParameters(
                        f"parameter {key} must be an integer"
                    )
                if "min" in spec and value < spec["min"]:
                    raise InvalidNativeAppParameters(
                        f"parameter {key}={value} below min {spec['min']}"
                    )
                if "max" in spec and value > spec["max"]:
                    raise InvalidNativeAppParameters(
                        f"parameter {key}={value} above max {spec['max']}"
                    )
            validated[key] = value
        for key, spec in declared.items():
            if key not in validated and "default" in spec:
                validated[key] = spec["default"]
        return validated

    def start_app(self, name: str, parameters: dict | None = None) -> dict:
        record = self._record(name)
        with self._lock:
            if record.state == "running":
                raise NativeAppAlreadyRunning(
                    f"native app {name} is already running"
                )
            if not self._compatible(record.manifest):
                built = record.manifest.get("built_target")
                raise IncompatibleNativeApp(
                    f"native app {name} built for {built}, platform is "
                    f"{self.platform_os}/{self.platform_arch}"
                )
            validated = self._validate_parameters(
                record, parameters or {}
            )
            entry = record.manifest.get("entry") or name
            binary = record.directory / entry
            if not binary.is_file() or not os.access(binary, os.X_OK):
                record.state = "failed"
                record.last_error = f"entry binary not executable: {binary}"
                raise IncompatibleNativeApp(record.last_error)
            argv = [str(binary)]
            for key in sorted(validated):
                flag = PARAM_FLAGS.get(key)
                if flag:
                    argv += [flag, str(validated[key])]
            self._log(f"starting native app {name}: {' '.join(argv)}")
            try:
                process = subprocess.Popen(
                    argv,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            except OSError as exc:
                record.state = "failed"
                record.last_error = str(exc)
                raise IncompatibleNativeApp(
                    f"cannot execute {binary}: {exc}"
                ) from exc
            record.process = process
            record.state = "running"
            record.result = None
            record.exit_code = None
            record.stderr_tail = ""
            record.last_error = None
            record.stop_requested = False
            record.parameters = validated
            record.started_at = time.monotonic()
            record.run_count += 1
            if self._health:
                self._health.supervise(f"native:{name}", deadline_s=5.0)
                self._health.heartbeat(f"native:{name}")
            threading.Thread(
                target=self._monitor,
                args=(record, validated),
                name=f"native-{name}",
                daemon=True,
            ).start()
            return self._info(record)

    def stop_app(self, name: str) -> dict:
        record = self._record(name)
        with self._lock:
            if record.state != "running":
                raise NativeAppError(
                    f"native app {name} is not running "
                    f"(state={record.state})"
                )
            record.stop_requested = True
        self._terminate(record)
        return self._info(record)

    def app_status(self, name: str) -> dict:
        return self._info(self._record(name))

    # -- process supervision ------------------------------------------------
    def _terminate(self, record: _NativeAppRecord) -> None:
        process = record.process
        if process is None or process.poll() is not None:
            return
        process.terminate()  # SIGTERM: payload stops gracefully
        try:
            process.wait(timeout=STOP_GRACE_SEC)
        except subprocess.TimeoutExpired:
            self._log(
                f"native app {record.manifest.get('name')} ignored "
                f"SIGTERM, killing"
            )
            process.kill()
            process.wait(timeout=STOP_GRACE_SEC)

    def _monitor(
        self, record: _NativeAppRecord, parameters: dict
    ) -> None:
        process = record.process
        assert process is not None
        name = record.manifest.get("name")
        duration = parameters.get("duration_sec", 60)
        timeout = float(duration) + TIMEOUT_GRACE_SEC
        stdout = ""
        stderr = ""
        timed_out = False
        deadline = time.monotonic() + timeout
        while True:
            if self._health:
                self._health.heartbeat(f"native:{name}")
            try:
                stdout, stderr = process.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    timed_out = True
                    self._log(
                        f"native app {name} exceeded {timeout:.0f}s "
                        f"hard timeout, killing"
                    )
                    process.kill()
                    stdout, stderr = process.communicate()
                    break
        with self._lock:
            record.exit_code = process.returncode
            record.stderr_tail = (stderr or "")[-500:]
            record.result = self._parse_result(stdout or "")
            if timed_out:
                record.state = "failed"
                record.last_error = "hard timeout exceeded, killed"
            elif record.stop_requested:
                record.state = "stopped"
            elif process.returncode == 0:
                record.state = "finished"
            else:
                record.state = "failed"
                record.last_error = (
                    record.stderr_tail.strip().splitlines()[-1]
                    if record.stderr_tail.strip()
                    else f"exit code {process.returncode}"
                )
            record.process = None
            if self._health:
                release = getattr(self._health, "release", None)
                if release:
                    release(f"native:{name}")
            self._log(
                f"native app {name} {record.state} "
                f"(exit={record.exit_code}, result={record.result})"
            )
            if record.state == "failed" and self._fault_memory:
                self._fault_memory.report(
                    0xE30001,
                    f"native app {name} failed: {record.last_error}",
                )

    @staticmethod
    def _parse_result(stdout: str) -> dict | None:
        for line in reversed(stdout.strip().splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    parsed = json.loads(line)
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    return parsed
        return None

    def _log(self, message: str) -> None:
        if self._dlt:
            self._dlt.info("NAPP", message)
