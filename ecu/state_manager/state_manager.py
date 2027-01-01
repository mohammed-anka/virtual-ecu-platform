"""State Manager: ECU / function-group state machine.

States mirror an AUTOSAR Adaptive function group lifecycle. Transitions
are guarded by an explicit table; illegal transitions raise
:class:`StateTransitionError` instead of silently corrupting the state.
Registered listeners are notified after every successful transition.
"""

from __future__ import annotations

import threading
from enum import Enum
from typing import Callable


class EcuState(Enum):
    OFF = "Off"
    STARTUP = "Startup"
    RUNNING = "Running"
    UPDATE = "Update"
    SHUTDOWN = "Shutdown"
    SLEEP = "Sleep"


ALLOWED_TRANSITIONS: dict[EcuState, set[EcuState]] = {
    EcuState.OFF: {EcuState.STARTUP},
    EcuState.STARTUP: {EcuState.RUNNING, EcuState.SHUTDOWN},
    EcuState.RUNNING: {EcuState.UPDATE, EcuState.SHUTDOWN},
    EcuState.UPDATE: {EcuState.RUNNING, EcuState.SHUTDOWN},
    EcuState.SHUTDOWN: {EcuState.OFF, EcuState.SLEEP, EcuState.STARTUP},
    EcuState.SLEEP: {EcuState.STARTUP, EcuState.OFF},
}


class StateTransitionError(RuntimeError):
    pass


class StateManager:
    def __init__(self, dlt=None) -> None:
        self._dlt = dlt
        self._state = EcuState.OFF
        self._lock = threading.Lock()
        self._listeners: list[Callable[[EcuState, EcuState], None]] = []
        self._history: list[str] = [EcuState.OFF.value]

    def start(self) -> None:
        self.transition(EcuState.STARTUP)

    def stop(self) -> None:
        if self._state is EcuState.SLEEP:
            self.transition(EcuState.OFF)
        elif self._state is not EcuState.OFF:
            if self._state is not EcuState.SHUTDOWN:
                self.transition(EcuState.SHUTDOWN)
            self.transition(EcuState.OFF)

    @property
    def state(self) -> EcuState:
        return self._state

    @property
    def history(self) -> list[str]:
        return list(self._history)

    def add_listener(
        self, listener: Callable[[EcuState, EcuState], None]
    ) -> None:
        self._listeners.append(listener)

    def can_transition(self, target: EcuState) -> bool:
        return target in ALLOWED_TRANSITIONS[self._state]

    def transition(self, target: EcuState) -> EcuState:
        with self._lock:
            if target is self._state:
                return self._state
            if not self.can_transition(target):
                raise StateTransitionError(
                    f"illegal transition {self._state.value} -> {target.value}"
                )
            previous, self._state = self._state, target
            self._history.append(target.value)
        if self._dlt:
            self._dlt.info(
                "STAT", f"state {previous.value} -> {target.value}"
            )
        for listener in list(self._listeners):
            listener(previous, target)
        return self._state
