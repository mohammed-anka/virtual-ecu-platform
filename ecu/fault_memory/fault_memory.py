"""Fault Memory: DTC storage for the virtual ECU (AUTOSAR DEM style).

Applications report faults by DTC code; the fault memory keeps the
ISO 14229 status byte, occurrence counter and first/last-seen
information, persists confirmed DTCs via Persistency, and serves
them to the Diagnostic Manager for UDS 0x19 / 0x14.

Developers add or change DTCs in ``DTC_CATALOG`` below (mirror the
codes tester-side in ``framework/config.py`` ``DTC_CODES``).

Status byte bits (ISO 14229):
    0x01 testFailed
    0x02 testFailedThisOperationCycle
    0x04 pendingDTC
    0x08 confirmedDTC
    0x10 testNotCompletedSinceLastClear
    0x20 testFailedSinceLastClear
    0x40 testNotCompletedThisOperationCycle
    0x80 warningIndicatorRequested
"""

from __future__ import annotations

import threading
import time

# Developer-editable DTC catalog: code -> name/description.
DTC_CATALOG: dict[int, dict] = {
    0xE10001: {
        "name": "application_crash",
        "description": "Adaptive application crashed / failed to start",
    },
    0xE10002: {
        "name": "health_check_failed",
        "description": "Health manager heartbeat deadline missed",
    },
    0xE20001: {
        "name": "nm_invalid_payload",
        "description": "Invalid NM payload received",
    },
    0xE20002: {
        "name": "nm_keepalive_lost",
        "description": "NM keep-alive lost, ECU went to sleep",
    },
    0xE30001: {
        "name": "native_app_failed",
        "description": "Native test application failed",
    },
    0xE40001: {
        "name": "security_access_failed",
        "description": "Diagnostic SecurityAccess wrong key",
    },
}

STATUS_AVAILABILITY_MASK = 0xFF
DTC_FORMAT_ISO_14229 = 0x01

_STATUS_REPORTED = 0x01 | 0x02 | 0x04 | 0x08 | 0x20  # 0x2F
_STATUS_HEALED = 0x02 | 0x08 | 0x20  # 0x2A


class FaultMemory:
    """Adaptive application: DTC fault memory."""

    def __init__(self, persistency=None, dlt=None) -> None:
        self._persistency = persistency
        self._dlt = dlt
        self._lock = threading.Lock()
        self._dtcs: dict[int, dict] = {}

    # -- lifecycle ------------------------------------------------------
    def start(self) -> None:
        if self._persistency is not None:
            stored = self._persistency.get("fault_memory", {}) or {}
            with self._lock:
                for code_hex, entry in stored.items():
                    try:
                        code = int(code_hex, 16)
                    except (TypeError, ValueError):
                        continue
                    if code in DTC_CATALOG and isinstance(entry, dict):
                        self._dtcs[code] = entry
        if self._dlt:
            self._dlt.info(
                "DEM",
                f"fault memory ready, {len(self._dtcs)} stored DTC(s)",
            )

    def stop(self) -> None:
        self._persist()

    # -- reporting ------------------------------------------------------
    def report(self, code: int, detail: str = "") -> dict:
        """Report a fault occurrence; sets confirmed status 0x2F."""
        if code not in DTC_CATALOG:
            raise ValueError(f"unknown DTC 0x{code:06X}")
        now = time.time()
        with self._lock:
            entry = self._dtcs.get(code)
            if entry is None:
                entry = {
                    "code": code,
                    "name": DTC_CATALOG[code]["name"],
                    "status": _STATUS_REPORTED,
                    "occurrences": 0,
                    "first_seen": now,
                    "last_seen": now,
                    "detail": detail,
                }
                self._dtcs[code] = entry
            entry["status"] = _STATUS_REPORTED
            entry["occurrences"] += 1
            entry["last_seen"] = now
            if detail:
                entry["detail"] = detail
            snapshot = dict(entry)
        self._persist()
        if self._dlt:
            self._dlt.error(
                "DEM",
                f"DTC 0x{code:06X} {snapshot['name']} reported "
                f"(occurrence {snapshot['occurrences']}) {detail}",
            )
        return snapshot

    def heal(self, code: int) -> None:
        """Fault no longer present: testFailed/pending bits clear."""
        with self._lock:
            entry = self._dtcs.get(code)
            if entry is not None:
                entry["status"] = _STATUS_HEALED
        self._persist()

    # -- UDS support ----------------------------------------------------
    def dtcs_by_status_mask(self, mask: int) -> list[dict]:
        with self._lock:
            return [
                dict(entry)
                for entry in sorted(
                    self._dtcs.values(), key=lambda e: e["code"]
                )
                if entry["status"] & mask
            ]

    def supported_dtcs(self) -> list[dict]:
        """Whole catalog with current status (0x00 when not stored)."""
        with self._lock:
            return [
                {
                    "code": code,
                    "name": info["name"],
                    "status": self._dtcs.get(code, {}).get("status", 0),
                }
                for code, info in sorted(DTC_CATALOG.items())
            ]

    def extended_data(self, code: int) -> dict | None:
        if code not in DTC_CATALOG:
            return None
        with self._lock:
            entry = self._dtcs.get(code)
            result = {
                "code": f"0x{code:06X}",
                "name": DTC_CATALOG[code]["name"],
                "description": DTC_CATALOG[code]["description"],
                "status": entry["status"] if entry else 0,
                "occurrences": entry["occurrences"] if entry else 0,
                "first_seen": entry["first_seen"] if entry else None,
                "last_seen": entry["last_seen"] if entry else None,
                "detail": entry["detail"] if entry else "",
            }
        return result

    def clear(self, group: int) -> bool:
        """ClearDiagnosticInformation: 0xFFFFFF = all, else one DTC.

        Returns False for an unknown group/DTC.
        """
        with self._lock:
            if group == 0xFFFFFF:
                cleared = len(self._dtcs)
                self._dtcs.clear()
            elif group in DTC_CATALOG:
                cleared = 1 if self._dtcs.pop(group, None) else 0
            else:
                return False
        self._persist()
        if self._dlt:
            self._dlt.info(
                "DEM", f"fault memory cleared group 0x{group:06X} "
                f"({cleared} DTC(s))"
            )
        return True

    def status(self) -> dict:
        with self._lock:
            return {
                "stored_dtcs": len(self._dtcs),
                "dtcs": [
                    {
                        "code": f"0x{entry['code']:06X}",
                        "name": entry["name"],
                        "status": entry["status"],
                        "occurrences": entry["occurrences"],
                        "detail": entry["detail"],
                    }
                    for entry in sorted(
                        self._dtcs.values(), key=lambda e: e["code"]
                    )
                ],
                "catalog": [
                    {"code": f"0x{code:06X}", "name": info["name"]}
                    for code, info in sorted(DTC_CATALOG.items())
                ],
            }

    def _persist(self) -> None:
        if self._persistency is None:
            return
        with self._lock:
            stored = {
                f"{code:06X}": dict(entry)
                for code, entry in self._dtcs.items()
            }
        self._persistency.set("fault_memory", stored)
