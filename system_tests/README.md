# ECU System Tests

Black-box system tests for the virtual ECU. The tests talk to the ECU
over ethernet/IP only — DoIP diagnostics (TCP+UDP, ISO 13400-2:2019), SOME/IP (UDP) and
SOME/IP-SD (UDP) — using test-side clients in `clients/` that implement
the wire protocols independently of the ECU code.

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

## Configuration

| Variable          | Default       | Meaning                  |
| ----------------- | ------------- | ------------------------ |
| `ECU_HOST`        | `172.28.0.10` | ECU IP address           |
| `ECU_DIAG_PORT`   | `13400`       | DoIP diagnostics (TCP+UDP) |
| `ECU_SOMEIP_PORT` | `30501`       | SOME/IP service (UDP)    |
| `ECU_SD_PORT`     | `30490`       | SOME/IP-SD (UDP)         |
| `ECU_WAIT_TIMEOUT`| `60`          | boot wait timeout (s)    |

## Layout

- `conftest.py` — ECU connection fixtures + wait-for-Running
- `clients/` — diagnostic / SOME/IP / SD test clients
- `tests/test_platform.py` — boot state, execution manager, DLT, health
- `tests/test_diagnostics.py` — DoIP identification/routing/alive check/ACK-NACK, UDS services, security access, NRCs
- `tests/test_someip_and_sd.py` — discovery, method calls, events

Select subsets with markers, e.g. `pytest -m diagnostics`.
