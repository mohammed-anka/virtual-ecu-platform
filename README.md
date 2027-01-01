# Virtual ECU Platform

An AUTOSAR Adaptive–flavoured **virtual ECU** that runs as a Linux
(Docker) image, plus a **pytest system-test framework** that tests it
over ethernet/IP — the same way a tester talks to a real ECU on a
vehicle network. Push to GitHub and the Actions workflow builds the ECU
image, boots it on a fixed IP, and runs the full system-test suite
against it.

```
                 vehicle ethernet (docker bridge 172.28.0.0/24)
   ┌──────────────────────┐                    ┌────────────────────────────┐
   │  pytest system tests │   DoIP  tcp+udp    │  Virtual ECU 172.28.0.10   │
   │  (tester)            │ ─────────────────► │                            │
   │                      │   SOME/IP   udp    │  Execution Manager         │
   │  clients/            │ ─────────────────► │  State Manager             │
   │   diagnostic_client  │   SOME/IP-SD udp   │  SOME/IP app (VehicleSvc)  │
   │   someip_client      │ ─────────────────► │  SOME/IP-SD                │
   │   sd_client          │                    │  Diagnostic Manager (DoIP)  │
   └──────────────────────┘                    │  DLT Manager               │
                                               │  Health Manager            │
                                               │  Persistency               │
                                               └────────────────────────────┘
```

## Repository layout

| Path | What |
| --- | --- |
| `ecu/` | ECU software, one package per platform component |
| `ecu/execution_manager/` | Starts/stops/restarts apps in dependency order, restart policies |
| `ecu/state_manager/` | ECU state machine: Off → Startup → Running → Update/Shutdown |
| `ecu/someip/` | SOME/IP application (VehicleService) with real binary header |
| `ecu/someip_sd/` | SOME/IP-SD Offer/Find/Subscribe, service registry with TTL |
| `ecu/diagnostic_manager/` | DoIP entity (ISO 13400-2:2019): identification, routing activation, alive check, UDS diagnostics |
| `ecu/dlt_manager/` | DLT-style logging: contexts, levels, ring buffer |
| `ecu/health_manager/` | Heartbeat watchdog supervision |
| `ecu/native_app_manager/` | Supervises on-target native test payloads (manifest/target checks, caps, subprocess lifecycle) |
| `native_apps/` | Native (C) test payloads executed on the ECU, e.g. `cpu_burnout`; CMake presets per target (linux-x86_64/arm64, qnx-arm64) |
| `ecu/persistency/` | Key-value storage surviving restarts |
| `ecu/config/ecu_config.json` | ECU identity, network, services, app graph |
| `ecu/main.py` | Boot: state → execution manager → offer services → Running |
| `image/` | Executable Linux virtual image (Dockerfile + compose + run script) |
| `system_tests/` | ITF-style pytest framework (80 tests: target profiles, capability gating, evidence) + independent protocol clients |
| `.github/workflows/system-tests.yml` | CI: build image, boot ECU, run pytest |
| `docs/` | Full documentation: architecture, diagrams, protocols, testing, extending |

ECU code is **Python 3.11+ standard library only**, so the image stays
tiny and boots instantly.

## Network / port map

The ECU sits at the fixed ethernet address **`172.28.0.10`** on a
dedicated docker bridge network (`172.28.0.0/24`).

| Interface | Address | Purpose |
| --- | --- | --- |
| DoIP diagnostics | `172.28.0.10:13400/tcp+udp` | Plain ISO 13400-2:2019 DoIP (no TLS, by design): UDP identification, TCP routing activation, UDS (0x10, 0x11, 0x22, 0x27, 0x31, 0x3E), ECU addr `0x0001` |
| SOME/IP | `172.28.0.10:30501/udp` | VehicleService `0x1234` method calls + events |
| SOME/IP-SD | `172.28.0.10:30490/udp` | OfferService / FindService / SubscribeEventgroup |
| NM3 network management | `172.28.0.10:30502/udp` | Valid payload `4E4D3301` keeps ECU awake; loss/invalid -> Sleep after 2 s debounce (bus-sleep 5 s); valid payload wakes |
| SSH debugging | `172.28.0.10:22/tcp` | Key-only root SSH (repo debug key, password auth disabled; `INCLUDE_SSH_DEBUG=0` for production) |

## Quickstart

### 1. Boot the ECU image

```bash
./image/run_ecu.sh            # docker compose up --build -d
docker compose -f image/docker-compose.yml logs -f ecu
./image/run_ecu.sh --down     # stop it
```

No Docker? Run the ECU software directly:

```bash
./image/run_ecu.sh --local    # python3 -m ecu.main
```

### 2. Run the system tests

```bash
pip install -r system_tests/requirements.txt
cd system_tests
pytest -v                     # against 172.28.0.10 (Docker ECU)
ECU_HOST=127.0.0.1 pytest -v  # against a local ECU process
```

The framework is ITF-style (modelled on Eclipse S-CORE ITF): target
profiles (`external` default, `docker`, `local`, `remote`),
capability gating, DLT log capture and run evidence in
`system_tests/itf-run/`. The fixtures wait until the ECU reports
state `Running`, then exercise
service discovery, SOME/IP method calls and events, UDS sessions /
security access / negative responses, DLT log retrieval, and
execution-manager restart behaviour, and on-target native apps
(`cpu_burnout` triggered over diagnostics). See
`system_tests/README.md`.

### 3. CI (GitHub Actions)

CI is change-aware — it does not execute everything on every
commit. Docs/agent-docs-only changes run nothing (required checks
report as a no-op), test changes run the targeted suites, native
payload changes run the native matrix + suite, and ECU/image/
workflow/framework changes run everything. A manual *Run workflow*
executes exactly the requested suite. See
[docs/testing.md](docs/testing.md#ci-behaviour).

When execution runs: compile-check, native matrix (when planned),
build/boot the ECU image at `172.28.0.10`, run the planned pytest
selection (`ECU_REQUIRE_NATIVE_APPS=1` when native tests are
selected), upload JUnit/pytest/ECU logs + evidence artifacts, and
tear the ECU down.

## VehicleService (SOME/IP `0x1234`, instance `0x0001`)

| ID | Name | Payload |
| --- | --- | --- |
| `0x0001` | GetSpeed | → `float32` km/h |
| `0x0002` | SetCruiseTarget | `float32` km/h → accepted target |
| `0x0003` | GetOdometer | → `float64` km |
| `0x8001` | SpeedChanged (event) | notification `float32` km/h |

A small simulation moves the speed toward the cruise target and
notifies eventgroup-1 subscribers.

## Diagnostics highlights

Sessions (default/extended/programming), ECUReset, ReadDataByIdentifier
(VIN `0xF190`, SW version `0xF189`, ECU state `0xF100`, application
list `0xF101`, DLT logs `0xF102`, health `0xF103`, native apps
`0xF104`, network management `0xF105`); ECUReset `11 01` really
restarts the ECU (boot count in DID `0xF100`), SecurityAccess seed/key, TesterPresent, RoutineControl
`0xFF01` to restart an application by name and `0xFF10` to
start/stop on-target native test apps (both extended session +
security unlock, parameter caps enforced server-side). Negative
responses carry standard NRCs. Diagnostics are plain DoIP only:
TLS is intentionally out of scope for this ECU (a design decision,
not a missing feature), so run it only on trusted networks.

## Extending

- **New application:** add a package under `ecu/` with `start()`/`stop()`,
  register it in `ecu/main.py`, and add it (with dependencies) to
  `ecu/config/ecu_config.json`.
- **New SOME/IP service/method:** extend `ecu/someip/someip.py`, offer it
  in `ecu/main.py`, add it to the `services` list in the config.
- **New system test:** drop a `test_*.py` in `system_tests/tests/` and
  extend `BaseTestCase` and use `self.diag`, `self.nm_manager`, …
- **New native test app:** add `native_apps/<app>/` (C source,
  CMakeLists, manifest with safety caps) — see
  [`native_apps/README.md`](native_apps/README.md).

## Documentation

Full documentation lives in [`docs/`](docs/README.md): getting
started, architecture, state and flow diagrams, component deep
dives, wire-format reference, testing guide and extension guide.
AI agents should start with [AGENTS.md](AGENTS.md).

## License

MIT — see [LICENSE](LICENSE).
