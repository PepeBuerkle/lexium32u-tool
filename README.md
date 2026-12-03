# Lexium 32U Tool

Kommunikations- und Diagnosetool für Schneider Electric **Lexium 32** Servoantriebe über **USB-C (Modbus RTU)** oder **Netzwerk (Modbus TCP)**.

## Browser-Oberfläche

```bash
.venv/bin/lexium32u web
```

Öffnet `http://127.0.0.1:8032/` im Browser. Dort: Verbindung per USB, Netzwerk oder Simulator; Status mit Fehler im Klartext; Live-Werte mit Verlauf; Aufzeichnung als CSV; Parameter lesen/schreiben.

**Steuerung** (Fault Reset, Endstufe ein/aus, Quick Stop) ist standardmäßig gesperrt. Freigabe nur bewusst mit:

```bash
.venv/bin/lexium32u web --enable-control
```

Jede Aktion muss im Browser bestätigt werden. Die Steuerung ist bisher nur mit dem Simulator getestet, nicht am echten Antrieb.
Der Server lauscht nur auf diesem Rechner (127.0.0.1) und nimmt Befehle nur von der eigenen Seite an.

## Funktionen (Kommandozeile)

| Befehl    | Zweck |
|-----------|-------|
| `ports`   | serielle/USB-Ports auflisten, Lexium wird markiert |
| `params`  | bekannte Parameter auflisten (inkl. Prüfstatus) |
| `read`    | einen oder mehrere Parameter lesen |
| `write`   | Parameter schreiben (nur geprüfte, beschreibbare Parameter) |
| `raw`     | Holding-Register direkt lesen (zur Adressprüfung) |
| `status`  | DS402-Zustand und letzten Fehlercode anzeigen |
| `monitor` | Parameter zyklisch lesen, optional als CSV aufzeichnen |
| `web`     | Browser-Oberfläche starten |

## Installation

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## Beispiele

### Über USB-C (LXM32U)

Der LXM32U meldet sich am Mac als virtueller serieller Port (`/dev/cu.usbmodem…`), ohne Treiber.

```bash
.venv/bin/lexium32u ports
.venv/bin/lexium32u status --serial /dev/cu.usbmodem00000000011
.venv/bin/lexium32u read --serial /dev/cu.usbmodem00000000011 _p_act _v_act _UDC_act
.venv/bin/lexium32u monitor --serial /dev/cu.usbmodem00000000011 _v_act _I_act --interval 0.5 --csv log.csv
```

Getestete Einstellungen (Standard): 19200 Baud, 8E1, Unit-ID 1. Änderbar mit `--baud`, `--parity`, `--stopbits`, `--unit`.

### Über Netzwerk (Modbus TCP)

```bash
.venv/bin/lexium32u status --host 192.168.0.10
.venv/bin/lexium32u raw --host 192.168.0.10 6916
```

Weitere Optionen: `--port` (502), `--timeout`, `--low-word-first` (Wortreihenfolge bei 32-bit-Werten).

### 32-bit-Zugriff

Der LXM32U lässt Parameter nur als 32 bit (2 Register, High-Word zuerst) lesen; ein Zugriff mit 1 Register ergibt Modbus-Ausnahme 3.
Das Tool überträgt deshalb jeden Parameter als 2 Register, auch 16-bit-Typen. Mit `--narrow` wird das für andere Geräte abgeschaltet.

## Parameteradressen

Die Einträge in [src/lexium32u_tool/data/parameters.toml](src/lexium32u_tool/data/parameters.toml) sind gegen das Benutzerhandbuch
**Lexium32M Servoantrieb, Dok.-Nr. 0198441113766.14 (07.2022)** geprüft (der LXM32U ist baugleich) und am Prototyp lesend getestet.

- Neue Parameter erst nach Abgleich mit dem Handbuch auf `verified = true` setzen. Schreibzugriffe auf ungeprüfte Parameter verweigert das Tool, außer mit `--allow-unverified`.
- `DCOMcontrol` (Steuerwort) ist trotz korrekter Adresse **bewusst gesperrt**: Es schaltet die Endstufe ein, und Schreiben über USB ist am Prototyp noch nicht getestet.

`status` zeigt zum letzten Fehlercode eine Kurzbeschreibung, sofern er in [data/errors.toml](src/lexium32u_tool/data/errors.toml) steht. Die vollständige Liste steht im Handbuch (Kapitel Fehlerbehebung).

Eine eigene Liste lässt sich mit `--params-file meine_parameter.toml` laden.

## Struktur

```
src/lexium32u_tool/
  cli.py          Kommandozeile
  connection.py   Modbus-Client TCP/RTU (pymodbus)
  parameters.py   Parameterdefinitionen, Register ↔ Wert
  ds402.py        Auswertung des DS402-Statusworts
  errors.py       Fehlercodes nachschlagen
  service.py      Hintergrunddienst der Oberfläche (Abfrage, Aufzeichnung, Steuerung)
  web.py          lokaler Webserver + JSON-API
  simulator.py    simulierter Antrieb für Tests
  static/index.html  Browser-Oberfläche
  data/parameters.toml, data/errors.toml
tests/            pytest (läuft ohne Hardware, mit Fake-Backend)
```

## Tests

```bash
.venv/bin/pytest
```
