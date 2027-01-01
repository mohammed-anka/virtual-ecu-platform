"""Run evidence: structured results a person (or CI) can read.

Modelled on ITF's evidence artifacts (``evidence.html`` /
``evidence.json`` in a run directory, with ``none`` / ``standard`` /
``full`` levels).  JUnit XML stays the machine-readable CI format;
evidence adds the target plan, per-test markers/capabilities and
traceability properties next to the outcomes, in one place.
"""

from __future__ import annotations

import html
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

ARTIFACT_LEVELS = ("none", "standard", "full")


@dataclass
class TestRecord:
    __test__ = False  # not a pytest test class

    nodeid: str
    outcome: str  # passed / failed / skipped / error
    duration_s: float = 0.0
    markers: list = field(default_factory=list)
    capabilities: list = field(default_factory=list)
    properties: dict = field(default_factory=dict)
    message: str = ""

    def as_dict(self) -> dict:
        return {
            "nodeid": self.nodeid,
            "outcome": self.outcome,
            "duration_s": round(self.duration_s, 3),
            "markers": self.markers,
            "capabilities": self.capabilities,
            "properties": self.properties,
            "message": self.message,
        }


@dataclass
class EvidenceRecorder:
    plan: dict
    level: str = "standard"
    records: list = field(default_factory=list)
    events: list = field(default_factory=list)
    started_at: float = field(default_factory=time.time)

    def record(self, record: TestRecord) -> None:
        self.records.append(record)
        self.events.append(
            {"event": "test_finished", **record.as_dict()}
        )

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        for record in self.records:
            counts[record.outcome] = counts.get(record.outcome, 0) + 1
        return {
            "total": len(self.records),
            "passed": counts.get("passed", 0),
            "failed": counts.get("failed", 0) + counts.get("error", 0),
            "skipped": counts.get("skipped", 0),
            "duration_s": round(time.time() - self.started_at, 3),
        }

    def as_dict(self) -> dict:
        return {
            "target_plan": self.plan,
            "summary": self.summary(),
            "tests": [r.as_dict() for r in self.records],
        }

    def write(self, directory: str | Path) -> list[Path]:
        """Write artifacts for the configured level; return paths."""
        if self.level == "none":
            return []
        out = Path(directory)
        out.mkdir(parents=True, exist_ok=True)
        written = []
        evidence_json = out / "evidence.json"
        evidence_json.write_text(
            json.dumps(self.as_dict(), indent=2) + "\n"
        )
        written.append(evidence_json)
        evidence_html = out / "evidence.html"
        evidence_html.write_text(self._html())
        written.append(evidence_html)
        if self.level == "full":
            plan_json = out / "plan.json"
            plan_json.write_text(
                json.dumps(self.plan, indent=2) + "\n"
            )
            written.append(plan_json)
            events = out / "events.jsonl"
            events.write_text(
                "".join(json.dumps(e) + "\n" for e in self.events)
            )
            written.append(events)
        return written

    def _html(self) -> str:
        summary = self.summary()
        rows = "\n".join(
            "<tr>"
            f"<td>{html.escape(r.outcome)}</td>"
            f"<td><code>{html.escape(r.nodeid)}</code></td>"
            f"<td>{r.duration_s:.2f}s</td>"
            f"<td>{html.escape(', '.join(r.capabilities))}</td>"
            f"<td>{html.escape(', '.join(r.markers))}</td>"
            "</tr>"
            for r in self.records
        )
        plan = html.escape(json.dumps(self.plan, indent=2))
        return (
            "<!DOCTYPE html>\n<html><head><meta charset='utf-8'>"
            "<title>Virtual ECU system-test evidence</title></head>"
            "<body><h1>Virtual ECU system-test evidence</h1>"
            f"<p>{summary['passed']} passed, {summary['failed']} "
            f"failed, {summary['skipped']} skipped, "
            f"{summary['total']} total, "
            f"{summary['duration_s']}s</p>"
            "<h2>Target plan</h2>"
            f"<pre>{plan}</pre>"
            "<h2>Tests</h2><table border='1' cellspacing='0' "
            "cellpadding='4'><tr><th>Outcome</th><th>Test</th>"
            "<th>Duration</th><th>Capabilities</th><th>Markers</th>"
            f"</tr>{rows}</table></body></html>\n"
        )
