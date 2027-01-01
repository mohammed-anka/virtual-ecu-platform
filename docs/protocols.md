# Protocols (Wire-Format Reference)

Everything a tester needs to talk to the ECU from scratch. All
multi-byte fields are **big-endian**. The test clients in
`system_tests/clients/` are independent implementations of this
document — if code and doc ever disagree, the tests are the arbiter
and one of them is a bug.

Addressing recap: ECU `172.28.0.10`, diagnostics TCP `13400`,
SOME/IP UDP `30501`, SOME/IP-SD UDP `30490`.

## SOME/IP

Transport: UDP. One SOME/IP message per datagram. Header is 16 bytes
(AUTOSAR PRS_SOMEIPProtocol layout):

| Offset | Size | Field | Value / notes |
| --- | --- | --- | --- |
| 0 | 2 | Service ID | `0x1234` VehicleService; `0xFFFF` = SD |
| 2 | 2 | Method/Event ID | methods `< 0x8000`, events `≥ 0x8000` |
| 4 | 4 | Length | bytes after this field = 8 + payload length |
| 8 | 2 | Client ID | echoed in responses; 0 in notifications |
| 10 | 2 | Session ID | echoed in responses; 0 in notifications |
| 12 | 1 | Protocol Version | `0x01` (checked) |
| 13 | 1 | Interface Version | `0x01` (not checked by ECU) |
| 14 | 1 | Message Type | see below |
| 15 | 1 | Return Code | see below; `0x00` in requests |
| 16 | … | Payload | per method/event |

Message types: `0x00` REQUEST, `0x01` REQUEST_NO_RETURN,
`0x02` NOTIFICATION, `0x80` RESPONSE, `0x81` ERROR.

Return codes used: `0x00` E_OK, `0x01` E_NOT_OK (value out of
range), `0x02` E_UNKNOWN_SERVICE, `0x03` E_UNKNOWN_METHOD,
`0x06` E_WRONG_PROTOCOL_VERSION, `0x09` E_MALFORMED_MESSAGE.
(`0x04` E_NOT_READY, `0x05` E_TIMEOUT, `0x07`
E_WRONG_INTERFACE_VERSION are defined in code but never sent.)

### VehicleService (`0x1234`, instance `0x0001`)

| ID | Name | Request payload | Response payload |
| --- | --- | --- | --- |
| `0x0001` | GetSpeed | empty | `float32` speed km/h |
| `0x0002` | SetCruiseTarget | `float32` target km/h, 0–250 | `float32` accepted target |
| `0x0003` | GetOdometer | empty | `float64` odometer km |
| `0x8001` | SpeedChanged (event, eventgroup 1) | — | notification `float32` km/h |

Example GetSpeed request (client 1, session 1):
`12 34 00 01 00 00 00 08 00 01 00 01 01 01 00 00`.
Response has message type `0x80`, length 12, and a 4-byte float.

Semantics: speed chases the cruise target at ≤ 10 km/h per second;
notifications fire on ≥ 0.5 km/h change and once on subscription.
`REQUEST_NO_RETURN` executes the method without a positive response
(error replies are still sent).

## SOME/IP-SD

Transport: UDP 30490. SD messages are SOME/IP messages with Service
ID `0xFFFF`, Method ID `0x8100`, Message Type NOTIFICATION.
Payload layout:

| Field | Size | Value |
| --- | --- | --- |
| Flags | 1 | ECU sends `0xC0` (reboot + unicast supported) |
| Reserved | 3 | `0x000000` |
| Length of Entries Array | 4 | bytes |
| Entries | 16 each | see below |
| Length of Options Array | 4 | bytes |
| Options | variable | see below |

Entry (16 bytes):

| Offset | Size | Field | Notes |
| --- | --- | --- | --- |
| 0 | 1 | Entry Type | `0x00` FindService, `0x01` OfferService, `0x06` SubscribeEventgroup, `0x07` SubscribeEventgroupAck |
| 1 | 1 | Index 1st Options | index into options array |
| 2 | 1 | Index 2nd Options | unused (0) |
| 3 | 1 | # of Options | high nibble = run 1 count (`0x10` = one option), low nibble = run 2 |
| 4 | 2 | Service ID | |
| 6 | 2 | Instance ID | `0xFFFF` = any (in FindService) |
| 8 | 1 | Major Version | 1 |
| 9 | 3 | TTL | seconds; offer TTL is 10, refreshed every 2 s |
| 12 | 4 | Minor Version / Eventgroup | minor version for offer/find; eventgroup ID for subscribe/ack |

IPv4 Endpoint option (the only option type used):

| Field | Size | Value |
| --- | --- | --- |
| Length | 2 | 9 (bytes after this field and type) |
| Type | 1 | `0x04` |
| Reserved | 1 | 0 |
| IPv4 address | 4 | advertised host, default `172.28.0.10` |
| Reserved | 1 | 0 |
| Protocol | 1 | `0x11` (UDP) |
| Port | 2 | service port, 30501 |

Exchanges: FindService → unicast OfferService (unknown service →
silence); SubscribeEventgroup → SubscribeEventgroupAck, then event
notifications arrive from the SOME/IP port to the subscriber's
address. Multicast `224.0.0.1:30490` offers are attempted but
unicast is the supported path. See
[flow-diagrams.md](flow-diagrams.md#2-service-discovery-findservice--offerservice).

## DoIP (ISO 13400-2:2019) and UDS diagnostics

The Diagnostic Manager is a DoIP entity on port **13400, UDP + TCP**,
protocol version `0x03` (ISO 13400-2:2019; `0x01` = 2010 edition,
`0x02` = 2012, `0x03` = 2019), inverse byte `0xFC`. Vehicle
identification requests may also use version `0xFF` / inverse `0x00`;
answers always use `0x03`. Logical addresses: **ECU `0x0001`**,
default tester `0x0E80` (config `diagnostics.logical_address` /
`default_tester_logical_address`, env `ECU_LOGICAL_ADDRESS`).
EID/GID default `02:00:00:00:00:01` (config `diagnostics.eid`/`gid`,
env `ECU_EID`/`ECU_GID`). This is plain DoIP only: TLS (including
TLS DoIP on port `3496`) is intentionally out of scope for this ECU
by design — not a missing feature or roadmap item — so there is no
TLS listener, certificate, or encrypted diagnostic channel.

DoIP header (8 bytes):

| Offset | Size | Field | Value |
| --- | --- | --- | --- |
| 0 | 1 | Protocol Version | `0x03` (ISO 13400-2:2019) |
| 1 | 1 | Inverse Version | `0xFC` |
| 2 | 2 | Payload Type | see table below |
| 4 | 4 | Payload Length | payload bytes following (max 8192) |

Payload types:

| Type | Message | Transport | Payload |
| --- | --- | --- | --- |
| `0x0000` | Generic DoIP header NACK | UDP+TCP | NACK code (1) |
| `0x0001` | Vehicle identification request | UDP | empty |
| `0x0002` | Vehicle identification request with EID | UDP | EID (6) |
| `0x0003` | Vehicle identification request with VIN | UDP | VIN (17 ASCII) |
| `0x0004` | Vehicle announcement / identification response | UDP | VIN (17) + logical address (2) + EID (6) + GID (6) + further-action (1, `0x00`) + VIN/GID sync status (1, `0x00`) = 33 bytes |
| `0x0005` | Routing activation request | TCP | tester address (2) + activation type (1) + reserved (4) [+ OEM-specific (4)] |
| `0x0006` | Routing activation response | TCP | tester address (2) + ECU address (2) + response code (1) + reserved (4) |
| `0x0007` | Alive check request | TCP | empty |
| `0x0008` | Alive check response | TCP | tester logical address (2); `0x0000` before routing activation |
| `0x4001` | DoIP entity status request | UDP+TCP | empty |
| `0x4002` | DoIP entity status response | UDP+TCP | node type (1, `0x01` = node) + max open sockets (1, 8) + currently open (1) + max data size (4, 8192) |
| `0x4003` | Diagnostic power mode request | UDP+TCP | empty |
| `0x4004` | Diagnostic power mode response | UDP+TCP | power mode (1, `0x01` = ready) |
| `0x8001` | Diagnostic message | TCP | source address (2) + target address (2) + UDS |
| `0x8002` | Diagnostic message positive ACK | TCP | ECU address (2) + tester address (2) + ACK code (1, `0x00`) |
| `0x8003` | Diagnostic message negative ACK | TCP | ECU address (2) + tester address (2) + NACK code (1) |

Behaviour:

- **Discovery:** identification requests are answered with `0x0004`;
  the EID/VIN variants only when they match this ECU (otherwise
  silence, per standard). On startup the ECU also sends three
  unsolicited announcements (500 ms apart) to
  `diagnostics.announcement_target` (default broadcast
  `255.255.255.255:13400`, env `ECU_DOIP_ANNOUNCEMENT_TARGET` /
  `ECU_DOIP_ANNOUNCEMENT_ENABLED`), best effort — broadcast/multicast
  may be unavailable in Docker/CI, unicast identification is the
  reliable path.
- **Routing activation** is required per TCP connection before
  diagnostic messages. Activation types `0x00` (default) and `0x01`
  (WWH-OBD) are supported → response code `0x10` (success).
  Unsupported type → `0x06`; invalid tester address (`0x0000`,
  `0xFFFF`, or the ECU's own) → `0x00`; re-activation with a
  different tester address on the same connection → `0x03`.
- **Diagnostic messages** must come from the activated tester
  address and target the ECU address. Before activation or from a
  wrong source → NACK `0x8003` code `0x02` (invalid source
  address); wrong target → code `0x03` (unknown target address);
  oversized → code `0x04`. Accepted messages get a positive ACK
  `0x8002` **before** the UDS response, which travels in `0x8001`
  with addresses swapped.
- **Alive check** `0x0007` is answered with the activated tester
  address, or `0x0000` before routing activation.
- **Generic header NACK** `0x0000`: unknown payload type → code
  `0x01`, message too large → `0x02`, invalid payload length →
  `0x04`, incorrect pattern format (UDP) → `0x00`. On TCP a wrong
  version/inverse closes the connection without a diagnostic answer.

UDS positive response SID = request SID + `0x40`. Negative response:
`7F <request SID> <NRC>`.

### Services

| SID | Service | Request | Positive response | Notes |
| --- | --- | --- | --- | --- |
| `0x10` | DiagnosticSessionControl | `10 <sub>` sub: `01` default, `02` programming, `03` extended; `0x80` bit suppresses response | `50 <sub> <P2=0x0032> <P2*=0x01F4>` (50 ms / 500×10 ms) | Entering default locks security |
| `0x11` | ECUReset | `11 01` hard reset | `51 01` | Positive response first, then the ECU really restarts: functional apps cycle, session/security reset, boot count (DID `0xF100`) increments |
| `0x19` | ReadDTCInformation | `19 01 <mask>` count, `19 02 <mask>` by status mask, `19 06 <DTC:3> FF` extended data, `19 0A` supported DTCs | `59 <sub> <availabilityMask=0xFF> …` (DTC 3 bytes + status byte each) | Fault memory (DEM); status bits ISO 14229, reported = `0x2F` |
| `0x14` | ClearDiagnosticInformation | `14 FFFFFF` all / `14 <DTC:3>` one | `54` | Extended session required (`0x22` otherwise); unknown group → `0x31` |
| `0x22` | ReadDataByIdentifier | `22 <DID hi> <DID lo>` (one DID) | `62 <DID> <data>` | See DID table |
| `0x27` | SecurityAccess | `27 01` seed / `27 02 <key:4>` | `67 01 <seed:4>` / `67 02` | Seed 0 means already unlocked |
| `0x31` | RoutineControl | `31 01 FF01 <app name UTF-8>` | `71 01 FF01 <app-info JSON>` | Extended session + unlock required |
| `0x31` | RoutineControl (native apps) | `31 <sub> FF10 <JSON options>` sub: `01` start, `02` stop, `03` results; options e.g. `{"app":"cpu_burnout","duration_sec":2,"threads":1,"intensity_percent":50}` | `71 <sub> FF10 <app-info JSON>` | Start/stop: extended session + unlock. Caps enforced server-side (duration 1–60, threads 1–64, intensity 1–100). Unknown app/params → NRC `0x31`; incompatible target / already running / not running → `0x22`; malformed JSON → `0x13` |
| `0x3E` | TesterPresent | `3E 00` (`3E 80` suppresses response) | `7E 00` | |

SecurityAccess algorithm (documented, deliberately simple):
`key = rotate_left_32(seed XOR 0xDEADBEEF, 3)`. Seed is random per
request; a wrong key consumes the seed.

### Data Identifiers (DIDs)

| DID | Content | Encoding |
| --- | --- | --- |
| `0xF190` | VIN | ASCII, 17 chars |
| `0xF189` | Software version | ASCII (e.g. `1.4.0`) |
| `0xF191` | Hardware version | ASCII (e.g. `HW-A2`) |
| `0xF18C` | Serial number | ASCII |
| `0xF100` | ECU state + history | JSON `{"state": "Running", "history": [...], "boot_count": 1, "uptime_s": …}` |
| `0xF101` | Application list | JSON `{"applications": [{name, state, dependencies, restart_policy, restart_count, uptime_s, last_error}, …]}` in start order |
| `0xF102` | Recent DLT logs | JSON `{"logs": [{timestamp_s, context, level, message}, …]}`, latest 50 |
| `0xF104` | Native test apps | JSON `{"platform": {os, arch}, "apps_dir": …, "apps": [{name, version, built_target, compatible, state, parameters, result, exit_code, run_count, last_error}, …]}` |
| `0xF105` | Network management | JSON `{"nm_state": "Awake", "debounce_s": 2.0, "bus_sleep_timeout_s": 5.0, "valid_payloads": ["4E4D3301"], …}` |
| `0xF106` | Fault memory | JSON `{stored_dtcs, dtcs: [{code, name, status, occurrences, detail}], catalog}` |
| `0xF103` | Health status | JSON `{"health": {"someip_application": {healthy, age_s, deadline_s}}}` |

### Negative Response Codes

| NRC | Name | Sent when |
| --- | --- | --- |
| `0x11` | serviceNotSupported | unknown SID |
| `0x13` | incorrectMessageLengthOrInvalidFormat | malformed native-app routine JSON options |
| `0x12` | subFunctionNotSupported | bad session subfunction; reset type ≠ `0x01`; security subfunction ∉ {01,02}; routine subfunction ≠ `0x01`; missing subfunction byte |
| `0x22` | conditionsNotCorrect | RoutineControl outside extended session; native app incompatible target / already running / not running |
| `0x24` | requestSequenceError | send-key without a pending seed |
| `0x31` | requestOutOfRange | unknown DID; short DID request; unknown routine; unknown/`never`-policy app restart; empty app name |
| `0x33` | securityAccessDenied | RoutineControl while security locked |
| `0x35` | invalidKey | wrong/short security key |

Session/security state machine:
[state-diagrams.md](state-diagrams.md#2-diagnostic-session-and-security-state).

## DLT log retrieval

There is no DLT wire protocol. Logs are retrieved over diagnostics:
read DID `0xF102` to get the latest 50 records as JSON (fields in
the DID table above), or read the container console
(`docker compose -f image/docker-compose.yml logs ecu`), where every
record is echoed as `[   12.345] CONTEXT LEVEL   message`.
Contexts: `BOOT`, `EMGR`, `STAT`, `SOME`, `SD`, `DIAG`, `HLTH`, `NAPP`,
`PERS`, `DLT`. Levels: FATAL, ERROR, WARN, INFO, DEBUG, VERBOSE.

## NM3 network management (UDP 30502)

AUTOSAR NM3-style: the framework must keep sending a defined
valid payload to keep the ECU awake. Developers add/change valid
payloads in the `VALID_PAYLOADS` list in
`ecu/network_manager/network_manager.py` (mirror:
`NM_VALID_PAYLOADS` in `system_tests/framework/config.py`);
runtime `add_valid_payload`/`remove_valid_payload`/
`set_valid_payloads` also exist, and a deployment may override via
`network_management.valid_payloads` in `ecu_config.json`.

| Payload | Meaning |
| --- | --- |
| `4E 4D 33 01` | Valid keep-alive / wake payload |
| `4E 4D 33 02` | Status request (answered in any state, does not wake) |
| `4E 4D 33 82 <code>` | Status response: `01` Awake, `02` ReadySleep, `03` Sleep |
| anything else | Invalid payload (ignored, counts toward sleep) |

If valid payloads stop or are replaced by invalid ones, after the
**debounce time (2 s)** without a valid payload the Network Manager
adaptive application requests shutdown from the State Manager:
functional apps stop and the ECU enters **Sleep** (bus asleep
within the **bus-sleep timeout, 5 s** from the last valid payload).
In Sleep, diagnostics/SOME/IP/SD are down; only NM (plus
DLT/state/persistency) listens. A valid payload wakes the ECU
(Sleep -> Startup -> Running). Config: `network_management` in
`ecu_config.json` (`ECU_NM_*` env overrides); tester API:
`framework.nm_manager.NmManager`.

## SSH debugging access (TCP 22)

Key-only root SSH: password authentication is disabled
(`AuthenticationMethods publickey`), the only accepted key is the
repository debug key (`system_tests/keys/ecu_debug_ed25519`,
public half in `image/ssh/`). Tester API:
`framework.ssh_manager.SshManager` (Paramiko). This is a virtual
ECU debug key for trusted networks only — build production images
with `INCLUDE_SSH_DEBUG=0` so no SSH server or key ships.


## DTC catalog (fault memory)

Developer-editable in `ecu/fault_memory/fault_memory.py`
(`DTC_CATALOG`, mirrored tester-side as `DTC_CODES`):
`0xE10001` application_crash, `0xE10002` health_check_failed,
`0xE20001` nm_invalid_payload, `0xE20002` nm_keepalive_lost,
`0xE30001` native_app_failed, `0xE40001` security_access_failed.
Confirmed DTCs persist via Persistency and survive restarts.

## DLT live streaming (capture)

TCP `3490`: client sends one JSON filter line
(`{"contexts": ["DEM"], "max_level": "WARN", "contains": "DTC",
"regex": "…", "backlog": false}`), then matching DLT records
stream live as JSON lines (`seq, timestamp_s, context, level,
message`). Framework: `self.dlt_stream.start(...)`,
`wait_for(...)`, `query(...)`, `export_jsonl/text(...)`.
