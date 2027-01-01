# System Testing

The `system_tests/` folder is a **black-box** pytest framework: tests
talk to the ECU only over Ethernet/IP (TCP/UDP), using test-side
clients that implement the wire protocols independently of the ECU
code. If the ECU and a client shared code, a protocol bug could
cancel itself out — they deliberately do not. The protocol reference
both sides are written against is [protocols.md](protocols.md).

## Layout

```
system_tests/
├── conftest.py            env config, fixtures, wait-for-Running
├── pytest.ini             testpaths, markers, strict-markers
├── requirements.txt       pytest>=8.0 (only dependency)
├── clients/
│   ├── diagnostic_client.py   UDS/DoIP client + NegativeResponse
│   ├── someip_client.py       SOME/IP client (retrying UDP calls)
│   └── sd_client.py           SD client; also receives notifications
├── tests/
│   ├── test_platform.py       7 tests, marker: platform
│   ├── test_diagnostics.py    11 tests, marker: diagnostics
│   └── test_someip_and_sd.py  9 tests, markers: someip + sd
└── README.md              short run reference
```

## Configuration (environment variables)

| Variable | Default | Meaning |
| --- | --- | --- |
| `ECU_HOST` | `172.28.0.10` | ECU IP address (fixed Docker address) |
| `ECU_DIAG_PORT` | `13400` | UDS diagnostics TCP port |
| `ECU_SOMEIP_PORT` | `30501` | SOME/IP UDP port |
| `ECU_SD_PORT` | `30490` | SOME/IP-SD UDP port |
| `ECU_WAIT_TIMEOUT` | `60` | Seconds to wait for ECU boot |
| `ECU_REQUIRE_NATIVE_APPS` | unset | `1` = missing/incompatible native apps fail instead of skip (set in CI) |

## Fixtures (`conftest.py`)

| Fixture | Scope | Provides |
| --- | --- | --- |
| `ecu_host`, `diag_port`, `someip_port`, `sd_port` | session | Env-derived connection parameters |
| `ecu_ready` | session, autouse | Blocks until TesterPresent answers **and** DID `0xF100` reports `Running`; retries every 0.5 s up to `ECU_WAIT_TIMEOUT`, then fails the session with the last error |
| `diag` | function | Connected `DiagnosticClient` (fresh session/security state per test), closed after |
| `someip` | function | `SomeIpClient` for VehicleService method calls |
| `sd` | function | `SdClient` for discovery/subscription; receives event notifications on the same socket |
| `native_cpu_burnout` | function | `cpu_burnout` entry from DID `0xF104`; skips locally with build instructions if absent/incompatible, fails if `ECU_REQUIRE_NATIVE_APPS=1` |

Client highlights: `DiagnosticClient.request()` raises
`NegativeResponse(sid, nrc)` on `0x7F` replies and offers
`tester_present`, `set_session`, `ecu_reset`, `read_did[_text|_json]`,
`security_unlock`, `restart_application`, and native-app helpers
`native_apps`, `start_native_app`, `stop_native_app`,
`native_app_status`, `wait_native_app`. `SomeIpClient.call()`
retries UDP up to 3 times on a fresh socket (UDP is lossy; ICMP
port-unreachable surfaces as `ConnectionRefusedError`).
`SdClient.find_service` / `subscribe_eventgroup` likewise retry, and
`receive_notification(timeout)` decodes the next event.

## Test inventory (51 tests)

### `tests/test_platform.py` — marker `platform` (7)

| Test | Verifies |
| --- | --- |
| `test_ecu_booted_to_running` | DID `0xF100`: state `Running`, history starts Off → Startup → Running |
| `test_all_applications_running` | DID `0xF101`: all 8 expected apps present and `Running` |
| `test_application_dependency_order` | Start order respects dependencies (DLT < SD < app; state < diagnostics) |
| `test_dlt_logs_are_queryable` | DID `0xF102`: non-empty logs, known contexts, valid levels/messages |
| `test_health_manager_reports_healthy` | DID `0xF103`: `someip_application` supervised and healthy |
| `test_restart_application_via_routine_control` | Extended + unlock → restart `someip_application`; count ≥ 1; SOME/IP answers again |
| `test_restart_requires_security_unlock` | Restart while locked → NRC `0x33` |

### `tests/test_diagnostics.py` — marker `diagnostics` (26)

| Test | Verifies |
| --- | --- |
| `test_doip_protocol_version_is_iso_13400_2019` | Raw routing activation + diagnostic message, every frame version `0x03`/inverse `0xFC`, ACK before response |
| `test_doip_old_protocol_version_rejected` | Version `0x02` (2012) frame gets no response |
| `test_tester_present` | `3E 00` → `7E 00` |
| `test_session_control_extended_and_back` | `10 03`/`10 01` positive responses incl. P2/P2* length |
| `test_session_control_invalid_subfunction` | `10 7F` → NRC `0x12` |
| `test_read_vin` | DID `0xF190`: 17 alphanumeric chars |
| `test_read_software_and_hardware_version` | DIDs `0xF189`/`0xF191`/`0xF18C` non-empty |
| `test_read_unknown_did_negative_response` | DID `0x1234` → NRC `0x31` |
| `test_unsupported_service_negative_response` | SID `0x99` → NRC `0x11` |
| `test_security_access_seed_key_unlock` | Seed/key unlock; re-request returns zero seed |
| `test_security_access_wrong_key_rejected` | Wrong key → NRC `0x35` |
| `test_security_access_key_without_seed_is_sequence_error` | Key first → NRC `0x24` |
| `test_ecu_reset_returns_to_default_session` | Reset re-locks security (routine → `0x33`); ECU still `Running` |
| `test_vehicle_identification_announcement` | UDP `0x0001` → `0x0004`: VIN = DID `0xF190`, logical address `0x0001`, EID/GID, sync status |
| `test_vehicle_identification_with_eid` | EID match answered; foreign EID silence |
| `test_vehicle_identification_with_vin` | VIN match answered; foreign VIN silence |
| `test_vehicle_identification_version_ff` | Identification with version `0xFF` answered at `0x03` |
| `test_routing_activation_success` | `0x0005` → `0x0006` code `0x10`, diagnostics work after |
| `test_routing_activation_unsupported_type` | Type `0x42` → code `0x06`; supported type then succeeds |
| `test_diagnostic_before_routing_activation_nacked` | Diagnostic message pre-activation → NACK `0x8003`/`0x02` |
| `test_diagnostic_wrong_target_address_nacked` | Target ≠ `0x0001` → NACK `0x03` |
| `test_diagnostic_wrong_source_address_nacked` | Source ≠ activated tester → NACK `0x02` |
| `test_alive_check` | `0x0007` → tester address; `0x0000` before activation |
| `test_diagnostic_ack_precedes_response` | Positive ACK `0x8002` code `0x00` consumed before UDS response |
| `test_entity_status_and_power_mode` | `0x4001`/`0x4003` over TCP and UDP: node type, sockets, max data, ready |
| `test_unknown_payload_type_generic_nack` | Unknown type → generic NACK `0x0000`/`0x01` |

### `tests/test_someip_and_sd.py` — markers `someip`, `sd` (9)

| Test | Verifies |
| --- | --- |
| `test_sd_find_service_returns_offer` | OfferService for `0x1234`, instance 1, TTL > 0, endpoint option present |
| `test_someip_get_speed_round_trip` | Response type/return code, speed within 0–250 |
| `test_someip_set_cruise_target_and_speed_follows` | Set 60 km/h, speed reaches ≥ 50 within 10 s, reset to 0 |
| `test_someip_odometer_is_plausible` | Odometer > 0 |
| `test_someip_unknown_method_error` | Method `0x0BAD` → ERROR `0x03` |
| `test_someip_unknown_service_error` | Service `0x7777` → ERROR `0x02` |
| `test_someip_wrong_protocol_version_error` | Protocol version 2 → ERROR `0x06` |
| `test_someip_invalid_cruise_target_rejected` | Target 999 km/h → ERROR `0x01` |
| `test_sd_subscribe_and_speed_event_notification` | Subscribe → Ack; SpeedChanged notification received with plausible speed |

### `tests/test_native_apps.py` — marker `native` (9)

| Test | Verifies |
| --- | --- |
| `test_native_app_list_contains_cpu_burnout` | DID `0xF104`: cpu_burnout installed, `built_target` == platform, compatible |
| `test_native_app_start_requires_security_unlock` | Extended but locked start → NRC `0x33` |
| `test_cpu_burnout_short_run_finishes_with_result` | 2 s/1 thread/50 % run → finished, exit 0, result JSON sane |
| `test_native_app_results_routine` | Routine `0xFF10` subfunction `03` returns state + result |
| `test_cpu_burnout_stop_longer_run` | Stop a 30 s run → `stopped`, result duration < 30 |
| `test_native_app_already_running_rejected` | Second start while running → NRC `0x22` |
| `test_native_app_unknown_name_rejected` | Unknown app → NRC `0x31` |
| `test_native_app_parameter_caps_enforced` | Duration/threads/intensity out of range, unknown param → NRC `0x31`, nothing started |
| `test_native_app_malformed_options_rejected` | JSON without `app` → NRC `0x13` |

Native tests skip locally when the payload is not installed (see
`native_cpu_burnout` fixture); in CI `ECU_REQUIRE_NATIVE_APPS=1`
makes absence a failure.

Tests are order-independent and leave the vehicle stopped
(cruise target reset to 0) so the suite can run repeatedly against
the same ECU instance.

## Running locally

Docker ECU (default addressing):

```bash
./image/run_ecu.sh                       # ECU on 172.28.0.10
pip install -r system_tests/requirements.txt
cd system_tests && pytest -v
./image/run_ecu.sh --down
```

No-Docker ECU process:

```bash
./image/run_ecu.sh --local               # terminal 1
cd system_tests && ECU_HOST=127.0.0.1 pytest -v   # terminal 2
```

Native tests in the no-Docker flow need the payload built and the
ECU pointed at it, otherwise they skip with instructions:

```bash
cd native_apps && cmake --preset linux-x86_64 \
  && cmake --build --preset linux-x86_64 \
  && cmake --install build/linux-x86_64 --prefix build/linux-x86_64/dist
cd .. && ECU_NATIVE_APPS_DIR=$PWD/native_apps/build/linux-x86_64/dist \
  ECU_BIND_HOST=127.0.0.1 ECU_ADVERTISED_HOST=127.0.0.1 \
  python3 -m ecu.main                     # terminal 1
cd system_tests && ECU_HOST=127.0.0.1 ECU_REQUIRE_NATIVE_APPS=1 pytest -v
```

Subsets: `pytest -m diagnostics`, `pytest -m platform`, `pytest -m native`,
`pytest -m someip`, or a single test
`pytest tests/test_platform.py::test_ecu_booted_to_running -v`.
Markers are declared in `pytest.ini` and enforced with
`--strict-markers`.

## Adding a test

1. Pick the file matching the area (or create `tests/test_<area>.py`
   and register a marker in `pytest.ini` if you add one).
2. Request the `diag` / `someip` / `sd` fixtures — never open raw
   sockets to hard-coded addresses, and never import from `ecu/`.
3. Assert on wire behaviour (responses, NRCs, return codes, DID
   JSON), not on ECU internals.
4. Clean up shared state you changed (e.g. cruise target back to 0,
   session back to default) so tests stay order-independent.
5. If you need a new client capability, add it to the relevant
   client in `clients/`, implemented from [protocols.md](protocols.md).
6. Update the inventory table above and, if behaviour changed, the
   relevant docs (see [../AGENTS.md](../AGENTS.md)).

## CI behaviour

`.github/workflows/system-tests.yml` runs on push to `main`, pull
requests, and manual dispatch, on `ubuntu-latest`:

1. **Lint & compile check** — `python -m compileall ecu
   system_tests` and JSON validation of the ECU config.
2. **Native apps build (matrix)** — compile `native_apps/` for
   `linux-x86_64` (plus a 1 s `cpu_burnout` smoke run) and
   cross-compile `linux-arm64` (ELF architecture verified with
   `file`). QNX is not built in CI (SDP is licence-gated).
3. **System tests** (needs jobs 1+2) — build the ECU image with
   `INCLUDE_NATIVE_TEST_APPS=1`, start it
   with docker compose at `172.28.0.10`, poll TCP 13400 for up to
   60 s (dumping ECU logs and failing if it never opens), install
   pytest, run the suite with `ECU_HOST=172.28.0.10`,
   `ECU_REQUIRE_NATIVE_APPS=1` and JUnit XML
   output.
4. **Artifacts** — `system-test-results` containing
   `test-report.xml`, `pytest-output.txt`, `ecu-logs.txt` (uploaded
   even on failure).
5. **Teardown** — `docker compose down -v` always runs.

Flow diagram: [flow-diagrams.md](flow-diagrams.md#7-github-actions-ci-flow).
