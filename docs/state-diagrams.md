# State Diagrams

Every state machine in the product, with its transitions, triggers,
and how a tester observes them from outside the ECU. All diagrams are
verified against the code cited in each section. See
[flow-diagrams.md](flow-diagrams.md) for the sequences that drive
these transitions and [protocols.md](protocols.md) for byte layouts.

## 1. ECU state machine

Source: `ecu/state_manager/state_manager.py`
(`EcuState`, `ALLOWED_TRANSITIONS`). Transitions are guarded:
requesting a transition that is not in the table raises
`StateTransitionError`; requesting the current state is a no-op.
Listeners are notified after each successful transition, every
transition is logged to DLT context `STAT`, and the full history is
kept in memory.

```mermaid
stateDiagram-v2
    [*] --> Off
    Off --> Startup: state_manager app starts (boot)
    Startup --> Running: services offered (boot complete)
    Startup --> Shutdown: shutdown during startup
    Running --> Update: legal, no trigger implemented
    Update --> Running: legal, no trigger implemented
    Running --> Shutdown: SIGTERM / SIGINT
    Update --> Shutdown: SIGTERM / SIGINT
    Shutdown --> Off: state_manager app stops
    Off --> [*]
```

| From | To | Trigger | Notes |
| --- | --- | --- | --- |
| Off | Startup | Execution Manager starts `state_manager` during `boot()` | Only legal exit from Off |
| Startup | Running | `VirtualEcu.boot()` after offering services via SD | ECU ready for testers |
| Startup | Shutdown | `shutdown()` / `StateManager.stop()` before Running | Defensive path |
| Running | Update | — | **No external trigger exists today** (future OTA); legal in the table only |
| Update | Running | — | Same as above |
| Running | Shutdown | SIGTERM/SIGINT handler → `VirtualEcu.shutdown()` | Graceful stop begins |
| Update | Shutdown | Same signal path (via `stop()`) | |
| Shutdown | Off | Execution Manager stops `state_manager` (reverse order) | `stop()` performs Shutdown → Off |

**How a tester observes it:** read DID `0xF100` →
`{"state": "Running", "history": ["Off", "Startup", "Running"]}`.
The pytest `ecu_ready` fixture polls this until `Running`.
Note ECUReset (`0x11`) does **not** change ECU state.

## 2. Diagnostic session and security state

Source: `ecu/diagnostic_manager/diagnostic_manager.py`
(`_TesterSession`). State is **per TCP connection**: every new tester
connection starts in the default session, security locked, no pending
seed. Disconnecting discards the state.

```mermaid
stateDiagram-v2
    state "Session" as Session {
        [*] --> Default
        Default --> Extended: 0x10 03
        Default --> Programming: 0x10 02
        Extended --> Default: 0x10 01 (also locks security)
        Programming --> Default: 0x10 01 (also locks security)
        Extended --> Programming: 0x10 02
        Programming --> Extended: 0x10 03
    }
    state "Security" as Security {
        [*] --> Locked
        Locked --> SeedPending: 0x27 01 request seed
        SeedPending --> Unlocked: 0x27 02 correct key
        SeedPending --> Locked: 0x27 02 wrong key (NRC 0x35)
        Unlocked --> Locked: 0x10 01, 0x11 reset, or disconnect
    }
```

Session and security are orthogonal, with these couplings in code:

| Event | Effect |
| --- | --- |
| `0x10 01` (default session) | Session = default, security locked, pending seed cleared |
| `0x10 02` / `0x10 03` | Session changes; security state unchanged |
| `0x11 01` (ECUReset) | Session = default, security locked, pending seed cleared; ECU keeps running |
| `0x27 01` while unlocked | Returns seed `0x00000000` (already unlocked), state unchanged |
| `0x27 02` without a pending seed | NRC `0x24` requestSequenceError |
| `0x27 02` wrong key | NRC `0x35` invalidKey, pending seed consumed, stays locked |
| TCP disconnect | Whole `_TesterSession` discarded |

There is **no session timeout** (no S3 timer) and SecurityAccess is
accepted in any session — both simplifications versus real UDS.

**How a tester observes it:** indirectly, through behaviour —
RoutineControl `0xFF01` answers NRC `0x22` outside the extended
session and NRC `0x33` while locked, and succeeds only in
extended + unlocked. Session-control positive responses are
`50 <subfunction> <P2=50ms> <P2*=500×10ms>`.

## 2b. DoIP connection (routing activation) state

Per TCP connection, orthogonal to the UDS session/security state
above. Source: `_TesterSession.routing_activated` in
`ecu/diagnostic_manager/diagnostic_manager.py`.

```mermaid
stateDiagram-v2
    [*] --> Connected: TCP connect
    Connected --> RoutingActive: 0x0005 supported type, valid tester addr (code 0x10)
    Connected --> Connected: 0x0005 unsupported type (code 0x06) / invalid addr (0x00)
    Connected --> Connected: 0x8001 diagnostic message -> NACK 0x8003/0x02
    RoutingActive --> RoutingActive: 0x8001 from activated addr to 0x0001 -> ACK 0x8002 + UDS response
    RoutingActive --> RoutingActive: 0x0005 same tester addr (code 0x10)
    RoutingActive --> RoutingActive: 0x0005 different tester addr (code 0x03)
    Connected --> [*]: disconnect
    RoutingActive --> [*]: disconnect
```

Alive check `0x0007` is answered in both states: with the tester
address when routing is active, `0x0000` before activation.

## 3. Application lifecycle (Execution Manager)

Source: `ecu/execution_manager/execution_manager.py` (`AppState`).
Each registered application has one record with state, restart count,
start timestamp and last error.

```mermaid
stateDiagram-v2
    [*] --> Stopped: register()
    Stopped --> Starting: start_app / start_all
    Failed --> Starting: start_app retry
    Starting --> Running: app.start() returns
    Starting --> Failed: app.start() raises
    Running --> Stopping: stop_app / stop_all / restart
    Stopping --> Stopped: app.stop() returns or raises (error recorded)
    Running --> Running: start_app is a no-op
    Stopped --> Stopped: stop_app is a no-op
```

| From | To | Trigger | Notes |
| --- | --- | --- | --- |
| — | Stopped | `register(AppSpec)` | Duplicate names raise `ValueError` |
| Stopped/Failed | Starting → Running | `start_app(name)` / `start_all()` in dependency order | `started_at` set; uptime counts from here |
| Starting | Failed | `app.start()` raises | Error stored in `last_error`, re-raised to caller (boot fails loudly) |
| Running | Stopping → Stopped | `stop_app(name)` / `stop_all()` in reverse order | A raising `stop()` is recorded but state still becomes Stopped |
| Running | Stopped → Starting → Running | `restart_app(name)` | Refused with `RuntimeError` if restart policy is `never`; increments `restart_count` |

**How a tester observes it:** DID `0xF101` returns every app with
`name`, `state`, `dependencies`, `restart_policy`, `restart_count`,
`uptime_s`, `last_error`, in start order. Restart is triggered over
diagnostics with RoutineControl `0x31 01 FF01 <app-name>`
(extended session + security unlock required); the positive response
carries the app-info JSON. `state_manager` has policy `never`, so
restarting it yields NRC `0x31`.

## 4. SOME/IP-SD offer and subscription lifecycle

Source: `ecu/someip_sd/someip_sd.py` (`ServiceRegistry`,
`SomeIpSdServer`). Two related lifecycles: the **offer** (server-side
registry entry with TTL) and the **subscription** (eventgroup
consumer registered for notifications).

```mermaid
stateDiagram-v2
    state "Service offer" as Offer {
        [*] --> Offered: offer_service() at boot
        Offered --> Offered: re-offer every 2 s (TTL refreshed)
        Offered --> Expired: TTL lapses without refresh
        Expired --> Offered: offer_service() again
    }
    state "Eventgroup subscription" as Sub {
        [*] --> Unsubscribed
        Unsubscribed --> Subscribed: SubscribeEventgroup -> Ack
        Subscribed --> Subscribed: SpeedChanged notifications
    }
```

| Transition | Trigger | Notes |
| --- | --- | --- |
| → Offered | `offer_service()` during boot (VehicleService, TTL 10 s) | Endpoint option carries `advertised_host:30501` |
| Offered → Offered | Offer-refresh loop every 2 s | Registry TTL reset; multicast offer attempted to `224.0.0.1:30490` |
| Offered → Expired | TTL passes with no refresh | Only possible if the refresh loop stops; expiry is evaluated lazily inside `find()` |
| FindService (no state change) | Tester sends FindService to `172.28.0.10:30490` | Answered unicast with current OfferService entries; unknown service → silence |
| Unsubscribed → Subscribed | SubscribeEventgroup (eventgroup 1) | Server replies SubscribeEventgroupAck, then `on_subscribe` registers the sender address with VehicleService, which immediately sends one SpeedChanged notification |
| Subscribed → Subscribed | Speed changes ≥ 0.5 km/h (200 ms sim tick) | Notification to the subscriber's IP:port |

Simplifications: subscriptions never expire and there is no
unsubscribe/StopOffer handling; the Ack is sent even for unknown
services, but only VehicleService subscriptions receive events.

**How a tester observes it:** `sd.find_service(0x1234)` returns the
OfferService entry (instance `0x0001`, TTL > 0, endpoint option);
`sd.subscribe_eventgroup(...)` returns the Ack entry (`0x07`) and
event notifications then arrive on the same socket. See
[testing.md](testing.md).

## 5. Health supervision state (per supervised app)

Source: `ecu/health_manager/health_manager.py`. Currently only
`someip_application` is supervised (5 s deadline, heartbeat every
200 ms from its simulation loop).

```mermaid
stateDiagram-v2
    [*] --> Healthy: supervise(name, deadline)
    Healthy --> Healthy: heartbeat()
    Healthy --> Unhealthy: watchdog sees age > deadline (DLT error)
    Unhealthy --> Healthy: next heartbeat()
```

**How a tester observes it:** DID `0xF103` →
`{"health": {"someip_application": {"healthy": true, "age_s": …,
"deadline_s": 5.0}}}`.
