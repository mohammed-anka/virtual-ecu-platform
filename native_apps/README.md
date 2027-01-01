# Native test applications (on-target payloads)

Low-level native (C) test applications that execute **on the ECU** —
for example `cpu_burnout`, a CPU load generator. A tester triggers
them over diagnostics (RoutineControl `0xFF10`) and reads results
via DID `0xF104`; the load itself runs on target, compiled for the
target OS/architecture.

## Folder rules

- This folder is **not** `system_tests/` (that is the tester side,
  running outside the ECU over Ethernet) and **not** `ecu/` (that is
  product platform software). Native payloads are test software with
  their own lifecycle and safety rules.
- Payloads ship only in **test images**:
  `docker build --build-arg INCLUDE_NATIVE_TEST_APPS=1` (default for
  this platform's image). A production image sets it to `0`.
- Every app has hard safety caps in the binary **and** server-side
  in the ECU Native App Manager. Start/stop require extended
  diagnostic session + SecurityAccess unlock.
- Portable C11 + pthreads only. OS specifics go in `common/`
  (guarded `__linux__` / `__QNX__`), never in app logic.

## Layout

```
native_apps/
├── CMakeLists.txt          # builds all apps, packaging function
├── CMakePresets.json       # linux-x86_64, linux-arm64, qnx-arm64
├── cmake/toolchains/       # one toolchain file per target
├── common/                 # timing, affinity, JSON result helpers
├── tools/package.py        # stamps manifest with built target
└── cpu_burnout/
    ├── main.c
    ├── CMakeLists.txt
    └── manifest.json       # name, entry, targets, params, safety
```

## Build, package, deploy, trigger

```bash
# 1. Build for a target (preset = target OS/arch)
cd native_apps
cmake --preset linux-x86_64
cmake --build --preset linux-x86_64
cmake --install build/linux-x86_64 --prefix build/linux-x86_64/dist
# -> build/linux-x86_64/dist/cpu_burnout/{cpu_burnout,manifest.json}
#    manifest.json is stamped: "built_target": {"os":"linux","arch":"x86_64"}

# 2a. Deploy in the ECU image (multi-stage Dockerfile does this):
docker build -f image/Dockerfile --build-arg INCLUDE_NATIVE_TEST_APPS=1 .

# 2b. Or deploy to a local ECU process:
ECU_NATIVE_APPS_DIR=$PWD/build/linux-x86_64/dist \
  ECU_BIND_HOST=127.0.0.1 ECU_ADVERTISED_HOST=127.0.0.1 \
  python3 -m ecu.main        # from the repository root

# 3. Trigger from pytest (tester side) — see
#    system_tests/tests/test_native_apps.py
```

The ECU Native App Manager (`ecu/native_app_manager/`) discovers
apps under `ECU_NATIVE_APPS_DIR` (default `/opt/ecu/native_apps`),
checks each manifest's `built_target` against the running platform
(`ECU_PLATFORM_OS`/`ECU_PLATFORM_ARCH`, defaulting to the host), and
refuses incompatible binaries with a clear diagnostic error instead
of an exec-format failure. One instance per app; hard timeout
(duration + 10 s) then kill; SIGTERM stop with kill escalation;
result JSON, exit code and state readable via DID `0xF104`.

## Targets

| Preset | Compiler | Notes |
| --- | --- | --- |
| `linux-x86_64` | host `cc` | Native; Docker ECU on amd64. CI smoke-runs the binary. |
| `linux-arm64` | `aarch64-linux-gnu-gcc` | Cross; CI verifies ELF arch. Install: `sudo apt install gcc-aarch64-linux-gnu`. Optional sysroot via `-DNATIVE_SYSROOT=...`. |
| `qnx-arm64` | QNX SDP `qcc -Vgcc_ntoaarch64le` | Requires the licence-gated QNX SDP; source `qnxsdp-env.sh` so `QNX_HOST`/`QNX_TARGET` are set. Without it, configure fails with a clear message — never a silently mislabelled binary. |

Payloads are **statically linked by default**
(`-DNATIVE_STATIC_LINK=OFF` to change): no libc version coupling
between build sysroot and target rootfs, at the cost of larger
binaries. CI builds the linux-x86_64 + linux-arm64 matrix on every
PR; the QNX preset is documented-only until an SDP is available.

## cpu_burnout

```
cpu_burnout --duration-sec 2 --threads 1 --intensity-percent 50
{"app":"cpu_burnout","status":"finished","duration_sec":2.000,
 "threads":1,"intensity_percent":50,"iterations":112333,
 "cpu_time_sec":1.106}
```

Caps: duration 1–60 s, threads 1–64 (further capped at online
CPUs), intensity 1–100 % duty cycle in 10 ms slices. SIGTERM stops
gracefully with `"status":"stopped"`.

## Adding an app

1. Create `native_apps/<app>/` with `main.c`, `CMakeLists.txt`
   (`add_executable` + `native_app_package(<app>)`) and
   `manifest.json` (declare `supported_targets`, `parameters` with
   min/max/default, `safety` limits).
2. Add `add_subdirectory(<app>)` to the top-level `CMakeLists.txt`.
3. Emit exactly one JSON result line on stdout at exit; honour
   SIGTERM; enforce your own hard caps in the binary.
4. Add system tests in `system_tests/tests/` driving it through
   RoutineControl `0xFF10` / DID `0xF104`, and update the docs
   (see `docs/extending.md`).

## QNX migration notes

If the ECU moves from Linux/Docker to QNX: sources, manifests,
CMake presets and the pytest tester stay unchanged. You add the
SDP toolchain build, package payloads into a QNX IFS image instead
of a Docker image, and set `ECU_PLATFORM_OS=qnx`. The Native App
Manager's manifest target check then rejects Linux binaries and
accepts `qnx/arm64` ones. Affinity uses the QNX runmask shim in
`common/`; everything else is POSIX. Note the SDP is
licence-gated, unlike the free Linux stack, so QNX builds cannot
run in the current public CI.
