"""Modbus-Verbindung zum Lexium 32: TCP (Netzwerk) oder RTU (seriell/USB)."""

from __future__ import annotations

import inspect
from typing import Protocol

from lexium32u_tool.parameters import Parameter


class LexiumError(Exception):
    """Fehler bei der Kommunikation mit dem Antrieb."""


class ModbusBackend(Protocol):
    def connect(self) -> bool: ...
    def close(self) -> None: ...
    def read_holding_registers(self, address: int, **kwargs): ...
    def write_registers(self, address: int, values: list[int], **kwargs): ...


class LexiumClient:
    """Liest und schreibt Lexium-Parameter über ein pymodbus-Backend.

    Erzeugen über `LexiumClient.tcp(...)` oder `LexiumClient.rtu(...)`;
    für Tests kann ein Fake-Backend direkt übergeben werden.

    wide_access: Jeder Parameter wird als 32 bit (2 Register) übertragen,
    auch 16-bit-Typen. Der LXM32U antwortet auf 1-Register-Zugriffe mit
    Modbus-Ausnahme 3.
    """

    def __init__(
        self,
        backend: ModbusBackend,
        unit_id: int = 1,
        *,
        name: str = "Antrieb",
        high_word_first: bool = True,
        wide_access: bool = True,
    ) -> None:
        self._client = backend
        self.name = name
        self.unit_id = unit_id
        self.high_word_first = high_word_first
        self.wide_access = wide_access
        self._unit_kw = _unit_keyword(backend)

    @classmethod
    def tcp(
        cls, host: str, port: int = 502, unit_id: int = 1, timeout: float = 3.0, **kwargs
    ) -> "LexiumClient":
        from pymodbus.client import ModbusTcpClient

        backend = ModbusTcpClient(host, port=port, timeout=timeout)
        return cls(backend, unit_id, name=f"{host}:{port}", **kwargs)

    @classmethod
    def rtu(
        cls,
        port: str,
        baudrate: int = 19200,
        parity: str = "E",
        stopbits: int = 1,
        unit_id: int = 1,
        timeout: float = 1.0,
        **kwargs,
    ) -> "LexiumClient":
        from pymodbus import FramerType
        from pymodbus.client import ModbusSerialClient

        backend = ModbusSerialClient(
            port,
            framer=FramerType.RTU,
            baudrate=baudrate,
            parity=parity,
            stopbits=stopbits,
            bytesize=8,
            timeout=timeout,
        )
        return cls(backend, unit_id, name=f"{port} ({baudrate} 8{parity}{stopbits})", **kwargs)

    def __enter__(self) -> "LexiumClient":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def connect(self) -> None:
        if not self._client.connect():
            raise LexiumError(f"Keine Verbindung zu {self.name}")

    def close(self) -> None:
        self._client.close()

    def read_registers(self, address: int, count: int) -> list[int]:
        try:
            rr = self._client.read_holding_registers(
                address, count=count, **{self._unit_kw: self.unit_id}
            )
        except Exception as exc:  # pymodbus meldet Timeouts als Exception
            raise LexiumError(f"Keine Antwort von {self.name} (Adresse {address}): {exc}") from exc
        if rr.isError():
            raise LexiumError(f"Lesefehler an Adresse {address}: {_describe(rr)}")
        return list(rr.registers)

    def write_registers(self, address: int, values: list[int]) -> None:
        try:
            rr = self._client.write_registers(address, values, **{self._unit_kw: self.unit_id})
        except Exception as exc:
            raise LexiumError(f"Keine Antwort von {self.name} (Adresse {address}): {exc}") from exc
        if rr.isError():
            raise LexiumError(f"Schreibfehler an Adresse {address}: {_describe(rr)}")

    def read(self, param: Parameter) -> float | int:
        count = param.wire_count(self.wide_access)
        regs = self.read_registers(param.address, count)
        return param.decode(regs, high_word_first=self.high_word_first)

    def write(self, param: Parameter, value: float, *, allow_unverified: bool = False) -> None:
        if not param.writable:
            raise LexiumError(f"{param.name} ist schreibgeschützt")
        if not param.verified and not allow_unverified:
            raise LexiumError(
                f"{param.name}: Adresse ist nicht als geprüft markiert (verified = false). "
                "Bitte gegen das Handbuch prüfen oder --allow-unverified verwenden."
            )
        words = param.encode(value, high_word_first=self.high_word_first, wide=self.wide_access)
        self.write_registers(param.address, words)


_EXCEPTIONS = {
    1: "Funktion nicht unterstützt",
    2: "ungültige Adresse",
    3: "ungültiger Wert/Registeranzahl",
    4: "Gerätefehler",
    6: "Gerät beschäftigt",
}


def _describe(response: object) -> str:
    code = getattr(response, "exception_code", None)
    if code is None:
        return str(response)
    return f"Modbus-Ausnahme {code} ({_EXCEPTIONS.get(code, 'unbekannt')})"


def _unit_keyword(backend: object) -> str:
    """pymodbus hat den Parameter mehrfach umbenannt (unit → slave → device_id)."""
    try:
        params = inspect.signature(backend.read_holding_registers).parameters
    except (TypeError, ValueError):
        return "slave"
    for name in ("device_id", "slave", "unit"):
        if name in params:
            return name
    return "slave"


# USB-Kennung des LXM32U-Prototyps (am Mac gemessen). Unter Windows heißt der Port
# meist nur "USB Serial Device (COMn)", daher zusätzlich über VID/PID erkennen.
LEXIUM_USB_IDS = {(0x1CBE, 0x0002)}


def is_lexium_port(port) -> bool:
    """True, wenn ein Eintrag aus serial.tools.list_ports wie ein Lexium aussieht."""
    if (port.vid, port.pid) in LEXIUM_USB_IDS:
        return True
    return "lexium" in f"{port.product or ''} {port.description or ''}".lower()


def is_system_port(port) -> bool:
    """Eingebaute macOS-Ports ohne Antrieb dahinter (Bluetooth, Debug-Konsole)."""
    name = port.device.rsplit("/", 1)[-1].lower()
    return any(k in name for k in ("bluetooth-incoming-port", "debug-console", "wlan-debug"))
