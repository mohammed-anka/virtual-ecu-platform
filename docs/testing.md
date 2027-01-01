# System Testing

The `system_tests/` folder is a **black-box** pytest framework: tests
talk to the ECU only over Ethernet/IP (TCP/UDP), using test-side
clients that implement the wire protocols independently of the ECU
code. If the ECU and a client shared code, a protocol bug could
cancel itself out — they deliberately do not. The protocol reference
both sides are written against is [protocols.md](protocols.md).

The framework is modelled on Eclipse S-CORE's ITF (Integration
Testing Framework): a test says what it needs (capabilities, roles)
and the target profile decides how the ECU is reached and who
starts/stops it. See [ITF feature mapping](#itf-feature-mapping)
for what was adopted, what was not, and why.

## Layout

```
system_tests/
├── conftest.py            pytest adapter: options, gating, fixtures,
│                          traceability properties, evidence hooks
├── pytest.ini             testpaths, markers, strict-markers
├── requirements.txt       pytest>=8.0 (only dependency)
├── framework/             ITF-style core (test-side only, no ecu/ imports)
│   ├── targets.py         target profiles, capabilities, lifecycle,
│   │                      bring-up probe, plan, role factories
│   ├── logs.py            DLT capture/query over DID 0xF102
│   ├── evidence.py        evidence.json/html (+ plan/events at full)
│   └── cli.py             validate/plan/doctor/up/down/test
├── clients/
│   ├── diagnostic_client.py   UDS/DoIP client + NegativeResponse
│   ├── someip_client.py       SOME/IP client (retrying UDP calls)
│   └── sd_client.py           SD client; also receives notifications
├── tests/                 one file + one class per test case
│   ├── platform/          7 test cases, marker: platform
│   ├── diagnostics/       36 test cases, marker: diagnostics
│   ├── someip_and_sd/     9 test cases, markers: someip + sd
│   ├── native_apps/       9 test cases, marker: native
│   ├── ssh/               3 test cases, marker: ssh
│   ├── network_management/ 3 test cases, marker: nm
│   └── framework_tests/   27 test cases, marker: framework (21 offline)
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
| `ECU_TARGET` | `external` | Target profile: `external`, `docker`, `local`, `remote` |
| `ECU_ARTIFACTS` | `standard` | Evidence level: `none`, `standard`, `full` |
| `ECU_ARTIFACTS_DIR` | `itf-run/` | Evidence run directory |

Command-line equivalents (`--ecu-target`, `--ecu-host`,
`--ecu-diag-port`, `--ecu-someip-port`, `--ecu-sd-port`,
`--ecu-keep-target`, `--ecu-artifacts`, `--ecu-artifacts-dir`)
override the environment, which overrides profile defaults.
`pytest --ecu-plan` prints the bring-up plan and runs nothing;
`--ecu-strict-gating` fails collection instead of skipping when a
capability is missing.

## Target profiles and capabilities

| Profile | Lifecycle | Default host | Capabilities |
| --- | --- | --- | --- |
| `external` (default) | none — ECU already running (CI) | `172.28.0.10` | diagnostics, someip, sd, dlt_logs, native_apps, nm, ssh |
| `docker` | framework runs compose up/down | `172.28.0.10` | network set + `lifecycle`, `ssh` |
| `local` | framework spawns/stops ECU process | `127.0.0.1` | network set + `lifecycle` (no `ssh`: no sshd) |
| `remote` | none — bench/lab ECU | `ECU_HOST` (required) | network set |

Bring-up is observe-before-act: an owned lifecycle is only started
if the probe (TesterPresent + DID `0xF100` = `Running`) does not
already answer. Tests declare needs with
`@pytest.mark.requires_capability("diagnostics", ...)` and are
skipped on profiles that do not offer them. No profile offers
`tls` (plain DoIP only, by design). SSH is key-only root via the
Paramiko `SshManager`; the session NM keep-alive always sends the
valid NM payload so the ECU stays awake during the run.
`@pytest.mark.test_properties(fully_verifies=..., test_type=...)`
is written to JUnit XML properties and the evidence report,
together with the active profile/host.

## Test classes, base class and fixtures

Test cases are classes extending `framework.base.BaseTestCase`.
All APIs live on `EcuApiWrapper`, which the base class extends, so
tests call them through `self` — no fixture parameters, no manager
imports. Optional `setup()`/`teardown()` per class run around
each test method: `setup()` -> test -> `teardown()` (teardown
also on failure). Collection enforces the base class and rejects
direct fixture use (pytest built-ins exempt). The main `ecu`
fixture in `conftest.py` is bound automatically before `setup()`.

```python
from framework.base import BaseTestCase


class TestNetworkManagement(BaseTestCase):
    def setup(self):
        ...  # optional

    def test_keepalive(self):
        assert self.nm_manager.keepalive_running
        self.diagnostic_manager.send_uds("3E 00").validate()
        self.ssh_manager.execute("whoami")

    def teardown(self):
        ...  # optional
```

| Attribute | Provides |
| --- | --- |
| `self.nm_manager` | Session NM3 manager; keep-alive keeps ECU awake |
| `self.diagnostic_manager` | `DiagnosticManager` UDS API (fresh per test) |
| `self.ssh_manager` | Paramiko `SshManager`, key-only root |
| `self.diag` / `self.someip` / `self.sd` | Protocol clients (fresh per test, lazy, closed after) |
| `self.dlt_capture` | DLT capture started on first access; `stop()` diffs DID `0xF102` |
| `self.native_cpu_burnout` | `cpu_burnout` entry from DID `0xF104`; skips locally if absent, fails if `ECU_REQUIRE_NATIVE_APPS=1` |
| `self.config` / `self.ecu_config` | `EcuConfig` (SSH/diag/NM configuration) |
| `self.target` / `self.target_config` | Live target + resolved profile |
| `self.ecu_host`, `self.diag_port`, `self.someip_port`, `self.sd_port` | Connection parameters |
| `self.send_uds()`, `self.ssh_execute()`, `self.nm_status()`, `self.log` | Convenience shortcuts + logger |

## Output: execution log, JUnit XML, per-test data

Every run writes the output folder (`system_tests/output/`,
override `--ecu-output-dir` / `ECU_OUTPUT_DIR`):

```
output/
  execution.log     full log: framework/test logging, print
                    statements, per-phase results, tracebacks
  junit.xml         JUnit XML results
  test_cases_data/  one folder tree per pytest node id, e.g.
    tests/platform//TestPlatform/test_ecu_booted_to_running/
      execution.log   split log for this test case only
      result.json     outcome + duration
```

A failure is analysed from its own `test_cases_data/...` folder
without searching the full log. In GitHub Actions the output
folder is uploaded as the **system-test-results** artifact
(30-day retention) for analysis, and the end of the execution
page shows a job summary with total / passed / failed / error /
skipped counts (from `junit.xml`, via
`python -m framework.summary`), followed by a table of every
test case name with its result (✅ passed / ❌ failed /
⚠️ error / ⏭️ skipped) and duration.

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

## Test inventory (94 tests)

### `tests/platform/` — marker `platform` (7)

| Test | Verifies |
| --- | --- |
| `test_ecu_booted_to_running` | DID `0xF100`: state `Running`, history starts Off → Startup → Running |
| `test_all_applications_running` | DID `0xF101`: all 8 expected apps present and `Running` |
| `test_application_dependency_order` | Start order respects dependencies (DLT < SD < app; state < diagnostics) |
| `test_dlt_logs_are_queryable` | DID `0xF102`: non-empty logs, known contexts, valid levels/messages |
| `test_health_manager_reports_healthy` | DID `0xF103`: `someip_application` supervised and healthy |
| `test_restart_application_via_routine_control` | Extended + unlock → restart `someip_application`; count ≥ 1; SOME/IP answers again |
| `test_restart_requires_security_unlock` | Restart while locked → NRC `0x33` |

### `tests/diagnostics/` — marker `diagnostics` (36)

| Test | Verifies |
| --- | --- |
| `test_doip_protocol_version_is_iso_13400_2019` | Raw routing activation + diagnostic message, every frame version `0x03`/inverse `0xFC`, ACK before response |
| `test_doip_old_protocol_version_rejected` | Version `0x02` (2012) frame gets no response |
| `test_tester_present` | `3E 00` → `7E 00` |
| `test_diagnostic_manager_dict_list_and_validation` | `DiagnosticManager.send_uds` dict/list/positive/NRC validation |
| `test_diagnostic_manager_config_and_dids` | `EcuConfig` addresses; DID `0xF100` boot count, `0xF105` NM |
| `test_ecu_reset_1101_performs_restart` | `11 01` -> `51 01`, real restart, boot count increments |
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

### `tests/someip_and_sd/` — markers `someip`, `sd` (9)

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

### `tests/native_apps/` — marker `native` (9)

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

### `tests/ssh/` — marker `ssh` (3)

| Test | Verifies |
| --- | --- |
| `test_ssh_execute_command_as_root` | Paramiko `SshManager.execute("whoami")` -> root, Linux |
| `test_ssh_execute_reports_exit_status` | Exit status/stdout captured |
| `test_ssh_password_authentication_is_rejected` | Password auth disabled; key-only |

### `tests/network_management/` — marker `nm` (3)

| Test | Verifies |
| --- | --- |
| `test_nm_keepalive_keeps_ecu_awake` | Keep-alive running, NM Awake, DID `0xF105` config (2 s/5 s) |
| `test_nm_invalid_payload_sleeps_then_valid_wakes` | Invalid payload -> Sleep after debounce; valid -> Awake/Running |
| `test_nm_stopped_keepalive_sleeps_then_valid_wakes` | Stopped keep-alive -> Sleep; valid -> Awake/Running |

### `tests/framework_tests/` — marker `framework` (27, 21 offline)

| Test | Verifies |
| --- | --- |
| `test_default_profile_is_external_fixed_ip` | Default profile/host/lifecycle/capabilities |
| `test_profiles_offer_expected_capabilities` | Profile set; lifecycle only on docker/local; no exec/ssh/tls anywhere |
| `test_env_and_explicit_overrides_win_over_profile` | CLI > env > profile precedence |
| `test_remote_profile_requires_host` | Remote without `ECU_HOST` rejected; with host resolves |
| `test_invalid_profile_and_port_rejected_before_bring_up` | Validation fails before touching hardware |
| `test_capability_gating_and_plan` | Missing-capability computation; deterministic JSON plan |
| `test_restart_without_lifecycle_capability_is_refused` | External target cannot be restarted by the framework |
| `test_dlt_log_filter_and_capture_diff` | DLT filter + baseline/diff capture |
| `test_evidence_levels_write_json_and_html` | Evidence levels and artifact files |
| `test_cli_validate_and_plan` | `framework` CLI validate/plan, invalid target exit code |
| `test_ci_plan_docs_only_runs_nothing` | Docs/agent-docs-only changes plan no execution |
| `test_ci_plan_test_changes_run_targeted_suites` | Test/client/native changes plan targeted suites |
| `test_ci_plan_ecu_and_framework_changes_run_everything` | ECU/image/workflow/framework/unknown changes plan full run |
| `test_ci_plan_manual_request_and_draft` | Manual suite overrides detection; draft PRs run nothing |
| `test_target_roles_and_dlt_capture` | Online: target roles + DLT capture against the ECU |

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

Framework-managed targets (no manual ECU start):

```bash
cd system_tests
pytest --ecu-target=local -v    # spawn ECU process, tear down after
pytest --ecu-target=docker -v   # compose up/down around the session
pytest -m offline -v            # framework tests only, no ECU needed
python3 -m framework plan --target local    # validate/plan/doctor/up/down/test
python3 -m framework test --target local -- -m diagnostics
```

Every run writes evidence (`itf-run/evidence.json` +
`evidence.html`; `--ecu-artifacts=full` adds `plan.json` and
`events.jsonl`, `none` disables). JUnit XML is unchanged.

Subsets: `pytest -m diagnostics`, `pytest -m platform`, `pytest -m native`,
`pytest -m someip`, or a single test
`pytest tests/platform/test_ecu_booted_to_running.py -v`.
Markers are declared in `pytest.ini` and enforced with
`--strict-markers`.

## Adding a test

1. Create a new file for the test case in the suite folder
   matching the area: `tests/<suite>/test_<case>.py` (each test
   case has its own file and its own class; collection enforces
   one test case per file). Register a marker in `pytest.ini`
   if you add a new suite.
2. Extend `BaseTestCase` in a class named after the case and use `self.diag` / `self.someip` / `self.sd` — never open raw
   sockets to hard-coded addresses, and never import from `ecu/`.
3. Assert on wire behaviour (responses, NRCs, return codes, DID
   JSON), not on ECU internals.
4. Clean up shared state you changed (e.g. cruise target back to 0,
   session back to default) so tests stay order-independent.
5. If you need a new client capability, add it to the relevant
   client in `clients/`, implemented from [protocols.md](protocols.md).
6. Update the inventory table above and, if behaviour changed, the
   relevant docs (see [../AGENTS.md](../AGENTS.md)).
7. Declare what the test needs: area marker +
   `requires_capability(...)`, and `test_properties(...)` when it
   verifies a named requirement. Never hard-code addresses or
   lifecycle handling in a test — that is the profile's job.

## ITF feature mapping

Adopted from Eclipse S-CORE ITF (pytest-based, target-agnostic,
capability model with Docker/QEMU/hardware plugins, DLT and
traceability plugins, JUnit results):

| ITF feature | Here |
| --- | --- |
| Target abstraction, same tests on Docker/QEMU/hardware | Target profiles `external`/`docker`/`local`/`remote`; same 94 tests on each |
| Capability-based `Target`, `@requires_capabilities` skip | Capabilities + `requires_capability` marker gating (`--ecu-strict-gating` for hard failure) |
| Plugin-managed lifecycle (start container/VM, connect hardware) | `docker` compose and `local` process lifecycles; `external`/`remote` observe-only; observe-before-act probe |
| `target` fixture, roles instead of addresses | `BaseTestCase`/`EcuApiWrapper`: tests use only `self.<name>`; main `ecu` fixture bound automatically |
| DLT plugin (capture/query) | `dlt_capture` fixture over DID `0xF102` (our DLT is DLT-style, no daemon wire protocol) |
| Attribute plugin (traceability in JUnit XML) | `test_properties` marker → JUnit properties + evidence |
| Target file + overrides, plan/validate before hardware | Profiles + env/CLI overrides; `--ecu-plan`, `framework validate/plan/doctor` |
| Evidence artifacts (`evidence.html/json`, levels) | `itf-run/` evidence at `none`/`standard`/`full` |
| CLI lifecycle (`up/down/test`) | `python3 -m framework up/down/test` (docker target; local `up` leaves the process running) |

Not adopted, deliberately:

- **Bazel `py_itf_test` / `itf_target` build integration** — this
  repo has no Bazel; GitHub Actions + pytest is the runner. Adding
  Bazel for one ECU would be weight without benefit.
- **OCTO planner, capability contracts/packs, target-file YAML** —
  ITF composes arbitrary targets from self-describing parts; we
  have one ECU and four profiles, so a validated profile table
  gives the same guarantees without a planner.
- **QEMU/serial packs** — SSH is covered by the Paramiko
  `SshManager` role instead of an ITF pack; QEMU is a
  documented sketch. If a QEMU/bench target becomes real, it lands
  as a new profile first.
- **pcap capture, core-dump extraction, requirement-database
  traceability** — no current need; listed as roadmap below.

Roadmap candidates (not in this change): QEMU profile when the
QEMU image is real; pcap capture around SOME/IP-SD; per-test ECU
restart/isolation using the `lifecycle` capability; requirement IDs in `test_properties`
once requirements exist as data.

## CI behaviour

CI is **change-aware**: it does not execute everything on every
commit or push. A first `changes` job classifies the changed files
with `system_tests/framework/ci_plan.py` (unit-tested offline) and
the rest of the pipeline follows the plan:

| Change | Execution |
| --- | --- |
| Docs, agent docs (`AGENTS.md`), other non-target files only | **None.** Required checks report as a no-op so branch protection stays satisfiable; nothing is built or tested |
| Test files / test clients | **Targeted suites** for what changed (e.g. `tests/diagnostics/` → `-m diagnostics`; diagnostic client → diagnostics + platform + native) |
| Native payload code (`native_apps/`) | Native build matrix + native suite |
| ECU code (`ecu/`), image, workflow, test-framework core | **Everything** — ECU changes are major: lint, native matrix, full 66-test suite |
| Unknown paths / no file list | Everything (fail safe) |
| Draft PR | None, until marked ready for review |
| Manual dispatch | Exactly the requested `suite` (`all`, `diagnostics`, `platform`, `someip`, `sd`, `native`, `framework`, `ssh`, `nm`, `offline`, `none`) — a tester request overrides detection |

New commits on a PR cancel the previous in-progress run for that
PR, so execution happens once for the latest state, not once per
commit pushed in a burst.

When execution does run, on `ubuntu-latest`:

1. **Lint & compile check** (required) — `python -m compileall ecu
   system_tests` and JSON validation of the ECU config; a no-op
   echo for docs-only changes.
2. **Native apps build (matrix)** — only when the plan calls for
   it: compile `native_apps/` for `linux-x86_64` (plus a 1 s
   `cpu_burnout` smoke run) and cross-compile `linux-arm64` (ELF
   architecture verified with `file`). QNX is not built in CI
   (SDP is licence-gated).
3. **System tests against virtual ECU** (required) — build the ECU
   image (native payloads included only when native tests are
   selected), start it with docker compose at `172.28.0.10`, poll
   TCP 13400, install pytest, run the planned marker selection (or
   the full suite) with JUnit XML output. `ECU_REQUIRE_NATIVE_APPS=1`
   whenever native tests are selected, so absence fails, never
   silently skips. A no-op echo for docs-only changes; no ECU is
   built for the `offline` suite.
4. **Artifacts** — `system-test-results` containing
   `test-report.xml`, `pytest-output.txt`, `ecu-logs.txt` and the
   `itf-run/` evidence (uploaded even on failure).
5. **Teardown** — `docker compose down -v` whenever an ECU was
   started.

Flow diagram: [flow-diagrams.md](flow-diagrams.md#7-github-actions-ci-flow).


## Capture: DLT streaming/filtering + packet sniffing/filtering

- **DLT live capture**: `capture = self.dlt_stream.start(
  contexts=("DEM",), max_level="WARN")`, then
  `capture.wait_for("DTC")`, `capture.query(contains=...)`,
  `capture.stop()`, `export_jsonl/text`. Filtering by
  context(s), level(s)/max_level, contains and regex, applied
  server-side (ECU TCP 3490) and client-side (`DltFilter`).
  Snapshot/diff capture remains `self.dlt_capture`.
- **Packet sniffing**: every framework client/manager records
  tx/rx packets (DoIP, SOME/IP, SD, NM) into a session sniffer.
  `capture = self.packet_capture.start()`, then filter with
  `capture.query(protocol="doip", uds_sid=0x19)`,
  `capture.assert_seen(protocol="someip", someip_service=0x1234)`,
  `capture.wait_for(...)`, `export_jsonl(...)`,
  `export_pcap(...)` (Wireshark-openable). Filters: protocol,
  direction, port, host, contains_hex/text, uds_sid,
  someip_service/method, length range, hex regex
  (`PacketFilter`). Raw AF_PACKET sniffing is attempted by
  `try_raw_sniff()` when privileges allow; instrumented capture
  always works. Every test's packets are also dumped to
  `output/test_cases_data/<node-id>/packets.jsonl` + `packets.pcap`.
- **DTCs**: `self.diagnostic_manager.read_dtcs()`,
  `dtc_count()`, `supported_dtcs()`, `dtc_extended_data(code)`,
  `clear_dtcs()`, `fault_memory_status()`.

- **Whole-execution recording**: every run records DLT and
  tcpdump for the whole execution into `output/` (`dlt.jsonl`,
  `dlt.log`, `packets.jsonl`, `packets.pcap`), and the slice for
  each test case into its `test_cases_data/<node-id>/` folder
  (same four files).
- **DLT recorder (BMW CarIT python-dlt API)**:
  `rec = self.dlt_recorder.start("x.dlt", context="DEM",
  max_level="WARN")`, `rec.wait_for("DTC")`, `rec.stop()`,
  `rec.query(contains="DTC")`. Records binary AUTOSAR DLT
  storage format; parsing uses BMW CarIT python-dlt
  (`dlt.dlt.load`, needs libdlt) when installed, else the
  built-in parser for the same format.
- **Tcpdump tool**: `rec = self.tcpdump.start("x.pcap",
  bpf="host 172.28.0.10")`, `rec.stop()`,
  `rec.filter(protocol="doip", contains_hex="03FC0004")`,
  `rec.export_filtered("y.pcap", ...)`. Uses the real tcpdump
  binary when permitted, else the instrumented sniffer
  (`rec.mode` says which).
