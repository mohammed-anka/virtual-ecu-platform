"""Test output: full execution log, JUnit XML, per-test-case data.

Every run writes under the output folder (default
``system_tests/output/``, override ``--ecu-output-dir`` /
``ECU_OUTPUT_DIR``)::

    output/
      execution.log            full log: framework + test logging,
                               print statements, results, tracebacks
      junit.xml                JUnit XML results
      test_cases_data/
        tests/test_platform.py/TestPlatform/test_ecu_booted.../
          execution.log        split log for this one test case
          result.json          outcome/duration/node id
        ...                    one folder tree per pytest node id

The per-test folder tree is built from the pytest node id, so a
failure is analysed from its own folder without searching the
full log.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

logger = logging.getLogger("ecu.output")

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def node_id_to_path(node_id: str) -> Path:
    """Map a pytest node id to a folder tree (relative path).

    ``tests/test_platform.py::TestPlatform::test_x[param]`` ->
    ``tests/test_platform.py/TestPlatform/test_x-param``
    """
    parts = []
    for part in node_id.split("::"):
        for piece in part.split("/"):
            clean = _UNSAFE.sub("-", piece).strip("-") or "_"
            parts.append(clean)
    return Path(*parts)


class TestOutputRecorder:
    """Writes execution.log and per-test-case split logs."""

    def __init__(self, output_dir: str | Path) -> None:
        self.output_dir = Path(output_dir)
        self.test_cases_dir = self.output_dir / "test_cases_data"
        self.execution_log = self.output_dir / "execution.log"
        self.junit_xml = self.output_dir / "junit.xml"
        self._handler: logging.Handler | None = None
        self._started = time.time()

    def start(self, header: str = "") -> None:
        self.test_cases_dir.mkdir(parents=True, exist_ok=True)
        self.execution_log.write_text("", encoding="utf-8")
        handler = logging.FileHandler(
            self.execution_log, mode="a", encoding="utf-8"
        )
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
        ))
        root = logging.getLogger()
        root.setLevel(logging.DEBUG)
        root.addHandler(handler)
        self._handler = handler
        self._started = time.time()
        self.write_line("=" * 72)
        self.write_line("virtual ECU system tests - execution log")
        if header:
            self.write_line(header)
        self.write_line("=" * 72)

    def write_line(self, line: str = "") -> None:
        if self._handler is not None:
            self._handler.flush()
        with open(self.execution_log, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def test_case_dir(self, node_id: str) -> Path:
        return self.test_cases_dir / node_id_to_path(node_id)

    def record_report(self, report) -> None:
        """Append one phase report to full + per-test logs."""
        folder = self.test_case_dir(report.nodeid)
        folder.mkdir(parents=True, exist_ok=True)
        lines = [
            f"--- {report.nodeid} [{report.when}] "
            f"{report.outcome.upper()} "
            f"({getattr(report, 'duration', 0.0):.3f}s) ---"
        ]
        for title, content in getattr(report, "sections", []):
            if content.strip():
                lines.append(f"[{title}]")
                lines.append(content.rstrip())
        if report.failed and getattr(report, "longreprtext", ""):
            lines.append("[traceback]")
            lines.append(report.longreprtext.rstrip())
        text = "\n".join(lines) + "\n"
        with open(folder / "execution.log", "a",
                  encoding="utf-8") as fh:
            fh.write(text)
        self.write_line(text.rstrip())
        if report.when == "call" or (
            report.when == "setup" and report.skipped
        ):
            result = {
                "node_id": report.nodeid,
                "outcome": report.outcome,
                "duration_s": round(
                    getattr(report, "duration", 0.0), 3
                ),
            }
            (folder / "result.json").write_text(
                json.dumps(result, indent=2) + "\n",
                encoding="utf-8",
            )

    def finish(self, summary: str = "") -> None:
        elapsed = time.time() - self._started
        self.write_line("=" * 72)
        self.write_line(
            f"finished in {elapsed:.1f}s {summary}".rstrip()
        )
        if self._handler is not None:
            logging.getLogger().removeHandler(self._handler)
            self._handler.close()
            self._handler = None
