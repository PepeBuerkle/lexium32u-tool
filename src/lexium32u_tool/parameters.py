"""Parameterdefinitionen und Umrechnung zwischen Registern und Werten."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

_TYPES = {
    # name: (Anzahl Register, vorzeichenbehaftet)
    "int16": (1, True),
    "uint16": (1, False),
    "int32": (2, True),
    "uint32": (2, False),
}


@dataclass(frozen=True)
class Parameter:
    name: str
    address: int
    type: str
    scale: float = 1
    unit: str = ""
    access: str = "r"
    description: str = ""
    verified: bool = False

    def __post_init__(self) -> None:
        if self.type not in _TYPES:
            raise ValueError(f"{self.name}: unbekannter Typ {self.type!r}")
        if self.access not in ("r", "rw"):
            raise ValueError(f"{self.name}: access muss 'r' oder 'rw' sein")

    @property
    def register_count(self) -> int:
        return _TYPES[self.type][0]

    @property
    def signed(self) -> bool:
        return _TYPES[self.type][1]

    @property
    def writable(self) -> bool:
        return self.access == "rw"

    def decode(self, registers: list[int], *, high_word_first: bool = True) -> float | int:
        """Wandelt gelesene 16-bit-Register in den skalierten Wert um."""
        if len(registers) != self.register_count:
            raise ValueError(
                f"{self.name}: {self.register_count} Register erwartet, {len(registers)} erhalten"
            )
        words = registers if high_word_first else list(reversed(registers))
        raw = 0
        for word in words:
            raw = (raw << 16) | (word & 0xFFFF)
        bits = 16 * self.register_count
        if self.signed and raw >= 1 << (bits - 1):
            raw -= 1 << bits
        value = raw * self.scale
        return int(value) if float(value).is_integer() and isinstance(self.scale, int) else value

    def encode(self, value: float, *, high_word_first: bool = True) -> list[int]:
        """Wandelt einen skalierten Wert in 16-bit-Register zum Schreiben um."""
        raw = round(value / self.scale)
        bits = 16 * self.register_count
        lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if self.signed else (0, (1 << bits) - 1)
        if not lo <= raw <= hi:
            raise ValueError(f"{self.name}: Rohwert {raw} außerhalb {lo}..{hi}")
        raw &= (1 << bits) - 1
        words = [(raw >> (16 * i)) & 0xFFFF for i in reversed(range(self.register_count))]
        return words if high_word_first else list(reversed(words))


def load_parameters(path: Path | None = None) -> dict[str, Parameter]:
    """Lädt die Parameterliste (Standard: mitgelieferte data/parameters.toml)."""
    if path is None:
        text = resources.files("lexium32u_tool").joinpath("data/parameters.toml").read_text("utf-8")
    else:
        text = Path(path).read_text("utf-8")
    data = tomllib.loads(text)
    return {
        name: Parameter(name=name, **fields)
        for name, fields in data.get("parameters", {}).items()
    }
