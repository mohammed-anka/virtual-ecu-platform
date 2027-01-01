# Components

Per-component deep dive. Every component is a package under `ecu/`
with `start()`/`stop()` so the Execution Manager can supervise it,
and each logs to the DLT Manager under its own context ID.
Configuration lives in `ecu/config/ecu_config.json` unless noted.
Wire formats are in [protocols.md](protocols.md).

## Execution Manager

- **Path:** `ecu/execution_manager/execution_manager.py`
- **DLT context:** `EMGR`
- **Responsibility:** application lifecycle supervision —
  registration, dependency-ordered start/stop, single-app restart,
  and introspection (state, restart count, uptime, last error).

Public API:

| Symbol | Purpose |
| --- | --- |
| `AppSpec(name, app, dependencies, restart_policy)` | Registration record; `app` is anything with `start()`/`stop()`; policy ∈ `always`/`on_failure`/`never` |
| `CallableApp(start_fn, stop_fn)` | Adapter for plain callables |
| `ExecutionManager.register(spec)` | Add an app (duplicate name → `ValueError`) |
| `start_all()` / `stop_all()` | Topological start / reverse-order stop; cycle or unknown dependency → `ValueError` |
| `start_app(name)` / `stop_app(name)` | Single-app control; no-ops if already in target state |
| `restart_app(name) -> dict` | Stop+start, increments restart count; `RuntimeError` if policy `never`, `KeyError` if unknown |
| `app_info(name)` / `list_apps()` | Introspection dicts, `list_apps` in start order |

Interactions: driven by `ecu/main.py` at boot/shutdown; exposed to
testers via DID `0xF101` (list) and RoutineControl `0xFF01`
(restart). A failing `start()` marks the app `Failed`, records
`last_error`, and re-raises — boot fails loudly rather than running
half an ECU. A failing `stop()` is recorded but shutdown continues.
Automatic restart on crash is **not** implemented; policies other
than `never` are metadata (see
[architecture.md](architecture.md#limitations-and-stubs)).

## State Manager

- **Path:** `ecu/state_manager/state_manager.py`
- **DLT context:** `STAT`
- **Responsibility:** the ECU/function-group state machine
  (Off/Startup/Running/Update/Shutdown) with guarded transitions.

Public API: `EcuState` enum, `ALLOWED_TRANSITIONS` table,
`StateTransitionError`, and `StateManager` with `start()`
(Off → Startup), `stop()` (→ Shutdown → Off), `transition(target)`,
`can_transition(target)`, `state`, `history` (list of state names,
starting `["Off"]`), `add_listener(fn)` — listeners receive
`(previous, target)` after each transition.

Config: none. Interactions: started/stopped by the Execution
Manager (policy `never`); `ecu/main.py` requests Running/Shutdown;
state + history readable via DID `0xF100`. Full diagram and
transition table: [state-diagrams.md](state-diagrams.md#1-ecu-state-machine).

## SOME/IP application (VehicleService)

- **Path:** `ecu/someip/someip.py`
- **DLT context:** `SOME`
- **Responsibility:** host VehicleService (`0x1234`, instance
  `0x0001`) over UDP, run the vehicle simulation, notify event
  subscribers.

Wire API (payloads big-endian):

| ID | Kind | Name | Request → Response |
| --- | --- | --- | --- |
| `0x0001` | method | GetSpeed | — → `float32` km/h |
| `0x0002` | method | SetCruiseTarget | `float32` km/h (0–250) → accepted `float32` |
| `0x0003` | method | GetOdometer | — → `float64` km |
| `0x8001` | event | SpeedChanged | notification `float32` km/h, eventgroup 1 |

Code API: `SomeIpMessage` dataclass, `encode_message` /
`decode_message`, `MessageType` / `ReturnCode` enums, and
`SomeIpApplication(bind_host, port, vehicle_config, dlt,
persistency, health)` with `start()`/`stop()`,
`add_subscriber(address)` / `remove_subscriber(address)`,
`speed_kmh`, `set_cruise_target(kmh)`.

Behaviour notes:

- Simulation tick 200 ms: speed moves toward the cruise target by at
  most 2 km/h per tick (≈10 km/h per second), never below 0;
  odometer integrates speed. Subscribers are notified when speed
  changes by ≥ 0.5 km/h, and once immediately on subscribing.
- Cruise target is persisted on every set; odometer on stop; both
  restored on start (config `vehicle` provides initial values:
  speed 0, target 0, odometer 42137.5 km).
- Registers health heartbeat `someip_application` (5 s deadline),
  fed from the simulation loop.
- Validation: wrong protocol version → error `0x06`; wrong service
  → `0x02`; unknown method → `0x03`; SetCruiseTarget payload ≠ 4
  bytes → `0x09`; target outside 0–250 → `0x01`. Interface version
  is not checked. Malformed datagrams are dropped and logged.

## SOME/IP-SD

- **Path:** `ecu/someip_sd/someip_sd.py`
- **DLT context:** `SD` (padded to `SD  ` in console output)
- **Responsibility:** service discovery — offer registry with TTL,
  FindService answers, SubscribeEventgroup acknowledgements.

Code API: `EntryType`, `SdEntry`, `encode_sd_payload` /
`decode_sd_payload`, `ServiceRegistry` (`offer`, `find` with lazy
TTL expiry, `entries`), and `SomeIpSdServer(bind_host, port,
advertised_host, multicast_group, dlt, on_subscribe)` with
`start()`/`stop()` and
`offer_service(service_id, instance_id, service_port, major, minor, ttl)`.

Behaviour notes:

- Listens on UDP 30490; joins multicast `224.0.0.1` if possible
  (failure only logged) and always answers unicast.
- Offer-refresh loop re-offers every 2 s so the 10 s TTL never
  lapses while running; multicast send is attempted, failures
  ignored.
- FindService → unicast OfferService entries with IPv4 Endpoint
  option (`advertised_host:service_port`). Unknown service → no
  reply.
- SubscribeEventgroup → Ack entry, then the `on_subscribe(entry,
  address)` callback (wired in `ecu/main.py` to
  `SomeIpApplication.add_subscriber` for VehicleService).
- SD session ID increments per message sent.

Config: `network.someip_sd_port`, `network.someip_sd_multicast`,
`network.advertised_host`, and the `services` list (offered at boot
by `ecu/main.py`).

## Diagnostic Manager

- **Path:** `ecu/diagnostic_manager/diagnostic_manager.py`
- **DLT context:** `DIAG`
- **Responsibility:** DoIP entity (ISO 13400-2:2019) on TCP+UDP
  port 13400 — vehicle identification/announcement, routing
  activation, alive check, entity status, power mode, diagnostic
  ACK/NACK — carrying UDS (ISO 14229 subset); per-connection
  routing-activation + tester session state.

Code API: `DiagnosticManager(bind_host, port, ecu_identity,
state_manager, execution_manager, dlt, health_manager, doip_config)`,
`bind_execution_manager(em)` (late wiring), `start()`/`stop()`,
`handle_uds(session, request) -> bytes | None`,
`vehicle_announcement_payload()`, `compute_security_key(seed)`,
`encode_doip_frame(payload_type, payload)`, plus payload-type /
ACK/NACK / SID / NRC / DID constants. Config `diagnostics`:
`logical_address` (default `0x0001`),
`default_tester_logical_address` (`0x0E80`), `eid`, `gid`,
`announcement_enabled`, `announcement_target`.

Services: `0x10` session control, `0x11` ECUReset (session/security
reset only), `0x22` ReadDataByIdentifier, `0x27` SecurityAccess,
`0x31` RoutineControl `0xFF01` restart app, `0x3E` TesterPresent.
Full tables: [protocols.md](protocols.md#doip-iso-13400-22019-and-uds-diagnostics).

Behaviour notes: listen backlog 8, thread per tester, 30 s socket
timeout, TCP frames with a bad DoIP header pattern close the
connection, diagnostic messages before routing activation are
NACKed (`0x8003`/`0x02`), positive ACK `0x8002` precedes the UDS
response, suppress-positive-response bit honoured for `0x10`/`0x3E`. Identity
DIDs come from config `ecu`; platform DIDs (`0xF100`–`0xF103`) read
live state from the managers.

## DLT Manager

- **Path:** `ecu/dlt_manager/dlt_manager.py`
- **DLT context:** `DLT` (its own start/stop); all components log
  through it
- **Responsibility:** DLT-style logging — timestamped records with
  context ID and level, bounded ring buffer, console echo.

Code API: `LogLevel` (FATAL 1 … VERBOSE 6) and
`DltManager(capacity=1000, echo=True)` with
`log(context, level, message)`, convenience `fatal/error/warn/info/
debug(context, message)`, and
`query(context=None, max_level=None, limit=50)`.

Records are dicts: `timestamp_s` (seconds since DLT creation,
monotonic), `context`, `level` (name), `message`. Contexts in use:
`BOOT`, `EMGR`, `STAT`, `SOME`, `SD`, `DIAG`, `HLTH`, `PERS`, `DLT`.
Testers retrieve the latest 50 records as JSON via DID `0xF102`;
operators see the console echo in container logs. This is not the
AUTOSAR DLT wire protocol.

## Health Manager

- **Path:** `ecu/health_manager/health_manager.py`
- **DLT context:** `HLTH`
- **Responsibility:** heartbeat watchdog supervision.

Code API: `HealthManager(dlt, check_interval_s=0.5)` with
`supervise(name, deadline_s=5.0)`, `heartbeat(name)`, and
`status() -> {name: {healthy, age_s, deadline_s}}`. The watchdog
thread checks every 0.5 s; a missed deadline flips `healthy` to
false and logs a DLT error once (until the next heartbeat).

Currently supervised: `someip_application` only. Status is exposed
via DID `0xF103`. No recovery action (restart etc.) is taken on a
miss — observation only.

## Persistency

- **Path:** `ecu/persistency/persistency.py`
- **DLT context:** `PERS`
- **Responsibility:** key-value storage surviving restarts.

Code API: `Persistency(path, dlt)` with `start()` (load JSON,
unreadable file → start empty with a warning), `stop()` (flush),
`get(key, default)`, `set(key, value)` (flushes immediately).
Writes are atomic: temp file + `os.replace`.

Config: `persistency.path` (default `/tmp/virtual-ecu/
persistency.json`; image sets `/var/lib/virtual-ecu/
persistency.json` on a Docker volume; override with
`ECU_PERSISTENCY_PATH`). Keys in use: `cruise_target_kmh`,
`odometer_km`. Values must be JSON-serialisable.

## Native App Manager

- **Responsibility:** supervise on-target native test payloads from
  `native_apps/` (e.g. `cpu_burnout`). Separate from the Execution
  Manager because platform apps are in-process Python objects, while
  payloads are external subprocesses needing manifest/target checks,
  parameter caps, timeouts and result capture. The Execution
  Manager supervises this manager as a platform application.
- **Discovery:** scans `ECU_NATIVE_APPS_DIR` (default
  `/opt/ecu/native_apps`) for `<app>/manifest.json` on every query.
  Manifests declare entry binary, `supported_targets`, parameter
  ranges/defaults and safety limits; packaging stamps
  `built_target` {os, arch}. A payload whose `built_target` does not
  match the platform (`ECU_PLATFORM_OS`/`ECU_PLATFORM_ARCH`,
  defaulting to the host) is refused at start (NRC `0x22`), never
  exec'd.
- **Lifecycle:** `idle -> running -> finished | failed | stopped`.
  One instance per app; argv built only from manifest-declared
  parameters; hard timeout = `duration_sec` + 10 s then kill;
  stop = SIGTERM, 3 s grace, SIGKILL. Last JSON line on stdout is
  the result; exit code and stderr tail are kept.
- **Interfaces:** RoutineControl `0xFF10` (start/stop/results,
  start/stop gated by extended session + SecurityAccess), DID
  `0xF104` (platform + app list/state/result), DLT context `NAPP`,
  Health Manager heartbeat `native:<app>` while running.
- **Files:** `ecu/native_app_manager/native_app_manager.py`;
  payloads and build system in `native_apps/` (see its README).

## Runtime wiring (`ecu/main.py`, `ecu/config.py`, `ecu/udp.py`)

`VirtualEcu(config)` constructs components, maps config app names to
objects (unknown names skipped with a warning), registers them, and
implements `boot()` / `shutdown()` / `run()` (signal handling).
`load_config()` merges JSON with environment overrides (listed in
[architecture.md](architecture.md#boot-sequence)).
`ecu/udp.py:send_datagram` sends UDP normally, falling back to a
briefly-connected socket in sandboxes that block unconnected
`sendto`; callers rebind afterwards to keep receiving.

## Network Manager (NM3)

- **Path:** `ecu/network_manager/network_manager.py`
- AUTOSAR NM3-style adaptive application (UDP 30502) interacting
  with the State Manager: valid payload `4E4D3301` keeps/wakes the
  ECU; invalid payload or silence sleeps it after the 2 s debounce
  (bus-sleep timeout 5 s). Status payload `4E4D3302` answered in
  any state. DID `0xF105` exposes NM status/config.
