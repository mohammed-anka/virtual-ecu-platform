# Virtual ECU Architecture

## Boot sequence

1. `ecu/main.py` loads `ecu/config/ecu_config.json` (env overrides:
   `ECU_BIND_HOST`, `ECU_ADVERTISED_HOST`, `ECU_DIAG_PORT`,
   `ECU_SOMEIP_PORT`, `ECU_SD_PORT`, `ECU_PERSISTENCY_PATH`,
   `ECU_CONFIG`).
2. Platform components are constructed and registered with the
   **Execution Manager** using the dependency graph from the config.
3. `start_all()` starts applications in topological (dependency) order:
   `dlt_manager → persistency / state_manager / health_manager →
   someip_sd → someip_application`, `diagnostic_manager` after the
   state manager. The State Manager moves **Off → Startup** when it
   starts.
4. VehicleService is offered through **SOME/IP-SD** and the ECU state
   moves **Startup → Running**. Testers can now connect.
5. On SIGTERM/SIGINT the ECU moves **Running → Shutdown**, stops
   applications in reverse order, and the State Manager ends at **Off**.

## State machine

```
Off ──► Startup ──► Running ──► Update ──► Running
              │          │           │
              └──────────┴─────┬─────┘
                               ▼
                           Shutdown ──► Off
```

Illegal transitions raise `StateTransitionError`; listeners are
notified after each successful transition. Current state and history
are readable over diagnostics (DID `0xF100`).

## Addressing

| Item | Value |
| --- | --- |
| ECU ethernet address | `172.28.0.10` (fixed, docker bridge `172.28.0.0/24`) |
| Diagnostics | TCP `13400` (DoIP port) |
| SOME/IP VehicleService | UDP `30501`, service `0x1234`, instance `0x0001` |
| SOME/IP-SD | UDP `30490`, multicast `224.0.0.1` joined when available; unicast to the ECU address always answered |

The SD offer carries an IPv4 Endpoint option with the advertised host
(`ECU_ADVERTISED_HOST`, default `172.28.0.10`) and the SOME/IP port, so
consumers learn where to send method calls — in CI that is the fixed
container IP; locally it can be `127.0.0.1`.

## Wire formats

### SOME/IP

16-byte header: Service ID, Method/Event ID, Length (bytes after the
length field), Client ID, Session ID, Protocol Version (`0x01`),
Interface Version (`0x01`), Message Type (`0x00` request, `0x02`
notification, `0x80` response, `0x81` error), Return Code
(`0x00` E_OK, `0x02` E_UNKNOWN_SERVICE, `0x03` E_UNKNOWN_METHOD,
`0x06` E_WRONG_PROTOCOL_VERSION, …). Payloads are big-endian
`float32`/`float64` as listed in the README.

### SOME/IP-SD

SOME/IP message with Service ID `0xFFFF`, Method ID `0x8100`. Payload:
flags, entries array, options array. Entries are 16 bytes (type,
option indexes/counts, service ID, instance ID, major version, 24-bit
TTL, minor version / eventgroup). Types: FindService `0x00`,
OfferService `0x01`, SubscribeEventgroup `0x06`,
SubscribeEventgroupAck `0x07`. The IPv4 Endpoint option (type `0x04`)
carries host, protocol (`0x11` UDP) and port. Offers live in a
registry and expire after their TTL.

### Diagnostics (UDS over DoIP framing)

TCP frames: DoIP header (version `0x02`, inverse `0xFD`, payload type
`0x8001`, length) + UDS payload.

| SID | Service | Notes |
| --- | --- | --- |
| `0x10` | DiagnosticSessionControl | `0x01` default, `0x02` programming, `0x03` extended; returns P2/P2* |
| `0x11` | ECUReset | `0x01` hard reset: session/security reset, ECU stays Running |
| `0x22` | ReadDataByIdentifier | see DID table below |
| `0x27` | SecurityAccess | `0x01` request seed, `0x02` send key |
| `0x31` | RoutineControl | routine `0xFF01` restart application (name in payload); extended session + unlock required |
| `0x3E` | TesterPresent | `0x00`, suppress-positive-response bit honoured |

Negative response: `0x7F <SID> <NRC>` — `0x11` serviceNotSupported,
`0x12` subFunctionNotSupported, `0x22` conditionsNotCorrect, `0x24`
requestSequenceError, `0x31` requestOutOfRange, `0x33`
securityAccessDenied, `0x35` invalidKey.

**Seed/key algorithm** (deliberately simple and documented for
testers): `key = rotate_left_32(seed XOR 0xDEADBEEF, 3)`.

| DID | Content |
| --- | --- |
| `0xF190` | VIN (17 chars) |
| `0xF189` / `0xF191` / `0xF18C` | SW version / HW version / serial number |
| `0xF100` | JSON: ECU state + transition history |
| `0xF101` | JSON: applications (state, dependencies, restart count, uptime) |
| `0xF102` | JSON: recent DLT log records |
| `0xF103` | JSON: health-manager heartbeat status |

## Platform components

- **Execution Manager** — dependency-ordered start/stop, per-app state
  (Stopped/Starting/Running/Stopping/Failed), restart policies
  (`always` / `on_failure` / `never`; `state_manager` is `never`),
  restart counters and uptime, exposed via DID `0xF101` and
  RoutineControl `0xFF01`.
- **State Manager** — guarded function-group state machine (above).
- **DLT Manager** — contexts (`BOOT`, `EMGR`, `STAT`, `SOME`, `SD`,
  `DIAG`, `HLTH`, `PERS`), levels FATAL…VERBOSE, 1000-record ring
  buffer, console echo, query via DID `0xF102`.
- **Health Manager** — heartbeat deadlines with a watchdog thread;
  misses are logged to DLT and visible via DID `0xF103`.
- **Persistency** — atomic JSON key-value store (Docker volume at
  `/var/lib/virtual-ecu`); cruise target and odometer survive restarts.

## CI flow

GitHub Actions builds `image/Dockerfile`, starts the ECU with
`image/docker-compose.yml` (fixed IP `172.28.0.10` on the
`vehicle-ethernet` bridge), waits for TCP 13400, then runs
`pytest` in `system_tests/` with `ECU_HOST=172.28.0.10`. The runner
reaches the container IP directly, so tests exercise the real network
path — no port publishing tricks. Reports and ECU logs are uploaded as
artifacts; the ECU is always torn down.
