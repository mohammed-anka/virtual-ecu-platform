"""Virtual ECU entry point.

Boot sequence:

1. Load configuration (``ecu/config/ecu_config.json`` + env overrides).
2. Create platform components (DLT, Persistency, State Manager,
   Health Manager, SOME/IP-SD, SOME/IP application, Diagnostic Manager).
3. Register them with the Execution Manager using the dependency graph
   from the configuration and start them in dependency order.
4. Offer VehicleService via SOME/IP-SD and move the ECU state
   Startup -> Running.
5. Serve until SIGTERM/SIGINT, then shut down gracefully in reverse
   order (Running -> Shutdown -> Off).

Run with:  python3 -m ecu.main
"""

from __future__ import annotations

import signal
import threading

from ecu.config import load_config
from ecu.diagnostic_manager import DiagnosticManager
from ecu.dlt_manager import DltManager
from ecu.execution_manager import AppSpec, ExecutionManager
from ecu.health_manager import HealthManager
from ecu.native_app_manager import NativeAppManager
from ecu.persistency import Persistency
from ecu.someip import SomeIpApplication
from ecu.someip.someip import INSTANCE_ID, SERVICE_ID
from ecu.someip_sd import SomeIpSdServer
from ecu.state_manager import EcuState, StateManager


class VirtualEcu:
    def __init__(self, config: dict) -> None:
        self.config = config
        net = config["network"]
        self.dlt = DltManager()
        self.persistency = Persistency(
            config.get("persistency", {}).get(
                "path", "/tmp/virtual-ecu/persistency.json"
            ),
            dlt=self.dlt,
        )
        self.state_manager = StateManager(dlt=self.dlt)
        self.health_manager = HealthManager(dlt=self.dlt)
        self.someip_app = SomeIpApplication(
            bind_host=net["bind_host"],
            port=int(net["someip_port"]),
            vehicle_config=config.get("vehicle", {}),
            dlt=self.dlt,
            persistency=self.persistency,
            health=self.health_manager,
        )
        self.someip_sd = SomeIpSdServer(
            bind_host=net["bind_host"],
            port=int(net["someip_sd_port"]),
            advertised_host=net.get("advertised_host", net["bind_host"]),
            multicast_group=net.get("someip_sd_multicast"),
            dlt=self.dlt,
            on_subscribe=self._on_subscribe,
        )
        native_cfg = config.get("native_apps", {})
        self.native_app_manager = NativeAppManager(
            apps_dir=native_cfg.get("dir", "/opt/ecu/native_apps"),
            platform_os=native_cfg.get("platform_os"),
            platform_arch=native_cfg.get("platform_arch"),
            dlt=self.dlt,
            health=self.health_manager,
        )
        self.diagnostic_manager = DiagnosticManager(
            bind_host=net["bind_host"],
            port=int(net["diagnostic_port"]),
            ecu_identity=config.get("ecu", {}),
            state_manager=self.state_manager,
            dlt=self.dlt,
            health_manager=self.health_manager,
            doip_config=config.get("diagnostics", {}),
        )
        self.execution_manager = ExecutionManager(dlt=self.dlt)
        self.diagnostic_manager.bind_execution_manager(
            self.execution_manager
        )
        self.diagnostic_manager.bind_native_app_manager(
            self.native_app_manager
        )
        self._register_applications()
        self._shutdown_event = threading.Event()

    def _register_applications(self) -> None:
        components = {
            "dlt_manager": self.dlt,
            "persistency": self.persistency,
            "state_manager": self.state_manager,
            "health_manager": self.health_manager,
            "native_app_manager": self.native_app_manager,
            "someip_sd": self.someip_sd,
            "someip_application": self.someip_app,
            "diagnostic_manager": self.diagnostic_manager,
        }
        for app_config in self.config.get("applications", []):
            name = app_config["name"]
            if name not in components:
                self.dlt.warn("EMGR", f"unknown application {name}, skipped")
                continue
            self.execution_manager.register(
                AppSpec(
                    name=name,
                    app=components[name],
                    dependencies=app_config.get("dependencies", []),
                    restart_policy=app_config.get(
                        "restart_policy", "on_failure"
                    ),
                )
            )

    def _on_subscribe(self, entry, address) -> None:
        if entry.service_id == SERVICE_ID:
            self.someip_app.add_subscriber(address)

    def boot(self) -> None:
        identity = self.config.get("ecu", {})
        self.dlt.info(
            "BOOT",
            f"{identity.get('name', 'VirtualECU')} "
            f"SW {identity.get('software_version', '?')} booting",
        )
        self.execution_manager.start_all()
        net = self.config["network"]
        for service in self.config.get("services", []):
            self.someip_sd.offer_service(
                service_id=int(service["service_id"]),
                instance_id=int(service["instance_id"]),
                service_port=int(net["someip_port"]),
                major_version=int(service.get("major_version", 1)),
                minor_version=int(service.get("minor_version", 0)),
                ttl=int(service.get("ttl_seconds", 10)),
            )
        self.state_manager.transition(EcuState.RUNNING)
        self.dlt.info("BOOT", "ECU running, ready for testers")

    def shutdown(self) -> None:
        self.dlt.info("BOOT", "shutdown requested")
        if self.state_manager.state is EcuState.RUNNING:
            self.state_manager.transition(EcuState.SHUTDOWN)
        # Stop applications in reverse dependency order. The state
        # manager app performs Shutdown -> Off itself.
        self.execution_manager.stop_all()
        self._shutdown_event.set()

    def run(self) -> None:
        self.boot()

        def _signal_handler(signum, _frame):
            self.dlt.info("BOOT", f"signal {signum} received")
            threading.Thread(target=self.shutdown, daemon=True).start()

        signal.signal(signal.SIGTERM, _signal_handler)
        signal.signal(signal.SIGINT, _signal_handler)
        self._shutdown_event.wait()


def main() -> None:
    config = load_config()
    VirtualEcu(config).run()


if __name__ == "__main__":
    main()
