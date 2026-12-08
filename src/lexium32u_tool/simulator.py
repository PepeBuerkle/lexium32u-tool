"""Simulierter Lexium-32-Antrieb als Modbus-Backend (für Tests und Vorführung).

Bildet das am LXM32U beobachtete Verhalten nach: Zugriff nur mit 2 Registern
(sonst Modbus-Ausnahme 3), DS402-Zustandsmaschine über DCOMcontrol, Start im
Zustand Fault mit Fehler 1301. Wie beim Prototyp beobachtet, gelingt
Fault Reset ohne, das Einschalten der Endstufe aber nur mit exklusivem
Zugriff (AccessExcl = 1).
"""

from __future__ import annotations

import json
import math
import random
from importlib import resources
import threading
import time

CONTROL = 6914
STATUS = 6916
LAST_ERROR = 7178
P_ACT = 7706
V_ACT = 7744
I_ACT = 7686
UDC_ACT = 7198
ACCESS_INFO = 280
ACCESS_EXCL = 282
OPMODE = 6918
OPMODE_ACT = 6920
JOG_ACTIVATE = 6930
JOG_V_SLOW = 10504
JOG_V_FAST = 10506
DI_ACT = 2078
DQ_ACT = 2080
EEPROM_SAVE = 1026
ERR_RESET = 15114
ERR_NUMBER = 15362
ERR_FIELDS = {15364: "class", 15366: "time", 15368: "qual", 15370: "cycl", 15372: "etime"}
FIRMWARE = {258: 91200, 260: 123, 264: 45}
PV_TARGET = 6938
PP_P_TARGET = 6940
PP_V_TARGET = 6942
PP_OPTION = 6960
HM_METHOD = 6936
HM_V = 10248
HM_P_SETP = 6956
HM_P_HOME = 10262
POS_PER_V = 16384 / 60       # usr_p je s bei 1 usr_v (Standardskalierung: 16384 usr_p/U, usr_v = 1/min)
_HM_NEGATIVE = {1, 11, 12, 13, 14, 17, 27, 28, 29, 30, 33}


def _s32(value: int) -> int:
    return value - (1 << 32) if value & 0x80000000 else value


def _defaults() -> dict[int, int]:
    """Werkseinstellungen aller Parameter aus der Handbuch-Datenbank als Rohwerte."""
    text = resources.files("lexium32u_tool").joinpath("data/lxm32_parameters.json").read_text("utf-8")
    memory = {}
    for p in json.loads(text)["parameters"]:
        if p.get("default") is not None:
            memory[p["address"]] = round(p["default"] / p["scale"])
    return memory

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
        self.position = 10018.0
        self.velocity = 0.0
        self._last_control = 0
        self.exclusive = False
        self.memory = _defaults()
        self.opmode = 0
        self.jog_bits = 0
        self.pp_target: float | None = None
        self.pp_ack = False
        self.homing_since: float | None = None
        self.homed = False
        self.error_log = [
            {"code": 0x1301, "class": 4, "time": 3600, "qual": 0, "cycl": 0, "etime": 0},
            {"code": 0x7903, "class": 3, "time": 5400, "qual": 3, "cycl": 0, "etime": 0},
        ]
        self._err_ptr = 0
        self._err_current: dict = {}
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
                elif addr == ACCESS_EXCL:
                    self.exclusive = bool(value & 0xFFFF)
                elif addr == OPMODE:
                    self.opmode = value - (1 << 32) if value & 0x80000000 else value
                elif addr == JOG_ACTIVATE:
                    self.jog_bits = value & 0x7
                elif addr == ERR_RESET:
                    self._err_ptr = 0
                elif addr == EEPROM_SAVE:
                    pass                                    # Speichern sofort "fertig"
                elif addr in (STATUS, LAST_ERROR, P_ACT, V_ACT, I_ACT, UDC_ACT, ACCESS_INFO, OPMODE_ACT,
                      DI_ACT, DQ_ACT, ERR_NUMBER, *ERR_FIELDS, *FIRMWARE):
                    return _Response(exception_code=2)
                else:
                    self.memory[addr] = value
            return _Response()

    # --- Simulation ------------------------------------------------------
    def _status(self) -> int:
        word = _STATUS_WORDS[self.state]
        if self.homed:
            word |= 0x8000                                # ref_ok
        if self.state != "operation_enabled":
            return word
        standstill = abs(self.velocity) < 1
        halt = self._last_control & 0x0100
        reached = {1: self.pp_target is None, 3: abs(self.velocity - self._pv_target()) < 1,
                   6: self.homing_since is None}.get(self.opmode, standstill)
        if halt:
            reached = standstill
        bit12 = {1: self.pp_ack, 3: standstill, 6: self.homed and self.homing_since is None}.get(self.opmode, False)
        return word | (0x0400 if reached else 0) | (0x1000 if bit12 else 0) | (0x4000 if standstill else 0)

    def _pv_target(self) -> float:
        return _s32(self.memory.get(PV_TARGET, 0))

    def _value(self, addr: int) -> int:
        t = time.monotonic() - self._t0
        if addr == STATUS:
            return self._status()
        if addr == LAST_ERROR:
            return self.last_error
        if addr == CONTROL:
            return self._last_control
        if addr == ACCESS_INFO:
            return 0x0301 if self.exclusive else 0x0400
        if addr == ACCESS_EXCL:
            return int(self.exclusive)
        if addr == OPMODE_ACT:
            return self.opmode
        if addr == OPMODE:
            return self.opmode
        if addr == JOG_ACTIVATE:
            return self.jog_bits
        if addr == DI_ACT:
            return 0b100101 if self.state != "fault" else 0b000101
        if addr == DQ_ACT:
            return 0b001 if self.state == "operation_enabled" else 0
        if addr in FIRMWARE:
            return FIRMWARE[addr]
        if addr == EEPROM_SAVE:
            return 0
        if addr == ERR_NUMBER:
            if self._err_ptr < len(self.error_log):
                self._err_current = self.error_log[self._err_ptr]
                self._err_ptr += 1
                return self._err_current["code"]
            self._err_current = {}
            return 0
        if addr in ERR_FIELDS:
            return self._err_current.get(ERR_FIELDS[addr], 0)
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
        target = 0.0
        if self.state == "operation_enabled" and not self._last_control & 0x0100:   # Bit 8 Halt
            if self.opmode == -1 and self.jog_bits & 3:
                speed = self.memory.get(JOG_V_FAST if self.jog_bits & 4 else JOG_V_SLOW, 60)
                target = speed if self.jog_bits & 1 else -speed
            elif self.opmode == 3:
                target = self._pv_target()
            elif self.opmode == 1 and self.pp_target is not None:
                dist = self.pp_target - self.position
                if abs(dist) < 20 and abs(self.velocity) < 3:
                    self.position, self.velocity, self.pp_target = self.pp_target, 0.0, None
                    return
                vmax = self.memory.get(PP_V_TARGET, 60)
                step = min(vmax, abs(dist) / POS_PER_V * 4)          # Bremsrampe vor dem Ziel
                self.velocity = math.copysign(step, dist)
                move = self.velocity * dt * POS_PER_V
                self.position = self.pp_target if abs(move) >= abs(dist) else self.position + move
                return
            elif self.opmode == 6 and self.homing_since is not None:
                if now - self.homing_since < 1.2:
                    method = self.memory.get(HM_METHOD, 18)
                    speed = self.memory.get(HM_V, 60)
                    target = -speed if method in _HM_NEGATIVE else speed
                else:                                   # Schalter "gefunden"
                    self.position = _s32(self.memory.get(HM_P_HOME, 0))
                    self.velocity, self.homing_since, self.homed = 0.0, None, True
                    return
        elif self.state != "operation_enabled":
            self.pp_target = self.homing_since = None
        self.velocity += (target - self.velocity) * min(1.0, dt * 4)
        self.position += self.velocity * dt * POS_PER_V

    def _control(self, word: int) -> None:
        rising_reset = word & 0x0080 and not self._last_control & 0x0080
        rising_start = word & 0x0010 and not self._last_control & 0x0010
        self._last_control = word
        self.pp_ack = bool(word & 0x0010) and self.pp_ack
        if self.state == "operation_enabled" and rising_start:
            self._advance()
            if self.opmode == 1:                       # neuer Sollwert (Bit 6: relativ)
                target = _s32(self.memory.get(PP_P_TARGET, 0))
                if word & 0x0040:
                    base = self.position if self.memory.get(PP_OPTION, 0) == 2 or self.pp_target is None \
                        else self.pp_target
                    target += base
                self.pp_target, self.pp_ack = float(target), True
            elif self.opmode == 6:
                if self.memory.get(HM_METHOD, 18) == 35:   # Maßsetzen ohne Bewegung
                    self.position = _s32(self.memory.get(HM_P_SETP, 0))
                    self.homed = True
                else:
                    self.homed, self.homing_since = False, time.monotonic()
        if self.opmode == 6 and self.homing_since is not None and not word & 0x0010:
            self.homing_since = None                   # Bit 4 weg → Homing abgebrochen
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
        elif not self.exclusive and cmd & 0x000F in (0x0007, 0x000F):
            return                                  # wie Prototyp: ohne Exklusivzugriff ignoriert
        elif cmd & 0x000F == 0x0007 and self.state in ("ready", "operation_enabled"):
            self.state = "switched_on"
        elif cmd & 0x000F == 0x000F and self.state in ("switched_on", "quick_stop"):
            self.state = "operation_enabled"
