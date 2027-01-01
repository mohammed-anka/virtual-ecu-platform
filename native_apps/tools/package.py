#!/usr/bin/env python3
"""Stamp a native app manifest with the built target and install it.

Called from CMake install (see native_app_package() in the top-level
CMakeLists.txt). Copies the source manifest into the dist directory,
adding:

    "built_target": {"os": ..., "arch": ...}
    "built_with":   {"preset": "<os>-<arch>"}

The ECU Native App Manager refuses to start a binary whose
built_target does not match the running platform, so a wrong-arch
payload fails loudly at start time instead of with exec-format errors.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", required=True)
    parser.add_argument("--source-manifest", required=True)
    parser.add_argument("--dist-dir", required=True)
    parser.add_argument("--target-os", required=True)
    parser.add_argument("--target-arch", required=True)
    args = parser.parse_args()

    source = pathlib.Path(args.source_manifest)
    manifest = json.loads(source.read_text(encoding="utf-8"))
    if manifest.get("name") != args.app:
        print(
            f"package.py: manifest name {manifest.get('name')!r} "
            f"!= app {args.app!r}",
            file=sys.stderr,
        )
        return 1
    supported = {
        (t.get("os"), t.get("arch"))
        for t in manifest.get("supported_targets", [])
    }
    if (args.target_os, args.target_arch) not in supported:
        print(
            f"package.py: {args.app} does not declare support for "
            f"{args.target_os}/{args.target_arch} "
            f"(supported: {sorted(supported)})",
            file=sys.stderr,
        )
        return 1

    manifest["built_target"] = {
        "os": args.target_os,
        "arch": args.target_arch,
    }
    manifest["built_with"] = {
        "preset": f"{args.target_os}-{args.target_arch}"
    }
    dist = pathlib.Path(args.dist_dir)
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"packaged {args.app} for {args.target_os}/{args.target_arch} "
        f"-> {dist}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
