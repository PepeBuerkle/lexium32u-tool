"""Erzeugt die Fehlercode-Liste aus dem LXM32M-Benutzerhandbuch.

    python tools/extract_lxm32_errors.py manual.txt src/lexium32u_tool/data/lxm32_errors.json

Die Tabelle hat drei Spalten (Beschreibung, Ursache, Abhilfe), die im
PDF-Text teils ineinanderlaufen. Gespeichert wird daher der Text des
Eintrags bis zur Zeile "Parameter _..." als Beschreibung, gekürzt.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROW = re.compile(r"^([0-9A-F]{4}) ([0-4]) (.+)$")


def main() -> None:
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    lines = [l.strip() for l in src.read_text("utf-8").splitlines()]
    errors = {}
    for k, line in enumerate(lines):
        m = ROW.match(line)
        if not m or m.group(1) in errors:
            continue
        parts = [m.group(3)]
        for nxt in lines[k + 1:k + 6]:
            if ROW.match(nxt) or nxt.startswith(("Parameter _", "=== SEITE", "Fehlercode")) \
                    or re.fullmatch(r"(\d+ )?0198441113766\.14( \d+)?", nxt):
                break
            parts.append(nxt)
        text = " ".join(parts).replace("- ", "-")
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) > 160:
            text = text[:157].rsplit(" ", 1)[0] + " …"
        errors[m.group(1)] = {"class": int(m.group(2)), "text": text}
    data = {
        "source": "Lexium32M Servoantrieb Benutzerhandbuch, 0198441113766.14 (07.2022), Fehlerbehebung",
        "errors": dict(sorted(errors.items())),
    }
    dst.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    print(f"{len(errors)} Fehlercodes geschrieben nach {dst}")


if __name__ == "__main__":
    main()
