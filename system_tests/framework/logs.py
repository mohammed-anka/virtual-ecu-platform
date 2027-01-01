"""DLT log capture/query, the role ITF's DLT plugin provides.

Our ECU exposes DLT-style records over diagnostics (DID 0xF102,
latest 50) instead of a DLT daemon wire protocol, so capture is a
snapshot/diff over that DID: take a baseline before the test, then
ask what appeared during it, filtered by context/level/text.
"""

from __future__ import annotations


def _key(record: dict) -> tuple:
    return (
        record.get("timestamp_s"),
        record.get("context"),
        record.get("level"),
        record.get("message"),
    )


def filter_logs(
    records,
    *,
    context: str | None = None,
    level: str | None = None,
    contains: str | None = None,
) -> list:
    out = []
    for record in records:
        if context and record.get("context") != context:
            continue
        if level and record.get("level") != level:
            continue
        if contains and contains not in str(record.get("message", "")):
            continue
        out.append(record)
    return out


class DltLogCapture:
    """Baseline + diff capture over a target's ``dlt_logs()`` role."""

    def __init__(self, target):
        self._target = target
        self.baseline: list = []
        self.captured: list = []

    def start(self) -> "DltLogCapture":
        self.baseline = self._target.dlt_logs()
        return self

    def stop(self) -> list:
        seen = {_key(r) for r in self.baseline}
        self.captured = [
            r for r in self._target.dlt_logs() if _key(r) not in seen
        ]
        return self.captured

    def query(self, **filters) -> list:
        """Captured records (after stop) matching the filters."""
        return filter_logs(self.captured, **filters)

    def assert_contains(self, contains: str, **filters) -> dict:
        matches = self.query(contains=contains, **filters)
        if not matches:
            raise AssertionError(
                f"no DLT record containing {contains!r} captured; "
                f"captured={self.captured!r}"
            )
        return matches[0]
