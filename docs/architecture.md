# Architecture

This document describes how the Virtual ECU is put together: its
layers, components, boot and shutdown sequences, network addressing,
the design decisions behind it, and — honestly — its limitations.
For per-component APIs see [components.md](components.md); for wire
formats see [protocols.md](protocols.md); for state machines see
[state-diagrams.md](state-diagrams.md); for interaction sequences see
[flow-diagrams.md](flow-diagrams.md).

## Purpose and scope

The product is a **virtual ECU**: the platform software of an
AUTOSAR Adaptive–style ECU, packaged as an executable Linux image,
plus a black-box pytest framework that tests it over Ethernet/IP.
The goal is a faithful *shape* of a real system — same component
names, same protocols on the wire, same tester workflow — at a scale
one person can read end to end.

Out of scope: full AUTOSAR compliance, real vehicle buses (CAN,
LIN, FlexRay), functional safety (ASIL), production security,
hard real-time behaviour, and flashing/bootloader flows.

## Layers

```mermaid
flowchart TB
    subgraph Image["Linux virtual image (image/Dockerfile, python:3.12-slim)"]
        subgraph Apps["Applications"]
            VS["VehicleService<br/>ecu/someip"]
        end
        subgraph Platform["Platform services"]
            EM["Execution Manager"]
            SM["State Manager"]
            SD["SOME/IP-SD"]
            DM["Diagnostic Manager"]
            DLT["DLT Manager"]
            HM["Health Manager"]
            PE["Persistency"]
            NAM["Native App Manager"]
        end
        subgraph Runtime["Runtime"]
            MAIN["ecu/main.py<br/>VirtualEcu boot/shutdown"]
            CFG["ecu/config.py +<br/>ecu_config.json"]
        end
        MAIN --> EM
        EM --> Apps
        EM --> Platform
        VS --> SD
        VS --> PE
        VS --> HM
        DM --> SM
        DM --> EM
        DM --> DLT
        DM --> HM
        DM --> NAM
        NAM --> HM
    end
    NET["Ethernet: 172.28.0.10<br/>TCP+UDP 13400 · UDP 30501 · UDP 30490"]
    Image --- NET
```

1. **Runtime** — `ecu/main.py` constructs every component, registers
   them with the Execution Manager, offers services, and owns signal
   handling. `ecu/config.py` loads JSON config plus environment
   overrides.
2. **Platform services** — the AUTOSAR-flavoured managers. Each is a
   small package with `start()`/`stop()` and one responsibility.
3. **Applications** — currently one: VehicleService, a SOME/IP
   service with a tiny vehicle simulation (speed, cruise target,
   odometer).
3b. **Native test payloads** — `native_apps/` holds low-level C
   test applications (e.g. `cpu_burnout`) that execute *on* the ECU.
   They are not product software and not tester code: compiled per
   target (CMake presets linux-x86_64 / linux-arm64 / qnx-arm64),
   packaged with a target-stamped `manifest.json`, copied into test
   images at `/opt/ecu/native_apps/`, and supervised by the Native
   App Manager. Testers trigger them via RoutineControl `0xFF10`
   and read results via DID `0xF104`.
4. **Image** — the Dockerfile copies `ecu/` onto a minimal Debian +
   Python base; docker-compose puts the container on a dedicated
   bridge network with a fixed IP, simulating an ECU on a vehicle
   Ethernet segment.
5. **Tester** — `system_tests/` is *not* part of the ECU. Its clients
   implement the protocols independently and only use the network,
   exactly like an external diagnostic tester / SOME/IP consumer.

## Components

| Component | Responsibility | Key file |
| --- | --- | --- |
| Execution Manager | Register apps with dependencies + restart policy; start in topological order, stop in reverse, restart single apps; track state/restart count/uptime | `ecu/execution_manager/execution_manager.py` |
| State Manager | Guarded ECU state machine (Off/Startup/Running/Update/Shutdown), transition history, listeners | `ecu/state_manager/state_manager.py` |
| SOME/IP application | VehicleService `0x1234`: GetSpeed, SetCruiseTarget, GetOdometer, SpeedChanged event; vehicle simulation; subscriber notifications | `ecu/someip/someip.py` |
| SOME/IP-SD | Offer/Find/SubscribeEventgroup, service registry with TTL expiry and periodic re-offer, endpoint options | `ecu/someip_sd/someip_sd.py` |
| Diagnostic Manager | DoIP entity (ISO 13400-2:2019) on TCP+UDP 13400: vehicle identification/announcement, routing activation, alive check, entity status/power mode, diagnostic ACK/NACK; UDS sessions, reset, DID reads, SecurityAccess, RoutineControl app restart, TesterPresent; per-connection routing + tester session state | `ecu/diagnostic_manager/diagnostic_manager.py` |
| DLT Manager | Timestamped log records with context + level, 1000-record ring buffer, console echo, query API | `ecu/dlt_manager/dlt_manager.py` |
| Health Manager | Heartbeat supervision with deadlines; watchdog thread flags misses to DLT | `ecu/health_manager/health_manager.py` |
| Native App Manager | Discovers installed native test payloads (`ECU_NATIVE_APPS_DIR`), validates manifest `built_target` vs platform os/arch, enforces parameter caps, runs payloads as supervised subprocesses (timeout/kill, result JSON capture, DLT `NAPP`, health heartbeat `native:<app>`) | `ecu/native_app_manager/native_app_manager.py` |
| Persistency | Atomic JSON key-value store surviving restarts (cruise target, odometer) | `ecu/persistency/persistency.py` |
| UDP helper | `send_datagram` with a connected-socket fallback for sandboxes that block unconnected `sendto` | `ecu/udp.py` |

Deep dives: [components.md](components.md).

## Application dependency graph

Declared in `ecu/config/ecu_config.json` (`applications`), enforced by
the Execution Manager's topological sort. An arrow `A --> B` means
"A depends on B" (B starts first, stops last).

```mermaid
flowchart TD
    DLT["dlt_manager<br/>restart: always"]
    PE["persistency<br/>always"] --> DLT
    SM["state_manager<br/>never"] --> DLT
    HM["health_manager<br/>always"] --> DLT
    SD["someip_sd<br/>on_failure"] --> DLT
    SD --> SM
    APP["someip_application<br/>on_failure"] --> SD
    APP --> PE
    NAM["native_app_manager<br/>on_failure"] --> DLT
    NAM --> HM
    DM["diagnostic_manager<br/>on_failure"] --> SM
    DM --> DLT
    DM --> NAM
```

Resulting start order (one valid topological order, and the one the
code produces): `dlt_manager`, `persistency`, `state_manager`,
`health_manager`, `native_app_manager`, `someip_sd`,
`someip_application`, `diagnostic_manager`. Shutdown is the exact reverse. A dependency
cycle or unknown dependency raises `ValueError` at start time.
Note the restart policies are declarative metadata today: the
Execution Manager enforces only `never` (restart requests are
refused); it does not automatically restart crashed apps — see
[Limitations](#limitations-and-stubs).

## Boot sequence

1. `python3 -m ecu.main` → `load_config()` reads
   `ecu/config/ecu_config.json` (or `$ECU_CONFIG`) and applies
   environment overrides (`ECU_BIND_HOST`, `ECU_ADVERTISED_HOST`,
   `ECU_DIAG_PORT`, `ECU_SOMEIP_PORT`, `ECU_SD_PORT`,
   `ECU_PERSISTENCY_PATH`).
2. `VirtualEcu.__init__` constructs all components and registers the
   seven applications with the Execution Manager. The Diagnostic
   Manager is back-wired to the Execution Manager
   (`bind_execution_manager`) because the Execution Manager owns it —
   the reference cannot exist before registration.
3. `boot()` logs identity (name, SW version) to DLT context `BOOT`,
   then `execution_manager.start_all()` starts apps in dependency
   order. Starting `state_manager` moves the ECU **Off → Startup**.
   Persistency loads its JSON file; VehicleService restores cruise
   target and odometer from it and registers a 5 s health heartbeat.
4. Each service in the config `services` list (VehicleService
   `0x1234`, instance `0x0001`, TTL 10 s) is offered via
   `someip_sd.offer_service(...)`, advertising endpoint
   `ECU_ADVERTISED_HOST:30501`.
5. State moves **Startup → Running**; DLT logs "ECU running, ready
   for testers". Testers may now connect. The pytest fixture
   `ecu_ready` waits for exactly this (TesterPresent + DID `0xF100`
   reporting `Running`).

## Shutdown sequence

On SIGTERM/SIGINT (e.g. `docker compose down`, Ctrl-C locally) a
handler thread runs `VirtualEcu.shutdown()`:

1. If Running, state moves **Running → Shutdown**.
2. `execution_manager.stop_all()` stops apps in reverse dependency
   order: diagnostics and SOME/IP sockets close, VehicleService
   persists the odometer, persistency flushes, and stopping
   `state_manager` performs **Shutdown → Off**.
3. The main thread's shutdown event is set and the process exits.

There is no forced-kill escalation: each app's `stop()` joins its
threads with a 2 s timeout.

## Network and addressing

| Item | Value | Notes |
| --- | --- | --- |
| ECU Ethernet address | `172.28.0.10` | Fixed via docker-compose on bridge `172.28.0.0/24`, gateway `172.28.0.1` |
| Diagnostics (DoIP) | `172.28.0.10:13400/tcp+udp` | ISO 13400-2:2019 version `0x03`; ECU logical address `0x0001`, tester default `0x0E80`; UDP identification, TCP routing activation + UDS diagnostic messages |
| SOME/IP VehicleService | `172.28.0.10:30501/udp` | Service `0x1234`, instance `0x0001` |
| SOME/IP-SD | `172.28.0.10:30490/udp` | Multicast `224.0.0.1` joined/attempted; unicast to the ECU always answered |
| Advertised endpoint | `ECU_ADVERTISED_HOST` (default `172.28.0.10`) | Put into the SD IPv4 Endpoint option; set to `127.0.0.1` for local runs |
| Bind address | `0.0.0.0` (`ECU_BIND_HOST`) | All interfaces inside the image |
| Published host ports | 13400/tcp, 13400/udp, 30501/udp, 30490/udp | Compose also publishes them so a workstation can reach the ECU via `127.0.0.1` |

The important design point: in CI and Docker runs the tester reaches
the container IP **directly** — tests exercise the real network path,
not port-forwarding. Published ports are only a local convenience.

ECU identity (config `ecu`): name `VirtualECU`, VIN
`WVWZZZ1JZ3W386752`, SW `1.4.0`, HW `HW-A2`, serial
`VECU-0001-2027`. These surface through diagnostic DIDs — see
[protocols.md](protocols.md).

## Threading model

One process, daemon threads per concern: SOME/IP receive loop,
vehicle simulation loop (200 ms tick), SD receive loop, SD
offer-refresh loop (2 s), diagnostic TCP accept loop + UDP loop + one thread per
tester connection, health watchdog (0.5 s). Shared state is guarded
by per-component locks. This keeps the code readable; it is not a
real-time design.

## Design decisions and trade-offs

- **Python, standard library only.** The ECU image needs no
  `pip install`, stays tiny, boots in ~1 s, and every line is
  readable. Trade-off: no hard real-time, and performance is
  irrelevant at this scale. Python 3.11+ is required (`X | None`
  annotations); the image uses 3.12.
- **Container as the "virtual image", not a VM.** A Docker container
  shares the host kernel, so boot is fast and CI is cheap, while
  networking (fixed IP, TCP/UDP, bridge) behaves like a bench ECU.
  Trade-off: no own kernel/init, multicast is best-effort. A QEMU
  route is sketched in [../image/qemu/README.md](../image/qemu/README.md)
  but is not supported or tested.
- **Real wire formats, simplified semantics.** SOME/IP headers, SD
  entries/options, DoIP payload types and UDS services/NRCs follow the
  real layouts so testers and tools see genuine bytes; behaviours
  behind them (seed/key, ECUReset, DLT transport) are simplified
  and documented as such.
- **Unicast-first service discovery.** Real SD is multicast
  (`224.0.0.1:30490`). The server joins that group and attempts
  multicast offers, but the tested, reliable path is unicast
  FindService to the ECU address — multicast inside Docker/CI is
  unreliable. The SD flags byte advertises unicast support.
- **Plain DoIP only — no TLS, by design.** Diagnostics run
  unencrypted on TCP+UDP `13400`. TLS (including TLS DoIP on port
  `3496`) is intentionally out of scope for this ECU: it is not a
  missing feature or a roadmap item, and it should not be added
  unless the project owner reverses this decision. The trade-off
  is that the ECU must only run on trusted networks (see
  [Limitations](#limitations-and-stubs)).
- **Diagnostics as the observability channel.** Platform state that
  a tester legitimately needs — ECU state, app list, DLT logs,
  health — is exposed as JSON DIDs (`0xF100`–`0xF103`) instead of a
  side-channel API. Tests therefore stay black-box.
- **Test clients are independent implementations.** `system_tests/
  clients/` must never import `ecu/` code; they re-implement the
  protocols from [protocols.md](protocols.md). A shared bug then
  cannot cancel itself out.
- **Config-driven app graph.** Dependencies and restart policies
  live in JSON, mirroring AUTOSAR manifests; code only maps names to
  component objects. Unknown app names in config are skipped with a
  DLT warning rather than crashing boot.

## Limitations and stubs

Honest list — do not document or rely on these as real behaviour:

- **ECUReset (`0x11 01`) restarts functional applications** (boot
  count increments, DID `0xF100`); the container/process and NM/SSH
  stay up, so it is an ECU restart, not a machine reboot.
- **Update state has no external trigger.** `Running → Update →
  Running` is legal in the state machine but nothing (diagnostics,
  config, signal) requests it today; it exists for future OTA work.
- **Restart policies are mostly metadata.** Only `never` is enforced
  (restart refused). `always`/`on_failure` do not trigger automatic
  restarts; there is no crash supervision of app threads.
- **Seed/key is a documented toy algorithm**
  (`rotl32(seed XOR 0xDEADBEEF, 3)`), SecurityAccess is allowed in
  any session, and there is no attempt counter or delay.
- **DLT is DLT-style, not the DLT protocol.** No DLT daemon wire
  format; logs are retrieved as JSON via DID `0xF102` (latest 50)
  and echoed to the container console.
- **SOME/IP subset:** UDP only, no TCP, no SOME/IP-TP segmentation,
  no E2E protection, interface version not checked, one service.
  `REQUEST_NO_RETURN` is honoured for successful methods; error
  replies are still sent.
- **SD subset:** no StopOffer handling, no subscription TTL/refresh
  management on the server (subscriptions never expire), FindService
  for an unknown service gets silence (no negative entry), and
  SubscribeEventgroup is ACKed even for unknown services (only
  VehicleService subscriptions actually receive events).
- **Health supervision covers one app** (`someip_application`,
  5 s deadline). A missed deadline only logs and flips a flag.
- **Persistency** is a single JSON file; no per-app namespaces,
  versioning or redundancy.
- **QEMU image is a sketch** ([../image/qemu/README.md](../image/qemu/README.md)),
  not built or tested. The Docker image is the executable virtual
  image.
- **DoIP subset:** ISO 13400-2:2019 identification/announcement,
  routing activation, alive check, entity status, power mode and
  diagnostic ACK/NACK are implemented; no OEM activation-type
  authentication, one tester address per connection, announcement
  broadcast is best-effort. (The absence of TLS is a deliberate
  design decision — see above — not a limitation of this subset.)
- **No security boundary:** anyone who can reach the ports can use
  diagnostics and, with the documented seed/key, restart apps. Run
  it only on trusted networks.
