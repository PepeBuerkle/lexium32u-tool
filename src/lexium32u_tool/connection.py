"""Modbus-TCP-Verbindung zum Lexium 32."""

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
    """Liest und schreibt Lexium-Parameter über Modbus TCP.

    `backend` kann für Tests durch einen Fake ersetzt werden.
    """

    def __init__(
        self,
        host: str,
        port: int = 502,
        unit_id: int = 1,
        timeout: float = 3.0,
        *,
        high_word_first: bool = True,
        backend: ModbusBackend | None = None,
    ) -> None:
        if backend is None:
            from pymodbus.client import ModbusTcpClient

            backend = ModbusTcpClient(host, port=port, timeout=timeout)
        self._client = backend
        self.host = host
        self.unit_id = unit_id
        self.high_word_first = high_word_first
        self._unit_kw = _unit_keyword(backend)

    def __enter__(self) -> "LexiumClient":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def connect(self) -> None:
        if not self._client.connect():
            raise LexiumError(f"Keine Verbindung zu {self.host}")

    def close(self) -> None:
        self._client.close()

    def read_registers(self, address: int, count: int) -> list[int]:
        rr = self._client.read_holding_registers(
            address, count=count, **{self._unit_kw: self.unit_id}
        )
        if rr.isError():
            raise LexiumError(f"Lesefehler an Adresse {address}: {rr}")
        return list(rr.registers)

    def write_registers(self, address: int, values: list[int]) -> None:
        rr = self._client.write_registers(address, values, **{self._unit_kw: self.unit_id})
        if rr.isError():
            raise LexiumError(f"Schreibfehler an Adresse {address}: {rr}")

    def read(self, param: Parameter) -> float | int:
        regs = self.read_registers(param.address, param.register_count)
        return param.decode(regs, high_word_first=self.high_word_first)

    def write(self, param: Parameter, value: float, *, allow_unverified: bool = False) -> None:
        if not param.writable:
            raise LexiumError(f"{param.name} ist schreibgeschützt")
        if not param.verified and not allow_unverified:
            raise LexiumError(
                f"{param.name}: Adresse ist nicht als geprüft markiert (verified = false). "
                "Bitte gegen das Handbuch prüfen oder --allow-unverified verwenden."
            )
        self.write_registers(param.address, param.encode(value, high_word_first=self.high_word_first))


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
