"""Parameterdefinitionen und Umrechnung zwischen Registern und Werten."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

_TYPES = {
    # name: (Anzahl Register, vorzeichenbehaftet); 8-bit-Werte liegen in einem Register
    "int8": (1, True),
    "uint8": (1, False),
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
    display: str = "dec"  # "dec" oder "hex"
    # aus dem Handbuch (lxm32_parameters.json); optional
    short: str = ""
    group: str = ""
    min: float | None = None
    max: float | None = None
    default: float | None = None
    persistent: bool = False
    options: tuple = field(default=(), compare=False)

    def __post_init__(self) -> None:
        if self.type not in _TYPES:
            raise ValueError(f"{self.name}: unbekannter Typ {self.type!r}")
        if self.access not in ("r", "rw"):
            raise ValueError(f"{self.name}: access muss 'r' oder 'rw' sein")
        if self.display not in ("dec", "hex"):
            raise ValueError(f"{self.name}: display muss 'dec' oder 'hex' sein")

    @property
    def register_count(self) -> int:
        return _TYPES[self.type][0]

    @property
    def signed(self) -> bool:
        return _TYPES[self.type][1]

    @property
    def writable(self) -> bool:
        return self.access == "rw"

    def wire_count(self, wide: bool) -> int:
        """Anzahl Register auf dem Bus; bei wide immer 2 (32 bit)."""
        return 2 if wide else self.register_count

    def decode(self, registers: list[int], *, high_word_first: bool = True) -> float | int:
        """Wandelt gelesene 16-bit-Register in den skalierten Wert um.

        Bei 16-bit-Typen dürfen auch 2 Register (32-bit-Zugriff) übergeben
        werden; dann zählt nur das Low-Word.
        """
        if len(registers) not in (self.register_count, 2):
            raise ValueError(
                f"{self.name}: {self.register_count} Register erwartet, {len(registers)} erhalten"
            )
        words = registers if high_word_first else list(reversed(registers))
        if self.register_count == 1:
            words = words[-1:]
        raw = 0
        for word in words:
            raw = (raw << 16) | (word & 0xFFFF)
        bits = 16 * self.register_count
        if self.signed and raw >= 1 << (bits - 1):
            raw -= 1 << bits
        if isinstance(self.scale, int):
            return raw * self.scale
        return round(raw * self.scale, 6)

    def encode(self, value: float, *, high_word_first: bool = True, wide: bool = False) -> list[int]:
        """Wandelt einen skalierten Wert in 16-bit-Register zum Schreiben um.

        wide: 16-bit-Typen als 32 bit senden (mit Vorzeichenerweiterung).
        """
        raw = round(value / self.scale)
        bits = {"int8": 8, "uint8": 8}.get(self.type, 16 * self.register_count)
        lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if self.signed else (0, (1 << bits) - 1)
        if not lo <= raw <= hi:
            raise ValueError(f"{self.name}: Rohwert {raw} außerhalb {lo}..{hi}")
        if self.min is not None and value < self.min - 1e-9 or \
                self.max is not None and value > self.max + 1e-9:
            lo_txt = "…" if self.min is None else f"{self.min:g}"
            hi_txt = "…" if self.max is None else f"{self.max:g}"
            raise ValueError(f"{self.name}: Wert {value:g} außerhalb {lo_txt} … {hi_txt}")
        count = self.wire_count(wide)
        raw &= (1 << (16 * count)) - 1
        words = [(raw >> (16 * i)) & 0xFFFF for i in reversed(range(count))]
        return words if high_word_first else list(reversed(words))


    def option_name(self, value) -> str:
        for opt in self.options:
            if opt["value"] == value:
                return opt["name"]
        return ""


_DB_FIELDS = {"address", "type", "scale", "unit", "access", "description", "short", "group",
              "min", "max", "default", "persistent", "options"}


def _from_db() -> dict[str, Parameter]:
    text = resources.files("lexium32u_tool").joinpath("data/lxm32_parameters.json").read_text("utf-8")
    params = {}
    for entry in json.loads(text)["parameters"]:
        fields = {k: v for k, v in entry.items() if k in _DB_FIELDS}
        fields["options"] = tuple(fields.get("options") or ())
        params[entry["name"]] = Parameter(name=entry["name"], verified=True, **fields)
    return params


def load_parameters(path: Path | None = None, *, with_database: bool = True) -> dict[str, Parameter]:
    """Lädt die Parameter.

    Basis ist die Datenbank aus dem LXM32M-Handbuch (data/lxm32_parameters.json,
    gilt als geprüft). Einträge aus data/parameters.toml (oder `path`)
    ergänzen oder überschreiben einzelne Felder, z. B. display oder verified.
    """
    params = _from_db() if with_database else {}
    if path is None:
        text = resources.files("lexium32u_tool").joinpath("data/parameters.toml").read_text("utf-8")
    else:
        text = Path(path).read_text("utf-8")
    for name, fields in tomllib.loads(text).get("parameters", {}).items():
        if name in params:
            base = params[name]
            merged = {k: getattr(base, k) for k in base.__dataclass_fields__ if k != "name"}
            merged.update(fields)
            params[name] = Parameter(name=name, **merged)
        else:
            params[name] = Parameter(name=name, **fields)
    return params
