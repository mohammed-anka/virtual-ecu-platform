"""Shared helpers for the network_management test cases."""

import time


def _wait_running(diagnostic_manager, timeout=15.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            state = diagnostic_manager.ecu_state()
            if state.get("state") == "Running":
                return state
            last = state
        except Exception as exc:  # noqa: BLE001 - ECU waking up
            last = exc
            diagnostic_manager.close()
        time.sleep(0.3)
    raise AssertionError(f"ECU did not return to Running: {last}")
