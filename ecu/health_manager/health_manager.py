"""Health Manager: heartbeat supervision (watchdog) for applications.

Applications (or the Execution Manager on their behalf) report heartbeats;
a watchdog thread flags any supervised component whose heartbeat is older
than its deadline and records the event in DLT.
"""

from __future__ import annotations

import threading
import time


class HealthManager:
    def __init__(self, dlt=None, check_interval_s: float = 0.5) -> None:
        self._dlt = dlt
        self._interval = check_interval_s
        self._lock = threading.Lock()
        self._heartbeats: dict[str, dict] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._fault_memory = None

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._watchdog, name="health-watchdog", daemon=True
        )
        self._thread.start()
        if self._dlt:
            self._dlt.info("HLTH", "health manager started")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

    def bind_fault_memory(self, fault_memory) -> None:
        self._fault_memory = fault_memory

    def supervise(self, name: str, deadline_s: float = 5.0) -> None:
        with self._lock:
            self._heartbeats[name] = {
                "deadline_s": deadline_s,
                "last_seen": time.monotonic(),
                "healthy": True,
            }

    def release(self, name: str) -> None:
        """Stop supervising (e.g. a native test app that finished)."""
        with self._lock:
            self._heartbeats.pop(name, None)

    def heartbeat(self, name: str) -> None:
        with self._lock:
            entry = self._heartbeats.setdefault(
                name,
                {"deadline_s": 5.0, "last_seen": 0.0, "healthy": True},
            )
            entry["last_seen"] = time.monotonic()
            entry["healthy"] = True

    def status(self) -> dict:
        now = time.monotonic()
        with self._lock:
            return {
                name: {
                    "healthy": entry["healthy"],
                    "age_s": round(now - entry["last_seen"], 3),
                    "deadline_s": entry["deadline_s"],
                }
                for name, entry in self._heartbeats.items()
            }

    def _watchdog(self) -> None:
        while not self._stop_event.wait(self._interval):
            now = time.monotonic()
            with self._lock:
                entries = list(self._heartbeats.items())
            for name, entry in entries:
                overdue = now - entry["last_seen"] > entry["deadline_s"]
                if overdue and entry["healthy"]:
                    entry["healthy"] = False
                    if self._dlt:
                        self._dlt.error(
                            "HLTH",
                            f"heartbeat deadline missed: {name}",
                        )
                    if self._fault_memory is not None:
                        self._fault_memory.report(
                            0xE10002, f"heartbeat missed: {name}"
                        )
