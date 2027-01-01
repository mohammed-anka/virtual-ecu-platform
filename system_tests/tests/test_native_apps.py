"""On-target native test apps (cpu_burnout) via diagnostics.

The payload runs ON the ECU; the tester only triggers it through
RoutineControl 0xFF10 and reads state/results via DID 0xF104.
Start/stop require extended session + SecurityAccess unlock, and
parameter caps are enforced server-side (duration 1..60 s,
threads 1..64, intensity 1..100 %).
"""

import json
import struct

import pytest

from clients.diagnostic_client import NegativeResponse

pytestmark = [
    pytest.mark.native,
    pytest.mark.requires_capability("diagnostics", "native_apps"),
    pytest.mark.test_properties(test_type="integration"),
]


def _unlock(diag):
    diag.set_session(0x03)  # extended session
    diag.security_unlock()


def _stop_quietly(diag, name="cpu_burnout"):
    try:
        _unlock(diag)
        diag.stop_native_app(name)
        diag.wait_native_app(name, timeout=10)
    except Exception:
        pass


def test_native_app_list_contains_cpu_burnout(diag, native_cpu_burnout):
    status = diag.native_apps()
    assert status["platform"]["os"] in ("linux", "qnx")
    assert native_cpu_burnout["compatible"] is True
    assert native_cpu_burnout["built_target"] == status["platform"]
    assert native_cpu_burnout["state"] in (
        "idle",
        "finished",
        "failed",
        "stopped",
    )


def test_native_app_start_requires_security_unlock(
    diag, native_cpu_burnout
):
    diag.set_session(0x03)  # extended, but still locked
    with pytest.raises(NegativeResponse) as excinfo:
        diag.start_native_app("cpu_burnout", duration_sec=1)
    assert excinfo.value.nrc == 0x33  # securityAccessDenied


def test_cpu_burnout_short_run_finishes_with_result(
    diag, native_cpu_burnout
):
    _unlock(diag)
    started = diag.start_native_app(
        "cpu_burnout", duration_sec=2, threads=1, intensity_percent=50
    )
    assert started["state"] == "running"
    finished = diag.wait_native_app("cpu_burnout", timeout=20)
    assert finished["state"] == "finished", finished
    assert finished["exit_code"] == 0
    result = finished["result"]
    assert result["app"] == "cpu_burnout"
    assert result["status"] == "finished"
    assert result["threads"] == 1
    assert result["intensity_percent"] == 50
    assert result["iterations"] > 0
    assert 1.5 <= result["duration_sec"] <= 4.0
    assert result["cpu_time_sec"] > 0


def test_native_app_results_routine(diag, native_cpu_burnout):
    _unlock(diag)
    diag.start_native_app(
        "cpu_burnout", duration_sec=1, threads=1, intensity_percent=25
    )
    diag.wait_native_app("cpu_burnout", timeout=20)
    info = diag.native_app_status("cpu_burnout")
    assert info["state"] == "finished"
    assert info["result"]["status"] == "finished"
    assert info["run_count"] >= 1


def test_cpu_burnout_stop_longer_run(diag, native_cpu_burnout):
    _unlock(diag)
    diag.start_native_app(
        "cpu_burnout", duration_sec=30, threads=1, intensity_percent=100
    )
    try:
        running = diag.native_app_status("cpu_burnout")
        assert running["state"] == "running"
        diag.stop_native_app("cpu_burnout")
        stopped = diag.wait_native_app("cpu_burnout", timeout=10)
        assert stopped["state"] == "stopped", stopped
        assert stopped["result"]["status"] == "stopped"
        assert stopped["result"]["duration_sec"] < 30
    finally:
        _stop_quietly(diag)


def test_native_app_already_running_rejected(diag, native_cpu_burnout):
    _unlock(diag)
    diag.start_native_app(
        "cpu_burnout", duration_sec=10, threads=1, intensity_percent=10
    )
    try:
        with pytest.raises(NegativeResponse) as excinfo:
            diag.start_native_app("cpu_burnout", duration_sec=1)
        assert excinfo.value.nrc == 0x22  # conditionsNotCorrect
    finally:
        _stop_quietly(diag)


def test_native_app_unknown_name_rejected(diag, native_cpu_burnout):
    _unlock(diag)
    with pytest.raises(NegativeResponse) as excinfo:
        diag.start_native_app("no_such_app", duration_sec=1)
    assert excinfo.value.nrc == 0x31  # requestOutOfRange


def test_native_app_parameter_caps_enforced(diag, native_cpu_burnout):
    _unlock(diag)
    for params in (
        {"duration_sec": 9999},  # above 60 s hard cap
        {"duration_sec": 0},
        {"threads": 10000},  # above 64 hard cap
        {"intensity_percent": 0},
        {"intensity_percent": 101},
        {"bogus_parameter": 1},
    ):
        with pytest.raises(NegativeResponse) as excinfo:
            diag.start_native_app("cpu_burnout", **params)
        assert excinfo.value.nrc == 0x31, params
    # Nothing was started by the rejected requests.
    assert diag.native_app_status("cpu_burnout")["state"] != "running"


def test_native_app_malformed_options_rejected(diag, native_cpu_burnout):
    _unlock(diag)
    request = (
        bytes([0x31, 0x01])
        + struct.pack(">H", 0xFF10)
        + json.dumps({"duration_sec": 1}).encode()  # missing "app"
    )
    with pytest.raises(NegativeResponse) as excinfo:
        diag.request(request)
    assert excinfo.value.nrc == 0x13  # incorrectMessageLengthOrInvalidFormat
