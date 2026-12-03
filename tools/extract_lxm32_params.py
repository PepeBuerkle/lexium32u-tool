"""Erzeugt die Parameterdatenbank aus dem LXM32M-Benutzerhandbuch.

Aufruf (Text vorher mit pypdf aus dem PDF extrahiert, eine Datei mit
"=== SEITE n ==="-Trennern):

    python tools/extract_lxm32_params.py manual.txt src/lexium32u_tool/data/lxm32_parameters.json

Quelle: "Lexium32M Servoantrieb Benutzerhandbuch", 0198441113766.14 (07.2022),
Kapitel "Liste der Parameter sortiert nach Parametername".
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

TYPES = {"INT8", "UINT8", "INT16", "UINT16", "INT32", "UINT32"}
PAGE_TITLES = {"Servoantrieb Parameter", "Parameter Servoantrieb"}
FIELDBUS = re.compile(r"^(CANopen|Modbus|Profibus|CIP|ModbusTCP|EtherCAT|PROFINET)\b")
NAME = re.compile(r"^(_?[A-Za-z][A-Za-z0-9_]*)(?:\s+(.*))?$")
OPTION = re.compile(r"^(-?\d+)\s*/\s*([A-Za-z][\w]*)\s*(?:/[^:]*)?:\s*(.*)$")
STEP = re.compile(r"In Schritten von\s+([0-9]+(?:,[0-9]+)?)")


def _is_hmi(token: str) -> bool:
    """HMI-Namen erscheinen im Text mit verdoppelten Zeichen (z. B. 'MMoonn')."""
    t = token.replace("-", "").replace("→", "")
    return len(t) >= 2 and len(t) % 2 == 0 and all(t[i] == t[i + 1] for i in range(0, len(t), 2))


def _is_hmi_line(line: str) -> bool:
    parts = [p for p in line.replace("→", " ").split() if p]
    return bool(parts) and all(_is_hmi(p) for p in parts)


def _num(text: str):
    text = text.strip()
    if text in ("-", ""):
        return None
    try:
        return float(text) if "." in text else int(text)
    except ValueError:
        return None


def _decimals(*values: str) -> int:
    best = 0
    for v in values:
        v = v.strip()
        if re.fullmatch(r"-?\d+\.\d+", v):
            best = max(best, len(v.split(".")[1]))
    return best


def _type(line: str) -> str | None:
    """'INT16' oder 'INT16*' (abweichender Typ bei CANopen) → 'INT16'."""
    t = line.rstrip("*")
    return t if t in TYPES else None


def clean_lines(text: str) -> list[str]:
    """Liste ohne Seitenumbrüche, Seitentitel und den wiederholten Tabellenkopf."""
    start = text.index("ListederParametersortiertnachParametername")
    lines, skipping = [], False
    raw = [l.strip() for l in text[start:].splitlines()[1:]]
    for k, line in enumerate(raw):
        if skipping:
            skipping = line != "überFeldbus"
            continue
        if line == "Parametername" and k + 1 < len(raw) and raw[k + 1] == "HMI-Menü":
            skipping = True
            continue
        if not line or line.startswith("=== SEITE") or line in PAGE_TITLES:
            continue
        if re.fullmatch(r"(\d+ )?0198441113766\.14( \d+)?", line):
            continue
        lines.append(line)
    return lines


def _entry(seg: list[str]) -> dict | None:
    """Ein Parametereintrag: Name/Beschreibung, 4 Wertzeilen, Typ, R/W, Feldbusadressen."""
    t = next((k for k, l in enumerate(seg) if _type(l) and k + 1 < len(seg)
              and seg[k + 1] in ("R/W", "R/-")), None)
    if t is None or t < 4:
        return None
    m = NAME.match(seg[0])
    modbus = next((int(x.group(1)) for l in seg if (x := re.match(r"^Modbus (\d+)$", l))), None)
    if not m or modbus is None:
        return None
    name = m.group(1)
    unit_line, mn, df, mx = seg[t - 4:t]
    body = seg[:t - 4]
    if not body:                      # Einheit steht in der Namenszeile
        body, unit_line = [unit_line], None
    desc_lines = [m.group(2) or ""] + body[1:]
    unit = unit_line
    if unit_line is not None and " " in unit_line:
        head, unit = unit_line.rsplit(" ", 1)
        desc_lines.append(head)
    if unit_line is None:
        words = desc_lines[0].rsplit(" ", 1) if desc_lines[0] else []
        unit = words[-1] if len(words) == 2 else "-"
        if len(words) == 2:
            desc_lines[0] = words[0]
    desc_lines = [l for l in desc_lines if l and not _is_hmi_line(l) and not FIELDBUS.match(l)
                  and not l.startswith("* Datentyp") and l not in ("R/W", "R/-", "per.")]
    options, text_parts = [], []
    for l in desc_lines:
        om = OPTION.match(l)
        if om:
            options.append({"value": int(om.group(1)), "name": om.group(2).strip(),
                            "text": om.group(3).strip()})
        elif options and l[:1].islower():
            options[-1]["text"] += " " + l
        else:
            text_parts.append(l)
    description = " ".join(text_parts).replace("- ", "-").strip()
    short = description.split(". ")[0].rstrip(".") if description else ""
    step = STEP.search(description)
    dec = _decimals(mn, df, mx)
    scale = float(step.group(1).replace(",", ".")) if step else (10 ** -dec if dec else 1)
    return {
        "name": name, "short": short, "description": description,
        "unit": "" if unit in (None, "-") else unit,
        "min": _num(mn), "default": _num(df), "max": _num(mx),
        "type": _type(seg[t]).lower(),
        "access": "rw" if seg[t + 1] == "R/W" else "r",
        "persistent": "per." in seg[t + 2:t + 4],
        "address": modbus, "scale": scale, "options": options,
    }


def _split_multi(seg: list[str]) -> list[list[str]]:
    """Segment mit mehreren Einträgen an Zeilen nach einer Modbus/Feldbus-Gruppe teilen."""
    parts, cur, after_bus = [], [], False
    for l in seg:
        if after_bus and not FIELDBUS.match(l) and NAME.match(l) and not OPTION.match(l):
            parts.append(cur)
            cur = []
        after_bus = bool(FIELDBUS.match(l)) or (after_bus and FIELDBUS.match(l) is not None)
        cur.append(l)
    parts.append(cur)
    return parts


def parse(lines: list[str]) -> list[dict]:
    starts = [0] + [k for k in range(1, len(lines))
                    if lines[k - 1].startswith("PROFINET ") and NAME.match(lines[k])
                    and not FIELDBUS.match(lines[k])]
    params = []
    for n, a in enumerate(starts):
        seg = lines[a:starts[n + 1] if n + 1 < len(starts) else len(lines)]
        types = sum(1 for k, l in enumerate(seg) if _type(l) and k + 1 < len(seg)
                    and seg[k + 1] in ("R/W", "R/-"))
        for part in (_split_multi(seg) if types > 1 else [seg]):
            entry = _entry(part)
            if entry:
                params.append(entry)
    return params


# Gruppen wie im Parameterbaum von Lexium CT; erste passende Regel gewinnt.
GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("Gerät & Firmware", ("_prg", "_fw", "_hw", "_Ser", "_DEV", "_Module", "_ModeFirm", "DevName", "_Id")),
    ("Fehler & Warnungen", ("_ERR", "_Err", "_Warn", "_Sig", "_LastError", "_LastWarn", "ERR", "Err",
                            "ErrorResp", "WarnLatLed", "Invert_Error")),
    ("Istwerte: Position", ("_p_", "_p", "_Pos", "_Cap", "_Inc")),
    ("Istwerte: Geschwindigkeit", ("_v_", "_n_", "_v", "_n")),
    ("Istwerte: Strom & Moment", ("_I", "_tq", "_Iq", "_Id")),
    ("Istwerte: Spannung & Leistung", ("_U", "_Power", "_Volt", "_Mains")),
    ("Istwerte: Temperatur & Last", ("_Temp", "_Lo", "_Ix", "_Pwr", "_Act", "_OvLoad", "_Mfb")),
    ("Istwerte: Ein-/Ausgänge", ("_IO", "_AI", "_ANA", "_DQ", "_DI")),
    ("Istwerte: Status", ("_DCOM", "_action", "_Access", "_OpHours", "_StopFault", "_Sig")),
    ("Istwerte: Sonstige", ("_",)),
    ("Autotuning", ("AT_", "MT_")),
    ("Steuerung & Zugriff", ("DCOM", "DEVcmd", "Access", "DS402", "DSM", "HMIlocked", "IO_AutoEnable",
                             "AbsHome", "CommutCntCred")),
    ("Betriebsart Jog", ("JOG",)),
    ("Betriebsart Profile Position", ("PP",)),
    ("Betriebsart Profile Velocity", ("PV",)),
    ("Betriebsart Profile Torque", ("PT", "tq")),
    ("Betriebsart Homing", ("HM",)),
    ("Betriebsart Electronic Gear", ("GEAR", "IO_GEAR")),
    ("Betriebsart Motion Sequence", ("MSM",)),
    ("Betriebsart Interpolated Position", ("IP_", "IPp", "SyncMech")),
    ("Rampen & Begrenzungen", ("RAMP", "LIM", "CTRL_I_max", "CTRL_v_max", "Imax", "Vmax", "SPV")),
    ("Regler", ("CTRL", "CLSET", "BLSH")),
    ("Ein-/Ausgänge", ("IO", "DI_", "DQ_", "ANA", "AI", "MOD_", "IOfunct", "IOsig", "IOM1")),
    ("Encoder", ("ENC", "ESIM", "ShiftEnc", "Resol", "Sim")),
    ("Motor", ("M_", "MOT", "Mfb", "Commut", "Mains")),
    ("Haltebremse", ("BRK",)),
    ("Bremswiderstand", ("RES",)),
    ("Überwachung", ("MON", "OFS", "PosReg")),
    ("Skalierung", ("Scale", "ScalePOS", "ScaleVEL", "ScaleRAMP", "POSscale", "Inc")),
    ("Positionserfassung", ("Cap", "Touch", "RMAC")),
    ("Kommunikation", ("Mod", "MB", "CAN", "Can", "Eth", "Pnt", "DPL", "PB", "DVN", "ECAT", "Com",
                       "Sync", "Data", "Id", "fw")),
    ("Sicherheitsmodul eSM", ("eSM",)),
    ("Bedienfeld (HMI)", ("HMI",)),
    ("Parameterverwaltung", ("PAR", "Usr", "pref", "FTOF")),
    ("Motor", ("InvertDir", "PWM", "DCbus")),
]


def group_of(name: str) -> str:
    for group, prefixes in GROUPS:
        if name.startswith(prefixes):
            return group
    return "Sonstige"


def main() -> None:
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    params = parse(clean_lines(src.read_text("utf-8")))
    seen, unique = set(), []
    for p in params:
        if p["name"] in ("Bit", "Bits", "Wert"):      # Fehlerkennung durch verdrehten PDF-Text
            continue
        p["group"] = group_of(p["name"])
        if p["name"] not in seen:
            seen.add(p["name"])
            unique.append(p)
    data = {
        "source": "Lexium32M Servoantrieb Benutzerhandbuch, 0198441113766.14 (07.2022)",
        "parameters": unique,
    }
    dst.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    print(f"{len(unique)} Parameter geschrieben nach {dst}")


if __name__ == "__main__":
    main()
