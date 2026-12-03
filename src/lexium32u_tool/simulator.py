"""Simulierter Lexium-32-Antrieb als Modbus-Backend (für Tests und Vorführung).

Bildet das am LXM32U beobachtete Verhalten nach: Zugriff nur mit 2 Registern
(sonst Modbus-Ausnahme 3), DS402-Zustandsmaschine über DCOMcontrol, Start im
Zustand Fault mit Fehler 1301.
"""

from __future__ import annotations

import math
import random
import threading
import time

CONTROL = 6914
STATUS = 6916
LAST_ERROR = 7178
P_ACT = 7706
V_ACT = 7744
I_ACT = 7686
UDC_ACT = 7198

_STATUS_WORDS = {
    "fault": 0x6018,
    "switch_on_disabled": 0x0250,
    "ready": 0x0231,
    "switched_on": 0x0233,
    "operation_enabled": 0x0237,
    "quick_stop": 0x0217,
}


class _Response:
    def __init__(self, registers=None, exception_code=None):
        self.registers = registers or []
        self.exception_code = exception_code

    def isError(self) -> bool:
        return self.exception_code is not None

    def __str__(self) -> str:
        return f"Exception {self.exception_code}" if self.isError() else "OK"


class SimulatedDrive:
    def __init__(self, *, start_in_fault: bool = True) -> None:
        self.state = "fault" if start_in_fault else "switch_on_disabled"
        self.last_error = 0x1301 if start_in_fault else 0
        self.memory: dict[int, int] = {}
        self.position = 10018.0
        self.velocity = 0.0
        self._last_control = 0
        self._t0 = time.monotonic()
        self._lock = threading.Lock()

    # --- Backend-Schnittstelle -------------------------------------------
    def connect(self) -> bool:
        return True

    def close(self) -> None:
        pass

    def read_holding_registers(self, address: int, count: int = 1, device_id: int = 1):
        if count % 2 or address % 2:
            return _Response(exception_code=3)
        with self._lock:
            self._advance()
            words: list[int] = []
            for addr in range(address, address + count, 2):
                value = self._value(addr) & 0xFFFFFFFF
                words += [value >> 16, value & 0xFFFF]
            return _Response(words)

    def write_registers(self, address: int, values: list[int], device_id: int = 1):
        if len(values) % 2 or address % 2:
            return _Response(exception_code=3)
        with self._lock:
            for i in range(0, len(values), 2):
                addr = address + i
                value = (values[i] << 16) | values[i + 1]
                if addr == CONTROL:
                    self._control(value & 0xFFFF)
                elif addr in (STATUS, LAST_ERROR, P_ACT, V_ACT, I_ACT, UDC_ACT):
                    return _Response(exception_code=2)
                else:
                    self.memory[addr] = value
            return _Response()

    # --- Simulation ------------------------------------------------------
    def _value(self, addr: int) -> int:
        t = time.monotonic() - self._t0
        if addr == STATUS:
            return _STATUS_WORDS[self.state]
        if addr == LAST_ERROR:
            return self.last_error
        if addr == CONTROL:
            return self._last_control
        if addr == P_ACT:
            return int(self.position)
        if addr == V_ACT:
            noise = random.choice((-2, -1, 0, 0, 0, 1))
            return int(self.velocity) + noise
        if addr == I_ACT:
            amps = 0.0
            if self.state == "operation_enabled":
                amps = 0.35 + 0.05 * math.sin(t * 2)
            return int(amps * 100) & 0xFFFF
        if addr == UDC_ACT:
            return int((316.0 + 0.6 * math.sin(t / 3) + random.uniform(-0.3, 0.3)) * 10)
        return self.memory.get(addr, 0)

    def _advance(self) -> None:
        now = time.monotonic()
        dt = now - getattr(self, "_last_step", now)
        self._last_step = now
        target = 300.0 if self.state == "operation_enabled" else 0.0
        self.velocity += (target - self.velocity) * min(1.0, dt * 2)
        self.position += self.velocity * dt

    def _control(self, word: int) -> None:
        rising_reset = word & 0x0080 and not self._last_control & 0x0080
        self._last_control = word
        if self.state == "fault":
            if rising_reset:
                self.state = "switch_on_disabled"
            return
        cmd = word & 0x008F
        if cmd & 0x0002 == 0:                       # Disable voltage
            self.state = "switch_on_disabled"
        elif cmd & 0x0004 == 0:                     # Quick stop
            self.state = "quick_stop" if self.state == "operation_enabled" else "switch_on_disabled"
        elif cmd & 0x000F == 0x0006:                # Shutdown
            self.state = "ready"
        elif cmd & 0x000F == 0x0007 and self.state in ("ready", "operation_enabled"):
            self.state = "switched_on"
        elif cmd & 0x000F == 0x000F and self.state in ("switched_on", "quick_stop"):
            self.state = "operation_enabled"
