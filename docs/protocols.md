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

## UDS diagnostics

Transport: TCP 13400. Each frame is a DoIP header + UDS payload,
protocol version `0x03` per **ISO 13400-2:2019** (version `0x01` =
2010 edition, `0x02` = 2012, `0x03` = 2019). This is DoIP *framing*
only — no vehicle announcement,
routing activation, or alive-check payload types.

DoIP header (8 bytes):

| Offset | Size | Field | Value |
| --- | --- | --- | --- |
| 0 | 1 | Protocol Version | `0x03` (ISO 13400-2:2019) |
| 1 | 1 | Inverse Version | `0xFC` |
| 2 | 2 | Payload Type | `0x8001` diagnostic message |
| 4 | 4 | Payload Length | UDS payload bytes following |

Frames with a wrong version/inverse/type close the connection.
Positive response SID = request SID + `0x40`. Negative response:
`7F <request SID> <NRC>`.

### Services

| SID | Service | Request | Positive response | Notes |
| --- | --- | --- | --- | --- |
| `0x10` | DiagnosticSessionControl | `10 <sub>` sub: `01` default, `02` programming, `03` extended; `0x80` bit suppresses response | `50 <sub> <P2=0x0032> <P2*=0x01F4>` (50 ms / 500×10 ms) | Entering default locks security |
| `0x11` | ECUReset | `11 01` hard reset | `51 01` | Resets session + security only; ECU keeps running |
| `0x22` | ReadDataByIdentifier | `22 <DID hi> <DID lo>` (one DID) | `62 <DID> <data>` | See DID table |
| `0x27` | SecurityAccess | `27 01` seed / `27 02 <key:4>` | `67 01 <seed:4>` / `67 02` | Seed 0 means already unlocked |
| `0x31` | RoutineControl | `31 01 FF01 <app name UTF-8>` | `71 01 FF01 <app-info JSON>` | Extended session + unlock required |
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
| `0xF100` | ECU state + history | JSON `{"state": "Running", "history": ["Off","Startup","Running"]}` |
| `0xF101` | Application list | JSON `{"applications": [{name, state, dependencies, restart_policy, restart_count, uptime_s, last_error}, …]}` in start order |
| `0xF102` | Recent DLT logs | JSON `{"logs": [{timestamp_s, context, level, message}, …]}`, latest 50 |
| `0xF103` | Health status | JSON `{"health": {"someip_application": {healthy, age_s, deadline_s}}}` |

### Negative Response Codes

| NRC | Name | Sent when |
| --- | --- | --- |
| `0x11` | serviceNotSupported | unknown SID |
| `0x12` | subFunctionNotSupported | bad session subfunction; reset type ≠ `0x01`; security subfunction ∉ {01,02}; routine subfunction ≠ `0x01`; missing subfunction byte |
| `0x22` | conditionsNotCorrect | RoutineControl outside extended session |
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
Contexts: `BOOT`, `EMGR`, `STAT`, `SOME`, `SD`, `DIAG`, `HLTH`,
`PERS`, `DLT`. Levels: FATAL, ERROR, WARN, INFO, DEBUG, VERBOSE.
