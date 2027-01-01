"""Execution Manager: application lifecycle supervision.

Applications are registered with their dependencies and a restart policy.
``start_all`` starts them in dependency (topological) order,
``stop_all`` stops them in reverse order, and ``restart`` cycles a single
application — the behaviour a tester can trigger over diagnostics with
RoutineControl 0x31 / routine 0xFF01.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable


class AppState(Enum):
    STOPPED = "Stopped"
    STARTING = "Starting"
    RUNNING = "Running"
    STOPPING = "Stopping"
    FAILED = "Failed"


@dataclass
class AppSpec:
    name: str
    app: object  # anything with start()/stop()
    dependencies: list[str] = field(default_factory=list)
    restart_policy: str = "on_failure"  # always | on_failure | never


class CallableApp:
    """Adapt plain start/stop callables to the application interface."""

    def __init__(
        self,
        start_fn: Callable[[], None],
        stop_fn: Callable[[], None],
    ) -> None:
        self._start_fn = start_fn
        self._stop_fn = stop_fn

    def start(self) -> None:
        self._start_fn()

    def stop(self) -> None:
        self._stop_fn()


@dataclass
class _AppRecord:
    spec: AppSpec
    state: AppState = AppState.STOPPED
    restart_count: int = 0
    started_at: float | None = None
    last_error: str | None = None


class ExecutionManager:
    def __init__(self, dlt=None) -> None:
        self._dlt = dlt
        self._apps: dict[str, _AppRecord] = {}
        self._lock = threading.RLock()
        self._fault_memory = None

    def bind_fault_memory(self, fault_memory) -> None:
        self._fault_memory = fault_memory

    # -- registration -----------------------------------------------------
    def register(self, spec: AppSpec) -> None:
        with self._lock:
            if spec.name in self._apps:
                raise ValueError(f"duplicate application {spec.name}")
            self._apps[spec.name] = _AppRecord(spec=spec)

    # -- ordering -----------------------------------------------------------
    def _start_order(self) -> list[str]:
        order: list[str] = []
        visiting: set[str] = set()

        def visit(name: str) -> None:
            if name in order:
                return
            if name in visiting:
                raise ValueError(f"dependency cycle at {name}")
            if name not in self._apps:
                raise ValueError(f"unknown dependency {name}")
            visiting.add(name)
            for dep in self._apps[name].spec.dependencies:
                visit(dep)
            visiting.discard(name)
            order.append(name)

        for name in self._apps:
            visit(name)
        return order

    # -- lifecycle ----------------------------------------------------------
    def start_all(self) -> None:
        for name in self._start_order():
            self.start_app(name)

    def stop_all(self) -> None:
        for name in reversed(self._start_order()):
            self.stop_app(name)

    def start_apps(self, names) -> None:
        """Start a subset in dependency order (wake / restart)."""
        wanted = set(names)
        for name in self._start_order():
            if name in wanted:
                self.start_app(name)

    def stop_apps(self, names) -> None:
        """Stop a subset in reverse dependency order (sleep)."""
        wanted = set(names)
        for name in reversed(self._start_order()):
            if name in wanted:
                self.stop_app(name)

    def start_app(self, name: str) -> None:
        with self._lock:
            record = self._record(name)
            if record.state is AppState.RUNNING:
                return
            record.state = AppState.STARTING
            try:
                record.spec.app.start()
            except Exception as exc:  # noqa: BLE001 - supervised boundary
                record.state = AppState.FAILED
                record.last_error = str(exc)
                self._log(f"application {name} failed to start: {exc}")
                if self._fault_memory is not None:
                    self._fault_memory.report(
                        0xE10001, f"application {name}: {exc}"
                    )
                raise
            record.state = AppState.RUNNING
            record.started_at = time.monotonic()
            record.last_error = None
            self._log(f"application {name} running")

    def stop_app(self, name: str) -> None:
        with self._lock:
            record = self._record(name)
            if record.state is AppState.STOPPED:
                return
            record.state = AppState.STOPPING
            try:
                record.spec.app.stop()
            except Exception as exc:  # noqa: BLE001
                record.last_error = str(exc)
                self._log(f"application {name} failed to stop: {exc}")
            record.state = AppState.STOPPED
            self._log(f"application {name} stopped")

    def restart_app(self, name: str) -> dict:
        with self._lock:
            record = self._record(name)
            if record.spec.restart_policy == "never":
                raise RuntimeError(f"application {name} may not be restarted")
            self.stop_app(name)
            self.start_app(name)
            record.restart_count += 1
            self._log(
                f"application {name} restarted "
                f"(count={record.restart_count})"
            )
            return self.app_info(name)

    # -- introspection --------------------------------------------------------
    def _record(self, name: str) -> _AppRecord:
        if name not in self._apps:
            raise KeyError(f"unknown application {name}")
        return self._apps[name]

    def app_info(self, name: str) -> dict:
        record = self._record(name)
        return {
            "name": name,
            "state": record.state.value,
            "dependencies": list(record.spec.dependencies),
            "restart_policy": record.spec.restart_policy,
            "restart_count": record.restart_count,
            "uptime_s": (
                round(time.monotonic() - record.started_at, 3)
                if record.started_at and record.state is AppState.RUNNING
                else None
            ),
            "last_error": record.last_error,
        }

    def list_apps(self) -> list[dict]:
        return [self.app_info(name) for name in self._start_order()]

    def _log(self, message: str) -> None:
        if self._dlt:
            self._dlt.info("EMGR", message)
