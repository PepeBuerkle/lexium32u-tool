"""Fehlercodes des Lexium 32 nachschlagen."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from importlib import resources


@dataclass(frozen=True)
class ErrorInfo:
    code: int
    error_class: int
    text: str

    @property
    def needs_power_cycle(self) -> bool:
        return self.error_class == 4


def load_errors() -> dict[int, ErrorInfo]:
    text = resources.files("lexium32u_tool").joinpath("data/errors.toml").read_text("utf-8")
    data = tomllib.loads(text).get("errors", {})
    return {
        int(key, 16): ErrorInfo(int(key, 16), entry["class"], entry["text"])
        for key, entry in data.items()
    }


def describe(code: int) -> str:
    """Kurzbeschreibung für die Anzeige, z. B. in `status`."""
    if code == 0:
        return "kein Fehler"
    info = load_errors().get(code)
    if info is None:
        return "Beschreibung siehe Handbuch, Kapitel Fehlerbehebung"
    reset = "Aus- und Einschalten nötig" if info.needs_power_cycle else "Fault Reset"
    return f"{info.text} (Fehlerklasse {info.error_class}, Zurücksetzen: {reset})"
