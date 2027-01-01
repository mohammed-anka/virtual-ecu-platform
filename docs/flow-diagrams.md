# Flow Diagrams

Sequence and flow diagrams for the main interactions. Participants:
**Tester** = pytest clients or any external tool; **ECU** components
are named as in [components.md](components.md). Byte-level formats are
in [protocols.md](protocols.md); state machines in
[state-diagrams.md](state-diagrams.md).

## 1. ECU boot flow

```mermaid
sequenceDiagram
    participant OS as Linux image / shell
    participant Main as ecu/main.py
    participant EM as Execution Manager
    participant SM as State Manager
    participant SD as SOME/IP-SD
    participant App as VehicleService
    OS->>Main: python3 -m ecu.main
    Main->>Main: load_config() (JSON + env overrides)
    Main->>EM: register 7 apps with dependencies
    Main->>EM: start_all()
    EM->>EM: topological sort of app graph
    EM->>SM: start() — Off to Startup
    EM->>App: start() — bind UDP 30501, restore persistency, heartbeat
    EM->>EM: start remaining apps in order
    Main->>SD: offer_service(0x1234, instance 1, TTL 10s)
    Main->>SM: transition(Running)
    Note over Main: DLT BOOT "ECU running, ready for testers"
    Main->>Main: wait for SIGTERM/SIGINT
```

Shutdown is the mirror image: signal → state Running → Shutdown →
`stop_all()` in reverse order (sockets close, odometer persisted) →
state Shutdown → Off → process exits.

## 2. Service discovery (FindService → OfferService)

```mermaid
sequenceDiagram
    participant T as Tester (SD client)
    participant SD as SOME/IP-SD 172.28.0.10:30490
    participant Reg as ServiceRegistry
    Note over SD,Reg: at boot VehicleService offered, TTL 10s, re-offered every 2s
    T->>SD: SOME/IP-SD FindService(0x1234, instance 0xFFFF)
    SD->>Reg: find(0x1234) — expired offers pruned
    Reg-->>SD: OfferService entry + IPv4 endpoint option
    SD-->>T: OfferService(0x1234, inst 0x0001, TTL, endpoint 172.28.0.10:30501)
    Note over T: tester now knows where to send method calls
```

FindService for an unknown service is answered with silence.
Multicast offers to `224.0.0.1:30490` are attempted in the
background; the unicast exchange above is the supported path.

## 3. SOME/IP method call round-trip

Example: `SetCruiseTarget(60.0)` then `GetSpeed`.

```mermaid
sequenceDiagram
    participant T as Tester (SOME/IP client)
    participant App as VehicleService UDP 30501
    participant Sim as Vehicle simulation
    participant PE as Persistency
    T->>App: REQUEST 0x1234/0x0002 payload float32 60.0
    App->>App: validate version, service, method, range 0..250
    App->>PE: set cruise_target_kmh = 60.0
    App-->>T: RESPONSE 0x80, E_OK, float32 60.0
    loop every 200 ms
        Sim->>Sim: speed moves toward target (max 2 km/h per tick)
        Sim->>Sim: odometer += speed * dt
    end
    T->>App: REQUEST 0x1234/0x0001 GetSpeed
    App-->>T: RESPONSE float32 current speed
```

Errors are SOME/IP ERROR messages (`0x81`) with a return code:
unknown service `0x02`, unknown method `0x03`, wrong protocol
version `0x06`, malformed payload `0x09`, out-of-range target
`0x01`. Client/session IDs from the request are echoed.

## 4. Event subscription and notification

```mermaid
sequenceDiagram
    participant T as Tester (SD client socket)
    participant SD as SOME/IP-SD 30490
    participant Main as VirtualEcu._on_subscribe
    participant App as VehicleService
    T->>SD: SubscribeEventgroup(0x1234, inst 1, eventgroup 1)
    SD-->>T: SubscribeEventgroupAck
    SD->>Main: on_subscribe(entry, tester address)
    Main->>App: add_subscriber(tester address)
    App-->>T: NOTIFICATION 0x8001 SpeedChanged (initial value)
    Note over App: speed changes by 0.5 km/h or more
    App-->>T: NOTIFICATION 0x8001 SpeedChanged float32
```

Notifications go to the IP:port the SubscribeEventgroup came from —
the same socket a real consumer would listen on. Subscriptions do
not expire in this implementation.

## 5. Diagnostics: DoIP discovery, routing activation, UDS

```mermaid
sequenceDiagram
    participant T as Tester (diagnostic client)
    participant DM as Diagnostic Manager UDP+TCP 13400
    T->>DM: UDP 0x0001 vehicle identification request
    DM-->>T: UDP 0x0004 announcement (VIN, addr 0x0001, EID/GID)
    T->>DM: TCP connect
    T->>DM: 0x0005 routing activation (tester 0x0E80, type 0x00)
    DM-->>T: 0x0006 routing activation response (code 0x10)
    T->>DM: 0x8001 diagnostic message 0E80->0001: 3E 00 TesterPresent
    DM-->>T: 0x8002 positive ACK (code 0x00)
    DM-->>T: 0x8001 diagnostic message 0001->0E80: 7E 00
    T->>DM: 0x8001: 10 03 DiagnosticSessionControl extended
    DM-->>T: 0x8002 ACK, then 0x8001: 50 03 P2 P2*
    T->>DM: 0x8001: 27 01 SecurityAccess request seed
    DM-->>T: 0x8002 ACK, then 0x8001: 67 01 seed (random 32-bit)
    T->>T: key = rotl32(seed XOR 0xDEADBEEF, 3)
    T->>DM: 0x8001: 27 02 key
    DM-->>T: 0x8002 ACK, then 0x8001: 67 02 (unlocked)
    T->>DM: 0x8001: 22 F190 ReadDataByIdentifier VIN
    DM-->>T: 0x8002 ACK, then 0x8001: 62 F190 "WVWZZZ1JZ3W386752"
    T->>DM: 0x0007 alive check request
    DM-->>T: 0x0008 alive check response (0x0E80)
```

All payloads travel inside DoIP frames per ISO 13400-2:2019
(version `0x03`, inverse `0xFC`, payload type, length). Diagnostic
messages before routing activation, from a wrong source, or to a
wrong target get a negative ACK `0x8003` instead of the positive
ACK; UDS negative responses are `7F <SID> <NRC>` — see
[protocols.md](protocols.md).

## 6. Application restart via RoutineControl

```mermaid
sequenceDiagram
    participant T as Tester
    participant DM as Diagnostic Manager
    participant EM as Execution Manager
    participant App as someip_application
    T->>DM: 10 03 extended session
    T->>DM: 27 01 / 27 02 security unlock
    T->>DM: 31 01 FF01 "someip_application"
    DM->>DM: check extended session (else NRC 0x22)
    DM->>DM: check unlocked (else NRC 0x33)
    DM->>EM: restart_app("someip_application")
    EM->>App: stop() — socket closed, odometer persisted
    EM->>App: start() — socket rebound, state restored
    EM-->>DM: app info (state Running, restart_count + 1)
    DM-->>T: 71 01 FF01 + app-info JSON
    T->>App: GetSpeed — answers again
```

Restarting `state_manager` is refused (policy `never`) and surfaces
as NRC `0x31`; unknown app names also yield NRC `0x31`.

## 7. GitHub Actions CI flow

Workflow: `.github/workflows/system-tests.yml`, triggered on push to
`main`, pull requests, and manual dispatch.

```mermaid
flowchart TD
    A["push / PR / manual run"] --> B["Job: Lint & compile check<br/>compileall ecu + system_tests, validate config JSON"]
    A --> N["Job: Native apps build (matrix)<br/>linux-x86_64 compile + smoke, linux-arm64 cross + ELF check"]
    B --> C["Job: System tests against virtual ECU"]
    N --> C
    C --> D["docker build -f image/Dockerfile<br/>INCLUDE_NATIVE_TEST_APPS=1"]
    D --> E["docker compose up -d<br/>ECU at 172.28.0.10"]
    E --> F{"TCP 13400 reachable?<br/>poll up to 60 s"}
    F -- no --> G["dump ECU logs, fail job"]
    F -- yes --> H["pip install pytest"]
    H --> I["pytest -v in system_tests/<br/>ECU_HOST=172.28.0.10, ECU_REQUIRE_NATIVE_APPS=1"]
    I --> J["collect ECU logs"]
    J --> K["upload artifacts:<br/>test-report.xml, pytest-output.txt, ecu-logs.txt"]
    K --> L["docker compose down -v (always)"]
```

The runner reaches the container IP directly on the bridge network,
so CI exercises the same network path as a bench setup. Details in
[testing.md](testing.md#ci-behaviour).

## 8. Local test flow

```mermaid
flowchart TD
    A["./image/run_ecu.sh<br/>(Docker, 172.28.0.10)"] --> C["cd system_tests && pytest -v"]
    B["./image/run_ecu.sh --local<br/>(process, 127.0.0.1)"] --> D["ECU_HOST=127.0.0.1 pytest -v"]
    C --> E["ecu_ready fixture: TesterPresent +<br/>DID F100 == Running (60 s timeout)"]
    D --> E
    E --> F["95 tests: platform / diagnostics / SOME/IP+SD / native / framework"]
    F --> G["./image/run_ecu.sh --down<br/>or Ctrl-C"]
```

See [getting-started.md](getting-started.md) for the commands and
[testing.md](testing.md) for what each test verifies.
