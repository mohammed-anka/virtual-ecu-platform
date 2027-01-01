"""Change-aware CI planning: run only what a change can break.

Rules (project decision, 2027-01-01):

- Docs / agent docs / other non-target files only -> no execution.
  The required checks still report (as a no-op) so branch
  protection stays satisfiable; nothing is built or tested.
- Test changes -> the targeted suites for the touched test files /
  clients.  A tester can always request a specific suite manually
  (workflow_dispatch ``suite`` input), which overrides detection.
- ECU code (``ecu/``), image, workflow, or test-framework core
  changes -> everything: lint, native matrix, full system tests.
  ECU changes are major by definition.
- Native payload code -> native matrix + native suite.
- Draft PRs -> no execution until marked ready for review.
- Unknown paths -> everything (fail safe, never silently skip).

The workflow's ``changes`` job feeds the changed-file list here and
consumes the outputs; keeping the logic in Python makes it unit
testable offline instead of buried in YAML.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

MANUAL_SUITES = {
    "all": ("all", ""),
    "diagnostics": ("targeted", "diagnostics"),
    "platform": ("targeted", "platform"),
    "someip": ("targeted", "someip"),
    "sd": ("targeted", "sd"),
    "native": ("targeted", "native"),
    "framework": ("targeted", "framework"),
    "ssh": ("targeted", "ssh"),
    "nm": ("targeted", "nm"),
    "offline": ("offline", "offline"),
    "none": ("none", ""),
}

# Each test case is its own file + class under a suite folder:
# system_tests/tests/<suite>/test_<case>.py
TEST_DIR_MARKERS = {
    "system_tests/tests/diagnostics/": {"diagnostics"},
    "system_tests/tests/platform/": {"platform"},
    "system_tests/tests/someip_and_sd/": {"someip", "sd"},
    "system_tests/tests/native_apps/": {"native"},
    "system_tests/tests/framework_tests/": {"framework"},
    "system_tests/tests/ssh/": {"ssh"},
    "system_tests/tests/network_management/": {"nm"},
}
TEST_FILE_MARKERS = {
    "system_tests/clients/diagnostic_client.py": {
        "diagnostics", "platform", "native",
    },
    "system_tests/clients/someip_client.py": {"someip"},
    "system_tests/clients/sd_client.py": {"sd", "someip"},
}

DOC_SUFFIXES = (".md", ".rst", ".txt")
DOC_FILES = {"LICENSE", ".gitignore", ".gitattributes"}


def _is_docs(path: str) -> bool:
    return (
        path in DOC_FILES
        or path.startswith("docs/")
        or path.endswith(DOC_SUFFIXES)
    )


def _is_major(path: str) -> bool:
    """Changes that can affect everything: run the full pipeline."""
    return (
        path.startswith(("ecu/", "image/", ".github/"))
        or path.startswith("system_tests/framework/")
        or path in {
            "system_tests/conftest.py",
            "system_tests/pytest.ini",
            "system_tests/requirements.txt",
            "system_tests/clients/__init__.py",
        }
    )


def classify(
    files,
    *,
    manual_suite: str | None = None,
    draft: bool = False,
) -> dict:
    """Return the CI plan for a changed-file list (or manual request)."""
    files = [f.strip() for f in files if f and f.strip()]

    if manual_suite:
        if manual_suite not in MANUAL_SUITES:
            raise ValueError(
                f"unknown suite {manual_suite!r}; "
                f"expected one of {sorted(MANUAL_SUITES)}"
            )
        mode, marker = MANUAL_SUITES[manual_suite]
        reason = f"manual request: suite={manual_suite}"
    elif draft:
        mode, marker, reason = "none", "", "draft PR: no execution"
    elif not files:
        mode, marker, reason = (
            "all", "", "no changed-file list: fail safe, run all",
        )
    elif any(_is_major(f) for f in files):
        major = [f for f in files if _is_major(f)]
        mode, marker = "all", ""
        reason = f"major change ({major[0]}): run everything"
    elif all(_is_docs(f) for f in files):
        mode, marker = "none", ""
        reason = "docs/non-target changes only: no execution"
    else:
        markers: set = set()
        native_code = False
        unknown = []
        for path in files:
            if _is_docs(path):
                continue
            if path.startswith("native_apps/"):
                native_code = True
                markers.add("native")
            elif path in TEST_FILE_MARKERS:
                markers |= TEST_FILE_MARKERS[path]
            elif any(
                path.startswith(prefix) for prefix in TEST_DIR_MARKERS
            ):
                for prefix, dir_markers in TEST_DIR_MARKERS.items():
                    if path.startswith(prefix):
                        markers |= dir_markers
            else:
                unknown.append(path)
        if unknown:
            mode, marker = "all", ""
            reason = f"unknown path ({unknown[0]}): fail safe, run all"
        else:
            mode = "targeted"
            marker = " or ".join(sorted(markers))
            reason = (
                "native payload change: matrix + native suite"
                if native_code
                else f"test change: targeted suites ({marker})"
            )
            return _plan(mode, marker, reason, native_code=native_code)

    return _plan(mode, marker, reason)


def _plan(mode: str, marker: str, reason: str,
          native_code: bool = False) -> dict:
    native_selected = mode == "all" or "native" in marker.split(" or ")
    return {
        "mode": mode,
        "marker": marker,
        "reason": reason,
        "run_lint": mode != "none",
        "run_native_matrix": bool(
            mode == "all" or native_code
            or (mode == "targeted" and marker == "native"
                and "manual" in reason)
        ),
        "need_ecu": mode in ("all", "targeted"),
        "include_native_apps": native_selected,
        "require_native_apps": native_selected,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="ci_plan")
    parser.add_argument("--manual-suite", default="")
    parser.add_argument("--draft", action="store_true")
    parser.add_argument(
        "--files", default="",
        help="newline-separated changed files (default: stdin)",
    )
    args = parser.parse_args(argv)
    files = (
        args.files.splitlines() if args.files
        else sys.stdin.read().splitlines()
    )
    plan = classify(
        files,
        manual_suite=args.manual_suite or None,
        draft=args.draft,
    )
    print(json.dumps(plan, indent=2))
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as fh:
            for key, value in plan.items():
                if isinstance(value, bool):
                    value = str(value).lower()
                fh.write(f"{key}={value}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
