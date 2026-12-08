# Lexium 32U Tool

Kommunikations- und Diagnosetool für Schneider Electric **Lexium 32** Servoantriebe über **USB-C (Modbus RTU)** oder **Netzwerk (Modbus TCP)**.

> **Für Entwickler:** Aufbau des Codes, Abläufe, Sicherheitskonzept und Anleitungen für Änderungen stehen in [docs/ENTWICKLUNG.md](docs/ENTWICKLUNG.md).

## Browser-Oberfläche

```bash
.venv/bin/lexium32u web
```

Öffnet `http://127.0.0.1:8032/` im Browser. Aufbau angelehnt an Lexium CT, Farben und Schriften im Schneider-Electric-Design – hell oder dunkel, umschaltbar oben rechts (die Wahl wird gespeichert):

- **Werkzeugleiste:** Parameterdatei öffnen/speichern (JSON), Verbinden/Trennen (USB, Netzwerk, Simulator), Ansichten, EEPROM speichern
- **Übersicht:** Betriebszustand, letzter Fehler im Klartext, Istwerte mit Verlauf, Inbetriebnahme Schritt für Schritt
- **Parameter:** rund 725 Parameter aus dem Handbuch in Gruppen, Suche, Gruppe/alle laden, Änderungen gelb markiert, Bereichsprüfung, Gruppe/alle senden, CSV-Export
- **Betriebsarten:**
  - Jog (Tippbetrieb) mit Halte-Tasten; stoppt beim Loslassen und automatisch nach 0,4 s ohne Lebenszeichen
  - Profile Position: Zielposition absolut oder relativ, Geschwindigkeit
  - Profile Velocity: Drehzahl vorgeben, „Bewegung stoppen“ bremst auf 0
  - Homing: alle 23 Methoden aus dem Handbuch, Methode 35 = Maß setzen ohne Bewegung
  - Wächter: Fragt die Oberfläche 1,5 s lang nicht mehr ab (Fenster geschlossen, Absturz), hält der Antrieb an
  - Start über Bits 4–6 im Steuerwort nach CiA 402 (DriveCom); das Benutzerhandbuch nennt sie nur „betriebsartspezifisch“. Bisher nur im Simulator getestet. Profile Torque ist bewusst nicht eingebaut.
- **Aufzeichnung, Ein-/Ausgänge, Geräteinfo, Fehlerspeicher, Objekt-Monitor**
- **Steuerleiste unten:** exklusiver Zugriff, Betriebszustand, Enable, STOP (Quick Stop), Statusinfos, Kommunikationsfehler

Logo: Die Kopfzeile zeigt eine offizielle Logodatei, wenn sie als `src/lexium32u_tool/static/logo.svg` abgelegt wird; sonst steht dort der Schriftzug „Schneider Electric“. Das Logo wird nicht nachgebaut.

**Steuerung** (Fault Reset, Endstufe ein/aus, Quick Stop, Jog, Parameter schreiben, EEPROM) ist standardmäßig gesperrt. Freigabe nur bewusst mit:

```bash
.venv/bin/lexium32u web --enable-control
```

Kritische Aktionen müssen im Browser bestätigt werden. Endstufe ein/aus ist am Prototyp getestet; Jog, Parameter senden und EEPROM bisher nur mit dem Simulator.
Der Server lauscht nur auf diesem Rechner (127.0.0.1) und nimmt Befehle nur von der eigenen Seite an.

## Mac-App

```bash
tools/build_mac_app.sh
```

Baut `dist/Lexium 32U.app` (Swift/WebKit, braucht nur die Xcode Command Line Tools). Die App
startet den Server dieses Projektordners mit freigegebener Steuerung und zeigt die Oberfläche in
einem eigenen Fenster – ohne Browser und ohne Internet. Ist Port 8032 belegt, nimmt sie einen freien Port.

- Beenden (⌘Q oder Fenster schließen) trennt die Verbindung und gibt den exklusiven Zugriff frei.
- Bestätigungsdialoge, Datei öffnen/speichern und CSV-Download laufen über die macOS-Dialoge.
- Server-Protokoll: Menü Ansicht → Server-Protokoll öffnen (`~/Library/Logs/Lexium32U.log`).
- Die App verweist fest auf diesen Projektordner. Nach dem Verschieben des Ordners neu bauen.
- Das Symbol ist neutral gezeichnet, kein Firmenlogo.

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

### Mac / Linux

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

### Windows 10/11

Python ab 3.11 von python.org installieren (Haken bei „Add python.exe to PATH“). Dann in PowerShell im Projektordner:

```powershell
py -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\lexium32u web --enable-control
```

- Der LXM32U erscheint als virtueller COM-Port („USB Serial Device (COM3)“ o. ä.); Windows bringt den Treiber dafür mit (usbser). Im Verbindungsdialog ist er mit ★ markiert (Erkennung über USB-Kennung 1CBE:0002).
- Kommandozeile: `--serial COM3` statt `/dev/cu.usbmodem…`; `lexium32u ports` listet die Ports.
- Unter Windows bisher **nicht getestet**, weder mit dem Prototyp noch mit dem Simulator.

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
