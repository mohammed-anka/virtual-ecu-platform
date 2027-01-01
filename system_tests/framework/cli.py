"""Small ITF-style command line for the ECU test framework.

    python -m framework validate [--target PROFILE]
    python -m framework plan     [--target PROFILE] [--json]
    python -m framework doctor   [--target PROFILE]
    python -m framework up       [--target docker|local]
    python -m framework down     [--target docker]
    python -m framework test     [--target PROFILE] [-- pytest args]

``validate``/``plan`` touch nothing (ITF: nothing before ``up``
touches hardware).  ``up``/``down`` manage the docker-compose
target; a ``local`` ECU started by ``up`` is left running and its
pid is printed (stop it with Ctrl-C in that terminal or ``kill``).
``test`` is bring-up + pytest + teardown via the pytest fixtures.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from framework.targets import (
    EcuTarget,
    TargetConfigError,
    resolve_target,
)

SYSTEM_TESTS = Path(__file__).resolve().parents[1]


def _resolve(args) -> object:
    return resolve_target(
        args.target, host=args.host, keep_target=args.keep
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="framework")
    parser.add_argument(
        "command",
        choices=["validate", "plan", "doctor", "up", "down", "test"],
    )
    parser.add_argument(
        "--target", default=None,
        help="profile: external (default), docker, local, remote",
    )
    parser.add_argument("--host", default=None, help="ECU host/IP")
    parser.add_argument("--keep", action="store_true",
                        help="leave the target running after test")
    parser.add_argument("--json", action="store_true",
                        help="plan as JSON")
    args, pytest_args = parser.parse_known_args(argv)
    args.pytest_args = pytest_args
    try:
        config = _resolve(args)
    except TargetConfigError as exc:
        print(f"invalid target: {exc}", file=sys.stderr)
        return 2

    if args.command == "validate":
        print(f"target {config.profile!r} is valid: "
              f"{config.host} diag={config.diag_port} "
              f"someip={config.someip_port} sd={config.sd_port} "
              f"capabilities={sorted(config.capabilities)}")
        return 0
    if args.command == "plan":
        plan = config.plan()
        if args.json:
            print(json.dumps(plan, indent=2))
        else:
            print(f"target: {plan['profile']} "
                  f"({plan['description']})")
            for i, step in enumerate(plan["steps"], 1):
                print(f"  {i}. {step}")
        return 0
    if args.command == "doctor":
        ok = True
        print(f"python: {sys.version.split()[0]}")
        pytest_ok = shutil.which("pytest") or _has_pytest()
        print(f"pytest: {'ok' if pytest_ok else 'MISSING'}")
        ok &= bool(pytest_ok)
        if config.lifecycle == "docker-compose":
            docker_ok = shutil.which("docker") is not None
            print(f"docker: {'ok' if docker_ok else 'MISSING'}")
            ok &= docker_ok
        try:
            target = EcuTarget(config)
            target.nm().send_valid()  # wake if asleep
            state = target.wait_ready(timeout=10)
            print(f"ecu probe: Running ({state})")
        except Exception as exc:  # noqa: BLE001
            print(f"ecu probe: not reachable ({exc})")
        return 0 if ok else 1
    if args.command == "up":
        target = EcuTarget(config).bring_up()
        print(f"target {config.profile!r} up at {config.host} "
              f"(plain DoIP :{config.diag_port})")
        if config.lifecycle == "local-process" and target._process:
            print(f"local ECU pid {target._process.pid}; "
                  "it keeps running after this command")
        return 0
    if args.command == "down":
        if config.lifecycle != "docker-compose":
            print("down only manages the docker target; "
                  "external/remote ECUs are not ours to stop",
                  file=sys.stderr)
            return 2
        EcuTarget(config).teardown(force=True)
        print("docker target down")
        return 0
    if args.command == "test":
        extra = list(args.pytest_args)
        if extra and extra[0] == "--":
            extra = extra[1:]
        cmd = [
            sys.executable, "-m", "pytest",
            f"--ecu-target={config.profile}",
        ]
        if args.host:
            cmd.append(f"--ecu-host={args.host}")
        if args.keep:
            cmd.append("--ecu-keep-target")
        cmd += extra
        return subprocess.run(cmd, cwd=SYSTEM_TESTS).returncode
    return 2  # pragma: no cover


def _has_pytest() -> bool:
    try:
        import pytest  # noqa: F401
    except ImportError:
        return False
    return True


if __name__ == "__main__":
    raise SystemExit(main())
