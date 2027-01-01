# AGENTS.md — Guidance for AI Agents

Instructions for AI agents (and humans) modifying this repository.
Read this first, then [docs/README.md](docs/README.md).

## What this product is

A virtual automotive ECU: AUTOSAR Adaptive–flavoured platform
software (Execution/State/Health Managers, SOME/IP + SOME/IP-SD,
UDS diagnostics, DLT logging, Persistency) in dependency-free
Python, packaged as a Linux Docker image at fixed IP
**172.28.0.10**, plus a black-box pytest system-test framework that
tests it over Ethernet/IP locally and in GitHub Actions.

## Repository map

| Path | Contents |
| --- | --- |
| `ecu/main.py` | `VirtualEcu`: constructs/wires components, boot/shutdown, signals |
| `ecu/config.py`, `ecu/config/ecu_config.json` | Config loading, env overrides; identity/network/services/app graph |
| `ecu/execution_manager/` | Dependency-ordered app lifecycle, restart |
| `ecu/state_manager/` | ECU state machine Off/Startup/Running/Update/Shutdown/Sleep |
| `ecu/network_manager/` | AUTOSAR NM3 adaptive app (UDP 30502): valid payload `4E4D3301` keeps awake, loss/invalid -> Sleep after 2 s debounce (bus-sleep 5 s), valid wakes; DID `0xF105` |
| `ecu/someip/` | VehicleService `0x1234` (UDP 30501) + vehicle simulation |
| `ecu/someip_sd/` | Service discovery (UDP 30490), TTL registry |
| `ecu/diagnostic_manager/` | Plain DoIP entity ISO 13400-2:2019 v0x03 (TCP+UDP 13400, no TLS by design): identification, routing activation, alive check, ACK/NACK, UDS |
| `ecu/dlt_manager/`, `ecu/health_manager/`, `ecu/persistency/` | Logging ring buffer; heartbeat watchdog; JSON KV store |
| `ecu/native_app_manager/` | Supervises on-target native payloads: manifest/target check, caps, subprocess lifecycle, DID `0xF104` |
| `native_apps/` | Native (C) test payloads executed ON the ECU (`cpu_burnout`), CMake presets linux-x86_64/linux-arm64/qnx-arm64, manifests |
| `ecu/udp.py` | UDP send helper with sandbox fallback |
| `image/` | Dockerfile, docker-compose (fixed IP), entrypoint (key-only SSH debug), run script, QEMU sketch |
| `system_tests/keys/` | Repository SSH debug keypair (virtual ECU only; production `INCLUDE_SSH_DEBUG=0`) |
| `system_tests/` | ITF-style pytest framework (`framework/`: target profiles, capability gating, DLT capture, evidence, CLI); `clients/` independent protocol clients; `tests/` 92 tests |
| `docs/` | Full documentation — start at `docs/README.md` |
| `.github/workflows/system-tests.yml` | Change-aware CI: docs-only = no execution, test change = targeted suites, ECU change = everything, manual dispatch = requested suite |

## Build, run, test

```bash
./image/run_ecu.sh                 # Docker ECU at 172.28.0.10
./image/run_ecu.sh --down          # stop it
./image/run_ecu.sh --local         # no Docker: python3 -m ecu.main (127.0.0.1)
pip install -r system_tests/requirements.txt
cd system_tests && pytest -v                    # vs Docker ECU
cd system_tests && ECU_HOST=127.0.0.1 pytest -v # vs local ECU
cd system_tests && pytest --ecu-target=local -v # framework spawns ECU
cd system_tests && pytest --ecu-target=docker -v # framework compose up/down
cd system_tests && pytest -m offline -v          # framework tests, no ECU
cd system_tests && python3 -m framework plan --target local
# native payloads locally (else native tests skip; CI requires them):
cd native_apps && cmake --preset linux-x86_64 && cmake --build --preset linux-x86_64 \
  && cmake --install build/linux-x86_64 --prefix build/linux-x86_64/dist
ECU_NATIVE_APPS_DIR=$PWD/native_apps/build/linux-x86_64/dist python3 -m ecu.main
python3 -m compileall -q ecu system_tests       # CI lint step
```

There is no build step for the ECU itself. To verify a change:
compile-check, boot the ECU (local is fine), run the full pytest
suite against it, and run it twice against the same instance if you
touched stateful behaviour (tests must be repeatable).

## Key invariants — do not break

1. **Fixed addressing:** ECU `172.28.0.10`, diagnostics TCP+UDP `13400`
   (DoIP logical addresses: ECU `0x0001`, tester default `0x0E80`),
   SOME/IP UDP `30501`, SOME/IP-SD UDP `30490`, NM3 UDP `30502`
   (valid payload `4E4D3301`, debounce 2 s, bus-sleep 5 s), SSH
   TCP `22` key-only root, VehicleService
   `0x1234` instance `0x0001`. CI, compose, config defaults, test
   defaults and docs all assume these. Change them only everywhere,
   deliberately.
2. **ECU code is Python 3.11+ standard library only.** No pip
   dependencies in `ecu/` (image adds openssh-server only for SSH
   debugging). Tests: pytest + Paramiko.
3. **Test clients must not import `ecu/` code.** `system_tests/
   clients/` re-implements protocols from `docs/protocols.md` so
   wire-format bugs cannot cancel out. Mirror constants by hand.
   The ITF-style `system_tests/framework/` (target profiles,
   capability gating, DLT capture, evidence, CLI) is also
   test-side only; spawning the ECU process for the `local`
   profile is lifecycle management, not a code import. Default
   profile stays `external` (CI owns the Docker ECU); tests
   declare capabilities with `requires_capability`, never
   addresses or lifecycle details.
4. **Black-box tests only:** assert on network behaviour (responses,
   NRCs, return codes, DID JSON), never on ECU internals; use the
   `BaseTestCase` classes only, APIs via `self.` (`self.diag`,
   `self.nm_manager`, `self.diagnostic_manager`, …; wrapper in
   `framework/base.py`, main `ecu` fixture bound automatically)
   and env config, no hard-coded
   sockets in tests.
5. **Tests are order-independent and repeatable** against one ECU
   instance: reset shared state you change (cruise target, session).
6. **Boot order comes from the config dependency graph**, not from
   code order. New apps go in `ecu_config.json` + `ecu/main.py`
   wiring (see `docs/extending.md`).
7. **Native payloads are separate from product and tester code:**
   `native_apps/` is on-target test software — never in `ecu/`,
   never in `system_tests/`, never in a production image
   (`INCLUDE_NATIVE_TEST_APPS=0`). Manifest `built_target` must
   match the platform or start is refused; safety caps are enforced
   in the binary AND server-side; start/stop need extended session
   + SecurityAccess. In CI `ECU_REQUIRE_NATIVE_APPS=1` — native
   tests must run there, skipping is only for local no-build runs.
8. **Honest limitations:** simplifications (toy seed/key,
   unicast-first SD, QEMU sketch, restart policies
   mostly metadata) are documented in
   `docs/architecture.md#limitations-and-stubs`. Never document a
   stub as working behaviour; if you implement one, update that list.
9. **Plain DoIP only — no TLS.** TLS (including TLS DoIP on port
   `3496`) is intentionally out of scope for this ECU by project
   decision: not a missing feature, not a roadmap item. Do not add
   TLS, certificates, or a `3496` listener, and do not list TLS as
   a limitation or next step, unless the project owner reverses
   this decision. Diagnostics stay unencrypted on TCP+UDP `13400`;
   run the ECU only on trusted networks.
10. **NM keep-alive + SSH debug key.** The framework must always
    send the valid NM payload or the ECU sleeps (by design); NM
    tests restore keep-alive. SSH is key-only root with the repo
    debug key — virtual/trusted-network only, never production
    (`INCLUDE_SSH_DEBUG=0`, like native test apps). UDS `11 01`
    really restarts functional apps (boot count DID `0xF100`).

## Where things live (quick lookup)

- Boot/shutdown logic → `ecu/main.py`; env overrides → `ecu/config.py`
- App states/policies → `ecu/execution_manager/`; DID `0xF101`,
  RoutineControl `0xFF01` in `ecu/diagnostic_manager/`
- ECU states → `ecu/state_manager/`; DID `0xF100`
- Methods/events, return codes → `ecu/someip/someip.py`
- Offer/find/subscribe, TTL → `ecu/someip_sd/someip_sd.py`
- DoIP payload types, ACK/NACK codes, SIDs, DIDs, NRCs, seed/key →
  `ecu/diagnostic_manager/diagnostic_manager.py`
- Log contexts/levels → `ecu/dlt_manager/`; retrieval DID `0xF102`
- Heartbeats → `ecu/health_manager/`; DID `0xF103`
- Native payloads → `native_apps/` + `ecu/native_app_manager/`;
  RoutineControl `0xFF10`, DID `0xF104`, DLT context `NAPP`
- Persisted keys (`cruise_target_kmh`, `odometer_km`) →
  `ecu/persistency/` + `ecu/someip/someip.py`
- NM sleep/wake → `ecu/network_manager/` + `framework/nm_manager.py`
- SSH execution → `framework/ssh_manager.py` (Paramiko, key-only)
- UDS send/validate → `framework/diagnostic_manager.py`;
  manager config → `framework/config.py` (`EcuConfig`)
- Test base class/wrapper → `framework/base.py`
  (`BaseTestCase` setup/teardown, `EcuApiWrapper` self.* APIs)
- Test output (execution.log/junit.xml/test_cases_data) →
  `framework/output.py` + `conftest.py` hooks
- Test fixtures/env vars → `system_tests/conftest.py`
- Target profiles/capabilities/evidence → `system_tests/framework/`
  (`targets.py`, `logs.py`, `evidence.py`, `cli.py`); ITF mapping
  and roadmap → `docs/testing.md`

## Keeping docs in sync (required)

Documentation is part of the product. In the same change:

- Behaviour/protocol change → update `docs/protocols.md` and the
  affected component/state/flow doc.
- New/removed test → update the inventory in `docs/testing.md`
  (and the count "92" wherever it appears: README, docs).
- New component/app/service/DID → `docs/components.md`,
  `docs/architecture.md`, `docs/extending.md` as applicable.
- Addressing/port/config change → `docs/architecture.md`,
  `docs/getting-started.md`, root `README.md`, compose/Dockerfile.
- Verify relative Markdown links resolve before finishing.

## Commit and CI notes

- CI is change-aware (project decision): it must not execute
  everything on every commit/push. `system_tests/framework/
  ci_plan.py` classifies changed files — docs/agent-docs/non-target
  only: no execution (required checks no-op); test/client changes:
  targeted suites; `native_apps/`: matrix + native suite; `ecu/`,
  `image/`, workflow, framework core, unknown paths: everything
  (ECU changes are major). Draft PRs run nothing; manual dispatch
  runs exactly the requested `suite` and overrides detection; new
  PR commits cancel the previous run. Required check names stay
  exactly "Lint & compile check" and "System tests against
  virtual ECU" and always report, so branch protection works.
  When execution runs: compile check, native matrix when planned,
  image build + ECU boot + planned pytest selection at
  `172.28.0.10` (`ECU_REQUIRE_NATIVE_APPS=1` when native tests are
  selected), artifacts incl. `itf-run/` evidence. A red CI usually
  means the ECU didn't boot (check `ecu-logs.txt`) or a
  wire-format change broke a client — fix the side that's wrong
  per `docs/protocols.md`, don't weaken tests to pass.
- Keep commits focused; mention doc updates in the message when
  behaviour changed.
- Note for automation: some GitHub Apps cannot create repositories
  or push `.github/workflows/` files (403). If a workflow change
  can't be pushed by tooling, hand the exact file content to a human
  or use the GitHub web editor — don't silently drop it.
