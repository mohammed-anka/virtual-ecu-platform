# ECU System Tests

Black-box system tests for the virtual ECU (81 tests). The tests talk
to the ECU over ethernet/IP only — plain DoIP diagnostics (TCP+UDP,
ISO 13400-2:2019, no TLS by design), SOME/IP (UDP) and SOME/IP-SD
(UDP) — using test-side clients in `clients/` that implement the wire
protocols independently of the ECU code.

The framework is ITF-style (modelled on Eclipse S-CORE ITF): tests
declare capabilities, target profiles decide how the ECU is reached
and who starts/stops it, and every run writes evidence. See
`docs/testing.md` for the full mapping.

## Run against the Docker ECU (default)

```bash
# from the repository root
./image/run_ecu.sh                 # ECU on 172.28.0.10
pip install -r system_tests/requirements.txt
cd system_tests && pytest -v       # ECU_HOST defaults to 172.28.0.10
```

## Run against a local ECU process (no Docker)

```bash
./image/run_ecu.sh --local         # terminal 1
cd system_tests
ECU_HOST=127.0.0.1 pytest -v       # terminal 2
```

Native-app tests (`test_native_apps.py`) need the payload built and
installed for the local ECU, otherwise they skip with instructions:

```bash
cd native_apps && cmake --preset linux-x86_64 \
  && cmake --build --preset linux-x86_64 \
  && cmake --install build/linux-x86_64 --prefix build/linux-x86_64/dist
cd .. && ECU_NATIVE_APPS_DIR=$PWD/native_apps/build/linux-x86_64/dist \
  ECU_BIND_HOST=127.0.0.1 ECU_ADVERTISED_HOST=127.0.0.1 \
  python3 -m ecu.main              # terminal 1
cd system_tests
ECU_HOST=127.0.0.1 ECU_REQUIRE_NATIVE_APPS=1 pytest -v   # terminal 2
```

In Docker/CI the image contains the payload and
`ECU_REQUIRE_NATIVE_APPS=1` makes its absence a failure, not a skip.

## Target profiles (ITF-style)

```bash
cd system_tests
pytest -v                       # external: ECU already running (default, CI)
pytest --ecu-target=docker -v   # framework: docker compose up/down
pytest --ecu-target=local -v    # framework: spawn/stop ECU process
ECU_HOST=192.168.1.50 pytest --ecu-target=remote -v   # bench ECU
pytest --ecu-plan               # print bring-up plan, run nothing
pytest -m offline -v            # framework tests, no ECU needed
python3 -m framework plan --target local   # validate/plan/doctor/up/down/test
```

Evidence lands in `itf-run/evidence.json` + `evidence.html`
(`--ecu-artifacts=none|standard|full`).

## Configuration

| Variable          | Default       | Meaning                  |
| ----------------- | ------------- | ------------------------ |
| `ECU_HOST`        | `172.28.0.10` | ECU IP address           |
| `ECU_DIAG_PORT`   | `13400`       | DoIP diagnostics (TCP+UDP) |
| `ECU_SOMEIP_PORT` | `30501`       | SOME/IP service (UDP)    |
| `ECU_SD_PORT`     | `30490`       | SOME/IP-SD (UDP)         |
| `ECU_WAIT_TIMEOUT`| `60`          | boot wait timeout (s)    |
| `ECU_REQUIRE_NATIVE_APPS` | unset | `1` = native apps must be present (CI) |
| `ECU_TARGET`      | `external`    | profile: external/docker/local/remote |
| `ECU_ARTIFACTS`   | `standard`    | evidence level: none/standard/full |

## Layout

- `conftest.py` — pytest adapter: options, capability gating, fixtures, evidence
- `framework/` — ITF-style core: target profiles/lifecycle, DLT capture, evidence, CLI, plus `EcuConfig`, Paramiko `SshManager`, `DiagnosticManager`, NM3 `NmManager` (session keep-alive keeps ECU awake)
- `clients/` — diagnostic / SOME/IP / SD test clients
- `tests/test_platform.py` — boot state, execution manager, DLT, health
- `tests/test_diagnostics.py` — DoIP identification/routing/alive check/ACK-NACK, UDS services, security access, NRCs
- `tests/test_someip_and_sd.py` — discovery, method calls, events
- `tests/test_native_apps.py` — on-target `cpu_burnout` via RoutineControl `0xFF10` / DID `0xF104`
- `tests/test_ssh.py` — key-only root SSH via Paramiko
- `tests/test_network_management.py` — NM3 sleep/wake (invalid/stopped keep-alive)
- `tests/test_framework.py` — framework profiles/gating/evidence (mostly offline)
- `keys/ecu_debug_ed25519` — SSH debug private key (virtual ECU only)

Select subsets with markers, e.g. `pytest -m diagnostics`.
