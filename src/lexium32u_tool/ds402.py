"""Auswertung des CiA-402 (DS402) Statusworts."""

from __future__ import annotations

from dataclasses import dataclass

STATUS_BITS = {
    0: "Ready to switch on",
    1: "Switched on",
    2: "Operation enabled",
    3: "Fault",
    4: "Voltage enabled",
    5: "Quick stop",
    6: "Switch on disabled",
    7: "Fehler Klasse 0 (Warnung)",
    8: "HALT aktiv",
    9: "Remote",
    10: "Target reached",
    11: "Internal limit active",
    12: "Betriebsartspezifisch",
    13: "x_err",
    14: "x_end",
    15: "ref_ok",
}

# (Maske, Wert, Zustand) laut CiA 402
_STATES = [
    (0x004F, 0x0000, "Not ready to switch on"),
    (0x004F, 0x0040, "Switch on disabled"),
    (0x006F, 0x0021, "Ready to switch on"),
    (0x006F, 0x0023, "Switched on"),
    (0x006F, 0x0027, "Operation enabled"),
    (0x006F, 0x0007, "Quick stop active"),
    (0x004F, 0x000F, "Fault reaction active"),
    (0x004F, 0x0008, "Fault"),
]


@dataclass(frozen=True)
class StatusWord:
    raw: int

    @property
    def state(self) -> str:
        for mask, value, name in _STATES:
            if self.raw & mask == value:
                return name
        return "Unbekannt"

    @property
    def active_bits(self) -> list[str]:
        return [name for bit, name in STATUS_BITS.items() if self.raw & (1 << bit)]

    @property
    def fault(self) -> bool:
        return bool(self.raw & 0x0008)

    @property
    def warning(self) -> bool:
        return bool(self.raw & 0x0080)

    def __str__(self) -> str:
        return f"0x{self.raw:04X} – {self.state}"
