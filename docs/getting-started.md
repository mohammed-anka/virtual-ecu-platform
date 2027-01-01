# Getting Started

From clone to a running ECU and a green test suite in a few minutes.
Background: [architecture.md](architecture.md). Test details:
[testing.md](testing.md). Wire formats: [protocols.md](protocols.md).

## Prerequisites

- Git
- Either **Docker** with the Compose plugin (recommended — this is
  the supported virtual image), or **Python 3.11+** for the
  no-Docker fallback
- Python 3.11+ with `pip` for the pytest system tests

No other dependencies: ECU code is standard-library only, tests need
only pytest.

## 1. Clone

```bash
git clone https://github.com/mohammed-anka/virtual-ecu-platform.git
cd virtual-ecu-platform
```

## 2. Boot the ECU

### Option A — Docker image (fixed IP 172.28.0.10)

```bash
./image/run_ecu.sh
# equivalent: docker compose -f image/docker-compose.yml up --build -d
docker compose -f image/docker-compose.yml logs -f ecu
```

You should see DLT-style boot logs ending with
`ECU running, ready for testers`. The ECU is now at
**172.28.0.10** (diagnostics TCP+UDP 13400, SOME/IP UDP 30501,
SOME/IP-SD UDP 30490); the same ports are also published on your
host. Stop it with `./image/run_ecu.sh --down`
(persistency volume is kept; add `-v` to the compose down command to
wipe it).

### Option B — local process (no Docker)

```bash
./image/run_ecu.sh --local     # python3 -m ecu.main, Ctrl-C stops
```

This binds all interfaces and advertises `127.0.0.1` as the SOME/IP
endpoint. Ports can be moved with `ECU_DIAG_PORT`, `ECU_SOMEIP_PORT`,
`ECU_SD_PORT` (and matching test-side variables) if they clash.

## 3. Run the system tests

```bash
pip install -r system_tests/requirements.txt
cd system_tests
pytest -v                      # Docker ECU: ECU_HOST defaults to 172.28.0.10
ECU_HOST=127.0.0.1 pytest -v   # local ECU process
```

The suite (95 tests) waits for the ECU to report `Running`, then
exercises discovery, SOME/IP calls/events, UDS diagnostics/security,
DLT/health, app restart, and on-target native apps
(`cpu_burnout`, triggered over diagnostics). Subsets: `pytest -m diagnostics` etc.
See [testing.md](testing.md).

## 4. Talk to the ECU manually

Using the test clients as a small Python API (from `system_tests/`):

```python
from clients.diagnostic_client import DiagnosticClient
from clients.sd_client import SdClient
from clients.someip_client import SomeIpClient

host = "172.28.0.10"           # or "127.0.0.1" for a local ECU

with DiagnosticClient(host) as diag:
    print(diag.read_did_text(0xF190))        # VIN
    print(diag.read_did_json(0xF100))        # ECU state + history
    print(diag.read_did_json(0xF101))        # application list
    diag.set_session(0x03)                   # extended session
    diag.security_unlock()                   # seed/key
    print(diag.restart_application("someip_application"))
    print(diag.native_apps())                # DID 0xF104 native payloads
    diag.start_native_app("cpu_burnout", duration_sec=2,
                          threads=1, intensity_percent=50)
    print(diag.wait_native_app("cpu_burnout"))  # result JSON

sd = SdClient(host)
print(sd.find_service(0x1234))               # OfferService + endpoint

someip = SomeIpClient(host)
print(someip.get_speed_kmh())
print(someip.set_cruise_target_kmh(60.0))    # speed follows
print(someip.get_odometer_km())
someip.set_cruise_target_kmh(0.0)
```

Or with raw tools: `nc 172.28.0.10 13400` accepts a TCP connection
(first send a DoIP routing activation request, then diagnostic
messages — see [protocols.md](protocols.md) for bytes), and the
container healthcheck is simply a TCP connect to port 13400.

## 5. Configuration knobs

ECU side (environment, overrides `ecu/config/ecu_config.json`):

| Variable | Default | Meaning |
| --- | --- | --- |
| `ECU_BIND_HOST` | `0.0.0.0` | Interface to bind |
| `ECU_ADVERTISED_HOST` | `172.28.0.10` (image) / `127.0.0.1` (`--local`) | Host put in the SD endpoint option |
| `ECU_DIAG_PORT` / `ECU_SOMEIP_PORT` / `ECU_SD_PORT` | 13400 / 30501 / 30490 | Port overrides |
| `ECU_PERSISTENCY_PATH` | `/var/lib/virtual-ecu/persistency.json` (image) | Persistency file |
| `ECU_CONFIG` | `ecu/config/ecu_config.json` | Alternative config file |
| `ECU_NATIVE_APPS_DIR` | `/opt/ecu/native_apps` | Installed native test payloads (manifests + binaries) |
| `ECU_PLATFORM_OS` / `ECU_PLATFORM_ARCH` | host (`linux`/`x86_64`…) | Platform identity for native-app target checks |

Test side: `ECU_HOST`, `ECU_DIAG_PORT`, `ECU_SOMEIP_PORT`,
`ECU_SD_PORT`, `ECU_WAIT_TIMEOUT`, `ECU_REQUIRE_NATIVE_APPS` — see
[testing.md](testing.md#configuration-environment-variables).

## Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `ECU at 172.28.0.10:13400 not ready within 60s` | ECU not started, or tests pointed at the wrong host | Start the ECU first; for `--local` use `ECU_HOST=127.0.0.1`; check `docker compose -f image/docker-compose.yml ps` and `logs ecu` |
| Connection refused on 172.28.0.10 from a VM/WSL/macOS host | Bridge-network IPs are not always routable from the host outside Linux | Use the published ports via `ECU_HOST=127.0.0.1` (SD endpoint still advertises 172.28.0.10 — method calls in tests use `ECU_HOST` directly, so this works), or run tests inside a container on the `vehicle-ethernet` network |
| `address already in use` on boot | Another ECU/process holds 13400/30501/30490 | Stop the other instance (`./image/run_ecu.sh --down`) or move ports with `ECU_*_PORT` on both ECU and tests |
| SD FindService returns nothing | Wrong host/port, or ECU still booting | Confirm ECU logs show `offering service 0x1234`; send FindService unicast to the ECU IP:30490 (multicast is best-effort only); check UDP isn't firewalled |
| SOME/IP calls time out but diagnostics work | UDP blocked, or advertised endpoint unreachable | Check firewall/UDP; for local runs ensure `ECU_ADVERTISED_HOST=127.0.0.1` (the `--local` script sets it) |
| Tests pass once, then behave oddly (speed not 0, restart counts) | Shared ECU state persists across runs by design | Normal: tests reset cruise target; restart counts and odometer persist. Recreate the ECU (`down -v`) for a pristine state |
| Native tests skip locally | Payload not built/installed for the local ECU | Build `native_apps` (linux-x86_64 preset), install to `dist/`, start ECU with `ECU_NATIVE_APPS_DIR=…/dist` — see [testing.md](testing.md#running-locally). In Docker/CI they must run (`ECU_REQUIRE_NATIVE_APPS=1`) |
| Native app start → NRC `0x22` | Built target ≠ ECU platform, or app already running | Check DID `0xF104` `built_target` vs `platform`; rebuild with the matching preset |
| Docker build/pull fails | No network access to Docker Hub for `python:3.12-slim` | Retry, or use the no-Docker `--local` path |
| `ModuleNotFoundError: pytest` | Test deps not installed | `pip install -r system_tests/requirements.txt` |
| Python syntax errors on boot | Python < 3.11 | Use Python 3.11+ (image uses 3.12) |

Still stuck? Read the ECU logs (DLT console echo) — boot, state
transitions, SD offers and diagnostic sessions are all logged with
context IDs; see [protocols.md](protocols.md#dlt-log-retrieval).
