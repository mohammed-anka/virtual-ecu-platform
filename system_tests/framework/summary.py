"""Test-result summary for the GitHub Actions job summary.

Reads the JUnit XML written to ``output/junit.xml`` and prints
total / passed / failed / error / skipped counts.  In GitHub
Actions the same summary is appended to ``$GITHUB_STEP_SUMMARY``
so it shows at the end of the execution page, with the output
folder (execution.log, junit.xml, test_cases_data/) available as
the ``system-test-results`` artifact for analysis.

    python -m framework.summary output/junit.xml
"""

from __future__ import annotations

import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def summarize(junit_path: str | Path) -> dict:
    """Counts + failed/error test names from a JUnit XML file."""
    root = ET.parse(junit_path).getroot()
    suites = [root] if root.tag == "testsuite" else list(
        root.iter("testsuite")
    )
    total = failures = errors = skipped = 0
    duration = 0.0
    failed_tests: list[str] = []
    error_tests: list[str] = []
    tests: list[dict] = []
    for suite in suites:
        total += int(suite.get("tests", 0))
        failures += int(suite.get("failures", 0))
        errors += int(suite.get("errors", 0))
        skipped += int(suite.get("skipped", 0))
        duration += float(suite.get("time", 0.0))
    for case in root.iter("testcase"):
        name = f"{case.get('classname', '')}::{case.get('name', '')}"
        if case.find("failure") is not None:
            result = "failed"
            failed_tests.append(name)
        elif case.find("error") is not None:
            result = "error"
            error_tests.append(name)
        elif case.find("skipped") is not None:
            result = "skipped"
        else:
            result = "passed"
        tests.append({
            "name": name,
            "result": result,
            "duration_s": round(float(case.get("time", 0.0)), 3),
        })
    return {
        "total": total,
        "passed": total - failures - errors - skipped,
        "failed": failures,
        "errors": errors,
        "skipped": skipped,
        "duration_s": round(duration, 2),
        "failed_tests": failed_tests,
        "error_tests": error_tests,
        "tests": tests,
    }


def render_markdown(summary: dict) -> str:
    lines = [
        "## System test results",
        "",
        "| Total | Passed | Failed | Errors | Skipped | Duration |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
        f"| {summary['total']} | {summary['passed']} | "
        f"{summary['failed']} | {summary['errors']} | "
        f"{summary['skipped']} | {summary['duration_s']}s |",
        "",
        "### Test cases",
        "",
        "| # | Test | Result | Duration |",
        "| ---: | --- | --- | ---: |",
    ]
    icons = {
        "passed": "✅ passed",
        "failed": "❌ failed",
        "error": "⚠️ error",
        "skipped": "⏭️ skipped",
    }
    for index, test in enumerate(summary.get("tests", []), 1):
        name = test["name"].replace("|", "\\|")
        lines.append(
            f"| {index} | `{name}` | "
            f"{icons.get(test['result'], test['result'])} | "
            f"{test['duration_s']}s |"
        )
    lines += [
        "",
        "Output folder (`execution.log`, `junit.xml`, "
        "`test_cases_data/` per-test logs) is in the "
        "**system-test-results** artifact of this run.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    junit_path = Path(args[0]) if args else Path("output/junit.xml")
    if not junit_path.exists():
        message = (
            "## System test results\n\n"
            f"No JUnit results found at `{junit_path}` "
            "(tests may not have run).\n"
        )
        print(message)
        _append_step_summary(message)
        return 0
    summary = summarize(junit_path)
    markdown = render_markdown(summary)
    print(markdown)
    print(
        f"TOTAL={summary['total']} PASSED={summary['passed']} "
        f"FAILED={summary['failed']} ERRORS={summary['errors']} "
        f"SKIPPED={summary['skipped']}"
    )
    _append_step_summary(markdown)
    return 0


def _append_step_summary(markdown: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(markdown)


if __name__ == "__main__":
    raise SystemExit(main())
