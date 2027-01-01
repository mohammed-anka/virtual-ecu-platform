# Virtual ECU Platform — Documentation

The **Virtual ECU Platform** is a software-defined automotive ECU that
runs as a Linux (Docker) image, together with a pytest system-test
framework that tests it over Ethernet/IP. It models the platform
software of an AUTOSAR Adaptive ECU — Execution Manager, State
Manager, SOME/IP + SOME/IP-SD, UDS diagnostics, DLT logging, Health
Manager and Persistency — in dependency-free Python, so anyone can
boot an "ECU" on a fixed IP address (`172.28.0.10`) and talk to it
with real wire protocols, locally or in GitHub Actions CI.

It is a learning, prototyping and test-bench tool. It is **not** a
production ECU stack: it does not implement the full AUTOSAR
specifications, has no functional-safety or security certification,
and some behaviours are deliberately simplified (each simplification
is called out in [architecture.md](architecture.md#limitations-and-stubs)).

## Who this is for

- **Automotive software engineers** who want a runnable mental model of
  Adaptive platform components and their interactions.
- **Test engineers** who want a black-box pytest setup against an ECU
  on an IP network, including CI.
- **Students and newcomers** learning SOME/IP, service discovery and
  UDS diagnostics by reading and poking a working system.
- **AI agents** maintaining or extending the code — start with
  [../AGENTS.md](../AGENTS.md), then this index.

## Reading paths

| You are… | Read in this order |
| --- | --- |
| A newcomer | [getting-started.md](getting-started.md) → [architecture.md](architecture.md) → [flow-diagrams.md](flow-diagrams.md) |
| A tester | [getting-started.md](getting-started.md) → [testing.md](testing.md) → [protocols.md](protocols.md) |
| A developer extending the ECU | [architecture.md](architecture.md) → [components.md](components.md) → [extending.md](extending.md) |
| An AI agent | [../AGENTS.md](../AGENTS.md) → this file → the doc matching your task |

## Documentation index

| Document | What it covers |
| --- | --- |
| [getting-started.md](getting-started.md) | Clone, boot the ECU (Docker or local), run tests, talk to it manually, troubleshooting |
| [architecture.md](architecture.md) | Layers, components, boot/shutdown, dependency graph, addressing, design decisions, limitations |
| [state-diagrams.md](state-diagrams.md) | ECU, diagnostic-session, application-lifecycle and SD-offer state machines with transition tables |
| [flow-diagrams.md](flow-diagrams.md) | Sequence diagrams: boot, discovery, method call, events, diagnostics, restart, CI, local tests |
| [components.md](components.md) | Per-component deep dive: responsibilities, public API, configuration, interactions |
| [protocols.md](protocols.md) | Wire formats: SOME/IP, SOME/IP-SD, UDS/DoIP, DIDs, NRCs, DLT retrieval |
| [testing.md](testing.md) | pytest framework, fixtures, clients, full test inventory, adding tests, CI |
| [extending.md](extending.md) | Add an application, SOME/IP service/method, DID, diagnostic service; conventions |
| [../AGENTS.md](../AGENTS.md) | Instructions and invariants for AI agents working in this repo |
| [../README.md](../README.md) | Project overview and quickstart |
| [../system_tests/README.md](../system_tests/README.md) | Short test-running reference next to the tests |
| [../image/qemu/README.md](../image/qemu/README.md) | Sketch for booting the rootfs under QEMU (not the supported path) |

## Repository map

```
virtual-ecu-platform/
├── ecu/                        ECU software (Python 3.11+, stdlib only)
│   ├── main.py                 VirtualEcu: wires components, boot/shutdown
│   ├── config.py               config loading + environment overrides
│   ├── config/ecu_config.json  identity, network, services, app graph
│   ├── execution_manager/      dependency-ordered app lifecycle
│   ├── state_manager/          ECU state machine
│   ├── someip/                 VehicleService application (UDP 30501)
│   ├── someip_sd/              service discovery (UDP 30490)
│   ├── diagnostic_manager/     DoIP entity ISO 13400-2:2019 (TCP+UDP 13400)
│   ├── dlt_manager/            log contexts/levels/ring buffer
│   ├── health_manager/         heartbeat watchdog
│   ├── native_app_manager/     supervises on-target native test payloads
│   ├── persistency/            JSON key-value store
│   └── udp.py                  UDP send helper (sandbox fallback)
├── image/                      executable Linux virtual image
│   ├── Dockerfile              multi-stage: native builder + python:3.12-slim runtime
│   ├── docker-compose.yml      fixed IP 172.28.0.10 on 172.28.0.0/24
│   ├── run_ecu.sh              start/stop helper (docker / --local)
│   └── qemu/README.md          QEMU sketch (unsupported)
├── system_tests/               pytest black-box system tests
│   ├── conftest.py             env config + fixtures + wait-for-Running
│   ├── clients/                independent diagnostic/SOME/IP/SD clients
│   └── tests/                  80 tests in 7 files
├── native_apps/                on-target native (C) test payloads
│   ├── cpu_burnout/            CPU load generator + manifest
│   ├── common/                 portable C helpers (timing/affinity/JSON)
│   ├── cmake/toolchains/       linux-x86_64, linux-arm64, qnx-arm64
│   └── CMakePresets.json       one preset per target
├── docs/                       this documentation
├── .github/workflows/
│   └── system-tests.yml        CI: build image → boot ECU → pytest
├── AGENTS.md                   guidance for AI agents
└── README.md                   project overview
```

## The system in one picture

```mermaid
flowchart LR
    subgraph Tester["Tester (workstation or CI runner)"]
        PT["pytest system tests"]
        DC["diagnostic client"]
        SC["SOME/IP client"]
        SDC["SD client"]
        PT --> DC & SC & SDC
    end
    subgraph ECU["Virtual ECU 172.28.0.10 (Linux image)"]
        DM["Diagnostic Manager<br/>TCP+UDP 13400"]
        APP["VehicleService<br/>UDP 30501"]
        SD["SOME/IP-SD<br/>UDP 30490"]
        PLAT["Execution / State / Health<br/>DLT / Persistency"]
        NAPP["Native App Manager<br/>cpu_burnout payload"]
        DM --- PLAT
        DM --- NAPP
        APP --- PLAT
        SD --- APP
    end
    DC -->|"UDS over DoIP"| DM
    SC -->|"SOME/IP methods/events"| APP
    SDC -->|"Find / Subscribe"| SD
```

Key facts to remember: fixed ECU address **172.28.0.10**, diagnostics
**TCP+UDP 13400**, SOME/IP **UDP 30501**, SOME/IP-SD **UDP 30490**,
VehicleService ID **0x1234**. Everything else in these docs expands
on that.
