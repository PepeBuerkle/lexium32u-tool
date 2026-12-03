# Lexium 32U Tool

Kommunikations- und Diagnosetool für Schneider Electric **Lexium 32** Servoantriebe über **Modbus TCP**.

## Funktionen

| Befehl    | Zweck |
|-----------|-------|
| `params`  | bekannte Parameter auflisten (inkl. Prüfstatus) |
| `read`    | einen oder mehrere Parameter lesen |
| `write`   | Parameter schreiben (nur geprüfte, beschreibbare Parameter) |
| `raw`     | Holding-Register direkt lesen (zur Adressprüfung) |
| `status`  | DS402-Zustand und letzten Fehlercode anzeigen |
| `monitor` | Parameter zyklisch lesen, optional als CSV aufzeichnen |

## Installation

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## Beispiele

```bash
.venv/bin/lexium32u params
.venv/bin/lexium32u status --host 192.168.0.10
.venv/bin/lexium32u read --host 192.168.0.10 _p_act _v_act _I_act
.venv/bin/lexium32u monitor --host 192.168.0.10 _v_act _I_act --interval 0.5 --csv log.csv
.venv/bin/lexium32u raw --host 192.168.0.10 6916 2
```

Verbindungsoptionen: `--port` (502), `--unit` (Modbus Unit-ID, Standard 1), `--timeout`, `--low-word-first` (Wortreihenfolge bei 32-bit-Werten).

## ⚠️ Parameteradressen prüfen

Die Adressen in [src/lexium32u_tool/data/parameters.toml](src/lexium32u_tool/data/parameters.toml) sind **Startwerte und nicht verifiziert**.
Vor dem Einsatz jede Adresse, jeden Datentyp und jede Skalierung mit dem Lexium-32-Handbuch der eingesetzten Firmware abgleichen und dann `verified = true` setzen.
Schreibzugriffe auf ungeprüfte Parameter verweigert das Tool, außer mit `--allow-unverified`.

Eine eigene Liste lässt sich mit `--params-file meine_parameter.toml` laden.

## Struktur

```
src/lexium32u_tool/
  cli.py          Kommandozeile
  connection.py   Modbus-TCP-Client (pymodbus)
  parameters.py   Parameterdefinitionen, Register ↔ Wert
  ds402.py        Auswertung des DS402-Statusworts
  data/parameters.toml
tests/            pytest (läuft ohne Hardware, mit Fake-Backend)
```

## Tests

```bash
.venv/bin/pytest
```
