"""Fehlercodes des Lexium 32 nachschlagen."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources


@dataclass(frozen=True)
class ErrorInfo:
    code: int
    error_class: int
    text: str

    @property
    def needs_power_cycle(self) -> bool:
        return self.error_class == 4


@lru_cache(maxsize=1)
def load_errors() -> dict[int, ErrorInfo]:
    """Fehlerliste aus dem Handbuch (lxm32_errors.json), überschrieben von errors.toml."""
    files = resources.files("lexium32u_tool")
    result = {}
    db = json.loads(files.joinpath("data/lxm32_errors.json").read_text("utf-8"))["errors"]
    for key, entry in db.items():
        result[int(key, 16)] = ErrorInfo(int(key, 16), entry["class"], entry["text"])
    for key, entry in tomllib.loads(files.joinpath("data/errors.toml").read_text("utf-8")).get("errors", {}).items():
        result[int(key, 16)] = ErrorInfo(int(key, 16), entry["class"], entry["text"])
    return result


def describe(code: int) -> str:
    """Kurzbeschreibung für die Anzeige, z. B. in `status`."""
    if code == 0:
        return "kein Fehler"
    info = load_errors().get(code)
    if info is None:
        return "Beschreibung siehe Handbuch, Kapitel Fehlerbehebung"
    reset = "Aus- und Einschalten nötig" if info.needs_power_cycle else "Fault Reset"
    return f"{info.text} (Fehlerklasse {info.error_class}, Zurücksetzen: {reset})"
