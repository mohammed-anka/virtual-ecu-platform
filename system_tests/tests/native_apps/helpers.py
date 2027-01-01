"""Shared helpers for the native_apps test cases."""

import json
import struct
from clients.diagnostic_client import NegativeResponse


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
