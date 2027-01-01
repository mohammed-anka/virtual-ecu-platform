# Extending the Platform

How to grow the ECU: new applications, SOME/IP services/methods,
diagnostic DIDs/services, and configuration — plus the conventions
that keep the codebase coherent. Read
[architecture.md](architecture.md) and [components.md](components.md)
first; keep [protocols.md](protocols.md) and the test inventory in
[testing.md](testing.md) in sync with any behaviour change.

## Add a new application

An "application" is any object with `start()`/`stop()`, supervised by
the Execution Manager.

1. Create `ecu/<my_app>/__init__.py` exporting your class and
   `ecu/<my_app>/<my_app>.py` implementing it. Accept `dlt=None` and
   log under a short context ID (≤ 6 chars, e.g. `MYAP`).
2. Make `start()` idempotent-safe and `stop()` tolerant of being
   called when partially started; join your threads with timeouts.
   If `start()` raises, the app is marked `Failed` and boot aborts —
   fail loudly, don't swallow.
3. Instantiate it in `VirtualEcu.__init__` (`ecu/main.py`) and add it
   to the `components` dict in `_register_applications`.
4. Add it to `applications` in `ecu/config/ecu_config.json` with its
   dependencies and restart policy (`always` / `on_failure` /
   `never`). Dependencies must already exist; cycles abort boot.
5. Add a system test (see [testing.md](testing.md#adding-a-test)) —
   at minimum assert the app appears `Running` in DID `0xF101`
   (extend `EXPECTED_APPS` in `tests/test_platform.py`).

## Add a SOME/IP method or event to VehicleService

1. Define the ID constant in `ecu/someip/someip.py` (methods
   `< 0x8000`, events `≥ 0x8000`).
2. Handle it in `SomeIpApplication._handle`: validate payload length
   (`E_MALFORMED_MESSAGE` 0x09) and value ranges (`E_NOT_OK` 0x01);
   return the `reply(...)` helper so client/session IDs echo.
3. For an event, send `NOTIFICATION` messages to
   `self._subscribers` (see `_notify_speed`); decide the trigger
   (change threshold, period) and document it.
4. Mirror the ID in `system_tests/clients/someip_client.py` **by
   hand** (clients must not import ECU code) and add tests.
5. Document the method/event in
   [protocols.md](protocols.md#vehicleservice-0x1234-instance-0x0001).

## Add a new SOME/IP service

1. Implement the service application (new package or extend
   `ecu/someip/`), binding its own UDP port — pick one outside
   13400/30490/30501 and add it to config `network` + env override
   handling in `ecu/config.py` if it should be movable.
2. Register it as an application (above), depending on `someip_sd`.
3. Add it to config `services` so `ecu/main.py` offers it via SD at
   boot. Note: the current boot code offers every config service on
   `network.someip_port`; a service on a different port needs that
   loop extended to use a per-service port.
4. Wire subscriptions: `VirtualEcu._on_subscribe` currently forwards
   only VehicleService; extend it to route by service ID.
5. Expose the port in `image/Dockerfile` (`EXPOSE`) and
   `image/docker-compose.yml` (`ports:`), and document addressing in
   [architecture.md](architecture.md#network-and-addressing).

## Add a diagnostic DID

1. Add a `DID_...` constant in
   `ecu/diagnostic_manager/diagnostic_manager.py`.
2. Return its bytes from `_did_value` (ASCII text, or UTF-8 JSON for
   structured data — follow the `0xF100`–`0xF103` pattern). Return
   `None` for "not supported" (→ NRC `0x31`).
3. If it needs a component the Diagnostic Manager doesn't have yet,
   pass it in the constructor (or a `bind_...` late-wiring method if
   the Execution Manager owns it, like `bind_execution_manager`).
4. Add a test reading it via `diag.read_did[_text|_json]` and a row
   in [protocols.md](protocols.md#data-identifiers-dids).

## Add a diagnostic service (SID)

1. Add a `SID_...` constant and a handler method
   `_my_service(session, request) -> bytes | None` in the Diagnostic
   Manager; register it in the `handle_uds` dispatch dict.
2. Validate length/subfunction first and answer with
   `self._negative(sid, NRC_...)` — reuse existing NRC constants or
   add standard ones. Honour the suppress-positive-response bit
   (`0x80`) where the real service does.
3. Gate on session/security if appropriate (pattern:
   `_routine_control` checks extended session → NRC `0x22`, then
   unlocked → NRC `0x33`).
4. Positive response SID is request SID + `0x40`.
5. Add client support + tests (positive and negative paths) and
   document in [protocols.md](protocols.md#services).

## Add a native test application (on-target payload)

For low-level tests that must execute **on** the ECU (CPU load,
memory pressure, …). Full rules in
[`../native_apps/README.md`](../native_apps/README.md); summary:

1. Create `native_apps/<app>/` with portable C11 `main.c`
   (pthreads only; OS specifics via `native_apps/common/`), a
   `CMakeLists.txt` (`add_executable` + `native_app_package(<app>)`)
   and `manifest.json` declaring `supported_targets`, `parameters`
   (min/max/default) and `safety` limits. Enforce hard caps in the
   binary itself and honour SIGTERM.
2. Emit exactly one JSON result line on stdout at exit — the
   Native App Manager captures it for DID `0xF104` readback.
3. Add `add_subdirectory(<app>)` to `native_apps/CMakeLists.txt`.
4. Build/package per target:
   `cmake --preset linux-x86_64 && cmake --build --preset linux-x86_64`
   then `cmake --install build/linux-x86_64 --prefix build/linux-x86_64/dist`.
   The manifest is stamped with `built_target`; the ECU refuses
   payloads built for another OS/arch.
5. Trigger it from system tests via RoutineControl `0xFF10`
   (`diag.start_native_app(...)`); parameters are re-validated
   server-side against your manifest. Add tests + inventory entry.
6. New target OS/arch: add a toolchain file + preset under
   `native_apps/cmake/toolchains/` and `CMakePresets.json`, and a
   CI matrix entry. QNX already has a documented preset
   (`qnx-arm64`, needs the SDP).

## Configuration changes

`ecu/config/ecu_config.json` sections: `ecu` (identity → DIDs),
`network` (bind/advertised host, ports, SD multicast), `vehicle`
(initial simulation values), `persistency.path`, `services`
(offered at boot), `applications` (dependency graph + restart
policies). Environment overrides exist for hosts/ports/persistency
path only (see [getting-started.md](getting-started.md#5-configuration-knobs));
new knobs should follow the same pattern in `ecu/config.py` and be
documented there. Keep defaults matching the fixed addressing
(172.28.0.10, 13400/30501/30490) — CI and tests assume them.

## Coding conventions

- **ECU code: Python 3.11+ standard library only.** No pip
  dependencies in `ecu/` or the image. Tests may use pytest only.
- One package per component under `ecu/`, implementation in
  `<name>.py`, public symbols re-exported from `__init__.py`.
- Components take optional collaborators (`dlt=None`, …) and must
  not crash when they're absent.
- Log through DLT with your context ID; no bare `print` outside the
  DLT console echo.
- Threading: daemon threads with names, `threading.Event` stop
  flags, socket timeouts ≤ 0.5 s so `stop()` is prompt, locks around
  shared state.
- Wire code: `struct` with explicit `>` formats; validate lengths
  before unpacking; drop-and-log malformed datagrams, never crash a
  receive loop.
- **Test clients never import `ecu/`** — re-implement from
  [protocols.md](protocols.md).
- Docstrings explain *why* and cite the relevant spec flavour
  (AUTOSAR/ISO) where a format is borrowed; mark simplifications
  honestly instead of implying full compliance.
- Update docs in the same change: behaviour → `docs/`; test count →
  [testing.md](testing.md) inventory; addressing/ports →
  [architecture.md](architecture.md) and README.
