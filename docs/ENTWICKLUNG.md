# Entwicklerdokumentation – Lexium 32U Tool

Diese Dokumentation erklärt, wie das Tool aufgebaut ist und wie man es sicher erweitert.
Sie richtet sich an das Entwicklungsteam. Bedienung und Installation stehen in der [README](../README.md).

Stand: Version 0.1.0, Dezember 2026.

---

## Inhalt

1. [Überblick](#1-überblick)
2. [Schnellstart für Entwickler](#2-schnellstart-für-entwickler)
3. [Architektur](#3-architektur)
4. [Projektstruktur](#4-projektstruktur)
5. [Die Module im Einzelnen](#5-die-module-im-einzelnen)
6. [Abläufe](#6-abläufe)
7. [Besonderheiten des LXM32U](#7-besonderheiten-des-lxm32u)
8. [Sicherheitskonzept](#8-sicherheitskonzept)
9. [Parameter- und Fehlerdaten](#9-parameter--und-fehlerdaten)
10. [Typische Änderungen – Schritt für Schritt](#10-typische-änderungen--schritt-für-schritt)
11. [Tests](#11-tests)
12. [Konventionen](#12-konventionen)
13. [Bekannte Grenzen und offene Punkte](#13-bekannte-grenzen-und-offene-punkte)

---

## 1. Überblick

Das Tool spricht mit Lexium-32-Servoantrieben (getestet am LXM32U-Prototyp) über **Modbus RTU** (USB-C, virtueller serieller Port) oder **Modbus TCP**. Es gibt drei Oberflächen, die alle denselben Kern nutzen:

| Oberfläche | Start | Zweck |
|---|---|---|
| Kommandozeile | `lexium32u status --serial …` | Lesen, Schreiben, Mitschreiben, Skripte |
| Browser-Oberfläche | `lexium32u web [--enable-control]` | Inbetriebnahme im Aufbau von Lexium CT |
| Mac-App | `dist/Lexium 32U.app` | dieselbe Browser-Oberfläche im eigenen Fenster |

Technik: **Python ≥ 3.11**, einzige Laufzeit-Abhängigkeit ist **pymodbus** (mit pyserial). Der Webserver ist die Standardbibliothek (`http.server`), die Oberfläche eine einzelne HTML-Datei mit reinem JavaScript ohne Framework und ohne Build-Schritt. Die Mac-App ist ein kleines Swift-Programm (AppKit + WebKit).

---

## 2. Schnellstart für Entwickler

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"     # editierbar: Code-Änderungen wirken sofort
.venv/bin/pytest -q                    # alle Tests (ca. 15 s, kein Antrieb nötig)
```

Oberfläche mit Simulator ausprobieren, ohne Hardware:

```bash
.venv/bin/lexium32u web --enable-control
```

Im Browser auf „Verbinden“ → Reiter „Simulator“. Der Simulator startet wie der echte Prototyp im Zustand *Fault* mit Fehler 1301.

Arbeitsablauf bei Änderungen:

- **HTML/JavaScript** (`static/index.html`): Seite im Browser neu laden genügt. Der Server liest die Datei bei jedem Aufruf neu.
- **Python**: Server neu starten (Strg+C, dann neu starten).
- **Mac-App**: Sie startet den Server aus dem Projektordner, also genügt ein Neustart der App (⌘Q). Neu bauen (`tools/build_mac_app.sh`) nur nach Änderungen an `macapp/`.

---

## 3. Architektur

```mermaid
flowchart TB
    subgraph UI["Oberflächen"]
        B["Browser<br/>static/index.html"]
        A["Mac-App<br/>macapp/LexiumApp.swift<br/>(WKWebView)"]
        C["Kommandozeile<br/>cli.py"]
    end
    W["web.py<br/>HTTP-Server + JSON-API<br/>nur 127.0.0.1"]
    S["service.py – DriveService<br/>Verbindung, Abfrage-Thread, Steuerung,<br/>Betriebsarten, Wächter, Aufzeichnung"]
    L["connection.py – LexiumClient<br/>Parameter ⇄ Register, Fehlertexte"]
    P["parameters.py<br/>Parameter-Modell + Datenbank"]
    D["ds402.py / errors.py<br/>Statuswort, Fehlercodes"]
    M["pymodbus<br/>RTU (USB) / TCP"]
    SIM["simulator.py<br/>SimulatedDrive"]
    DRV["Lexium 32U"]

    B -- "fetch /api/…" --> W
    A -- "startet Server, zeigt Seite" --> W
    W --> S
    C --> L
    S --> L
    S --> D
    L --> P
    L --> M --> DRV
    L -. "Tests / Vorführung" .-> SIM
```

**Grundidee:** Alles, was den Antrieb betrifft, läuft durch `LexiumClient`. Er kennt nur Parameter (Name, Adresse, Datentyp, Skalierung) und Register. Darüber sitzt der `DriveService`, der den Zustand hält und alle Regeln durchsetzt: Steuerung gesperrt oder frei, geschützte Parameter, Wächter. Die Oberfläche ist „dumm“: Sie fragt alle 0,5 s den Zustand ab (`/api/state`) und zeichnet ihn neu.

`LexiumClient` arbeitet gegen ein *Backend* mit zwei Methoden (`read_holding_registers`, `write_registers`). Das ist im echten Betrieb ein pymodbus-Client, in Tests und im Simulator-Modus ein `SimulatedDrive`. Deshalb lassen sich alle Funktionen ohne Hardware testen.

---

## 4. Projektstruktur

```
Lexium 32U Tool/
├── pyproject.toml              Paketdefinition, Abhängigkeiten, Befehl "lexium32u"
├── README.md                   Bedienung und Installation
├── docs/ENTWICKLUNG.md         diese Datei
├── src/lexium32u_tool/
│   ├── __init__.py             Versionsnummer
│   ├── __main__.py             ermöglicht "python -m lexium32u_tool"
│   ├── cli.py                  Kommandozeile (argparse), Befehle params/ports/read/write/raw/status/monitor/web
│   ├── connection.py           LexiumClient: Modbus-Zugriff, Port-Erkennung
│   ├── parameters.py           Parameter-Datenklasse, Kodierung, Laden der Datenbank
│   ├── ds402.py                Statuswort → Betriebszustand (CiA 402)
│   ├── errors.py               Fehlercode → Klartext
│   ├── service.py              DriveService: der Kern der Browser-Oberfläche
│   ├── web.py                  HTTP-Server und JSON-API
│   ├── simulator.py            simulierter Antrieb
│   ├── data/
│   │   ├── lxm32_parameters.json   725 Parameter, aus dem Handbuch erzeugt (nicht von Hand ändern)
│   │   ├── lxm32_errors.json       607 Fehlercodes, aus dem Handbuch erzeugt
│   │   ├── parameters.toml         von Hand gepflegte Ergänzungen/Überschreibungen
│   │   └── errors.toml             von Hand gepflegte Fehlertexte
│   └── static/index.html       komplette Oberfläche (HTML + CSS + JavaScript)
├── macapp/
│   ├── LexiumApp.swift         Mac-App (Fenster, Menü, Dialoge, Downloads, Serverstart)
│   └── make_icon.swift         zeichnet das App-Symbol
├── tools/
│   ├── build_mac_app.sh        baut dist/Lexium 32U.app
│   ├── extract_lxm32_params.py erzeugt lxm32_parameters.json aus dem Handbuch-Text
│   └── extract_lxm32_errors.py erzeugt lxm32_errors.json aus dem Handbuch-Text
├── tests/
│   ├── test_core.py            Parameter, Kodierung, Client, Statuswort, Fehlertexte
│   └── test_web.py             Simulator, Service, Betriebsarten, HTTP-Sicherheit
└── .claude/launch.json         Startkonfigurationen für die Vorschau in Claude Code
```

---

## 5. Die Module im Einzelnen

### 5.1 `parameters.py` – Parameter-Modell

`Parameter` ist eine unveränderliche Datenklasse: `name`, `address` (Modbus-Register, dezimal), `type` (`int8` … `uint32`), `scale`, `unit`, `access` (`"r"`/`"rw"`), `verified`, `display` (`"dec"`/`"hex"`), dazu aus dem Handbuch `short`, `group`, `min`, `max`, `default`, `persistent` und `options` (Auswahlwerte).

| Methode | Aufgabe |
|---|---|
| `wire_count(wide)` | Anzahl Register auf der Leitung (beim LXM32U immer 2, siehe [Kapitel 7](#7-besonderheiten-des-lxm32u)) |
| `decode(registers)` | Register → skalierter Wert (Vorzeichen, Skalierung; ganze Zahl bei Skalierung 1) |
| `encode(value)` | Wert → Register, **mit Bereichsprüfung** gegen `min`/`max` (wirft `ValueError`) |
| `option_name(value)` | Auswahlwert → Name, z. B. `-1` → `Jog` |

`load_parameters()` lädt zuerst `lxm32_parameters.json` (alle als `verified = True`, weil aus dem Handbuch) und überschreibt bzw. ergänzt dann mit `parameters.toml`. Ergebnis: ein Dictionary `name → Parameter`.

### 5.2 `connection.py` – `LexiumClient`

- `LexiumClient.rtu(port, baudrate=19200, parity="E", …)` und `LexiumClient.tcp(host, …)` erzeugen den Client.
- `read(param)` / `write(param, value, allow_unverified=False)` arbeiten mit Parametern. `write` verweigert schreibgeschützte und ungeprüfte (`verified = false`) Parameter.
- `read_registers` / `write_registers` für Rohzugriffe.
- Alle Fehler kommen als `LexiumError` mit deutschem Text, z. B. „Keine Antwort von …“ oder „Modbus-Ausnahme 3 (ungültiger Wert/Registeranzahl)“.
- `_unit_keyword` erkennt, ob die installierte pymodbus-Version `device_id`, `slave` oder `unit` als Argumentnamen erwartet.
- `is_lexium_port(port)` erkennt den Antrieb an der USB-Kennung `1CBE:0002` oder am Namen. `is_system_port(port)` blendet Bluetooth- und Debug-Ports von macOS aus.

### 5.3 `ds402.py` und `errors.py`

- `StatusWord(raw)` liefert `state` (z. B. „Operation enabled“), `active_bits`, `fault`, `warning`. Bits 0–6 nach CiA 402, Bits 7–15 mit den Lexium-Bedeutungen (u. a. Bit 13 `x_err`, Bit 14 `x_end`, Bit 15 `ref_ok`).
- `describe(code)` liefert den Fehlertext mit Fehlerklasse und der Angabe, wie zurückgesetzt wird („Fault Reset“ oder „Aus- und Einschalten nötig“). Quelle ist `lxm32_errors.json`, Einträge in `errors.toml` haben Vorrang.

### 5.4 `service.py` – `DriveService` (Kern der Oberfläche)

Der Service hält **eine** Verbindung und wird von allen HTTP-Anfragen gleichzeitig benutzt.

**Nebenläufigkeit**

- Ein `threading.RLock` (`self._lock`) schützt jeden Zugriff auf den Antrieb. Ein serieller Port verträgt nur eine Anfrage gleichzeitig. **Jeder neue Zugriff auf `self._client` gehört in `with self._lock:`.**
- Threads:

| Thread | Aufgabe |
|---|---|
| `lexium-poll` | ruft alle `poll_interval` s (Standard 0,5) `poll_once()` auf |
| `lexium-jog` | Jog-Wächter: stoppt den Tippbetrieb, wenn 0,4 s kein Jog-Befehl kam |
| `lexium-motion` | Bewegungswächter: hält an, wenn die Oberfläche 1,5 s nicht abgefragt hat |

**Zyklische Abfrage** – `poll_once()` liest Statuswort, letzten Fehler, Zugriffsinfo, die Istwerte (`LIVE_PARAMS`), Zusatzwerte (`STATUS_EXTRA`: E/A, aktive Betriebsart) und die Monitor-Parameter (`watch`). Das Ergebnis landet in `self._snapshot` und im Verlauf (`_history`, 240 Punkte). `state()` macht daraus das JSON für die Oberfläche.

`_try_read()` liest optionale Parameter. Antwortet der Antrieb mit einer Modbus-Ausnahme, merkt er sich den Parameter als „nicht unterstützt“ und fragt ihn nicht erneut ab.

**Öffentliche Methoden (Auswahl)**

| Bereich | Methoden |
|---|---|
| Verbindung | `connect(cfg)`, `disconnect()` (stoppt Jog, gibt exklusiven Zugriff frei), `state()` |
| Parameter | `param_list()`, `read()`, `read_many()`, `write()` (mit Bereichsprüfung), `set_watch()` |
| Diagnose | `device_info()`, `error_memory()` |
| Steuerung | `control(action)` mit `fault_reset`/`enable`/`disable`/`quick_stop`, `set_exclusive(on)`, `save_eeprom()` |
| Tippbetrieb | `jog(direction, fast)`, Richtung `0` stoppt |
| Betriebsarten | `mode_info()`, `motion(mode, values)` mit `pp`/`pv`/`hm`, `stop_motion()`, `touch()` |
| Aufzeichnung | `start_recording()`, `stop_recording()`, `recording_csv()` |

**Wichtige Konstanten** (oben in der Datei): `_CONTROL_SEQUENCES` (Steuerwort-Folgen), `_PROTECTED` (Parameter, die nur über eigene Funktionen geschrieben werden), `MOTION_MODES`, die Steuerwort-Bits `_CW_*`, `JOG_TIMEOUT`, `MOTION_TIMEOUT`.

### 5.5 `web.py` – HTTP-Server und API

`create_server(service, port)` erzeugt einen `ThreadingHTTPServer` auf **127.0.0.1**. `serve()` startet ihn und behandelt Strg+C und SIGTERM gleich: Verbindung trennen, exklusiven Zugriff freigeben.

**GET**

| Pfad | Antwort |
|---|---|
| `/` | `static/index.html` |
| `/api/state` | Gesamtzustand (zählt zugleich als Lebenszeichen für den Bewegungswächter) |
| `/api/ports` | serielle Ports ohne Systemports, Lexium markiert |
| `/api/params` | alle Parameter mit Metadaten und `writable` |
| `/api/modes` | Betriebsarten, Homing-Methoden, Einheiten |
| `/api/device_info` | Firmware und Geräteparameter |
| `/api/record.csv` | Aufzeichnung als CSV-Download |

**POST** – nur mit Header `X-Lexium: 1`, Body JSON. Die meisten Endpunkte antworten mit dem neuen Zustand.

| Pfad | Body | Hinweis |
|---|---|---|
| `/api/connect` | `{serial, baud, parity, unit}` / `{host, port}` / `{simulate: true}` | |
| `/api/disconnect` | `{}` | |
| `/api/read`, `/api/read_many` | `{name}` / `{names: […]}` | |
| `/api/write` | `{name, value}` | Steuerung muss frei sein |
| `/api/watch` | `{names: […]}` | max. 12 |
| `/api/error_memory` | `{}` | setzt nur den Lesezeiger zurück |
| `/api/control` | `{action}` | Steuerung |
| `/api/exclusive` | `{on: true/false}` | Steuerung |
| `/api/eeprom` | `{}` | Steuerung |
| `/api/jog` | `{direction: -1/0/1, fast}` | alle 0,1 s wiederholen |
| `/api/motion` | `{mode: "pp"/"pv"/"hm", …}` | siehe 6.3 |
| `/api/motion/stop` | `{}` | |
| `/api/record/start`, `/api/record/stop` | `{}` | |

Fehler kommen als HTTP 400 mit `{"error": "Text"}` zurück. Die Oberfläche zeigt den Text als rote Meldung.

### 5.6 `simulator.py` – `SimulatedDrive`

Bildet das am Prototyp beobachtete Verhalten nach:

- antwortet nur auf Zugriffe mit 2 Registern (sonst Ausnahme 3);
- startet in *Fault* mit Fehler 1301;
- Endstufe einschalten nur mit exklusivem Zugriff;
- Fehlerspeicher mit Lesezeiger;
- Jog, Profile Position (absolut/relativ), Profile Velocity, Homing inklusive Maßsetzen;
- Halt-Bit und Statusbits 10, 12, 14, 15.

Alle anderen Parameter haben die Werkseinstellungen aus der Datenbank. Positionen laufen mit 16384 usr_p je Umdrehung (`POS_PER_V`).

Wer eine Funktion für den echten Antrieb baut, sollte den Simulator **mit erweitern**. Nur so bleiben Tests und Vorführung aussagekräftig.

### 5.7 `cli.py` – Kommandozeile

`_build_parser()` definiert die Befehle, `COMMANDS` ordnet sie den Funktionen `cmd_*` zu. Gemeinsame Verbindungsoptionen stehen im Parent-Parser `conn`. Der Befehl `web` erzeugt einen `DriveService` und ruft `web.serve()` auf.

### 5.8 `static/index.html` – Oberfläche

Eine Datei in drei Teilen:

1. **CSS**: Farben ausschließlich über CSS-Variablen in `:root` (hell) und `html[data-theme="dark"]` (dunkel). **Neue Farben immer als Variable anlegen, nie fest eintragen**, sonst fehlt die dunkle Variante.
2. **HTML**:
   - Kopfzeile mit Hell/Dunkel-Schalter
   - Werkzeugleiste (`.tb[data-view]` wechselt die Ansicht, `.tb[data-act]` löst eine Aktion aus)
   - Ansichten als `<section class="view" id="v-…">`
   - Steuerleiste unten (`footer.controlbar`)
   - Verbindungsdialog
3. **JavaScript**, gegliedert durch Kommentare `// --- … ---`:

| Abschnitt | Inhalt |
|---|---|
| Hilfen | `api(path, body)` (fetch mit `X-Lexium`-Header), `run()` (Fehler → rote Meldung), `toast()`, `fmt()` |
| Ansichten | `show(view)` blendet Ansichten um und lädt bei Bedarf Daten |
| Hell / Dunkel | `applyTheme()`, gespeichert in `localStorage` (`lexium-theme`) |
| Verbindung | Portliste (alle 2 s neu, solange der Dialog offen ist), Verbinden |
| Werkzeugleiste | Parameterdatei öffnen/speichern (JSON), EEPROM |
| Parameterfenster | Baum (`renderTree`), Tabelle (`renderTable`), Laden in 20er-Blöcken, Senden |
| Betriebsarten | `renderParamEditor` (Felder mit „Übernehmen“ aus `data-params`), Reiter, `startMotion`, Jog |
| E/A, Geräteinfo, Fehlerspeicher, Monitor, Aufzeichnung | je eine Render-Funktion |
| Steuerleiste | Exklusiv, Enable, STOP, Fault Reset |
| Darstellung | `render(s)`: **eine** Funktion setzt aus dem Zustand alle Anzeigen |
| `tick()` | fragt `/api/state` ab: alle 0,5 s, wenn verbunden, sonst alle 1,5 s |

Globale Variablen: `S` (letzter Zustand), `P`/`PBY` (Parameterliste / nach Name), `values` (gelesene Werte), `edits` (geänderte, noch nicht gesendete Werte), `view` (aktuelle Ansicht).

### 5.9 `macapp/` – Mac-App

`LexiumApp.swift` (ein `AppDelegate`):

- **Start**: Projektordner aus der `Info.plist` (`LexiumProjectDir`) lesen, freien Port suchen (8032 bevorzugt), `.venv/bin/lexium32u web --no-browser --port N --enable-control` starten, warten bis `/api/state` antwortet, dann die Seite laden. Server-Ausgaben gehen nach `~/Library/Logs/Lexium32U.log`.
- **WKWebView** zeigt von sich aus keine JavaScript-Dialoge und lädt nichts herunter. Deshalb implementiert die App `confirm`/`alert` als NSAlert, Datei öffnen als NSOpenPanel und Downloads (Blob-Links und `Content-Disposition: attachment`) über `WKDownloadDelegate` mit NSSavePanel.
- **Beenden**: `applicationShouldTerminate` schickt dem Server SIGINT, wartet bis 5 s und antwortet dann. SIGTERM an die App läuft über eine `DispatchSource` und `perform(…afterDelay: 0)`. Direkt aus dem Dispatch-Handler würde `terminate` sich selbst blockieren.

`tools/build_mac_app.sh` übersetzt mit `swiftc`, zeichnet das Symbol, schreibt die `Info.plist` und signiert ad hoc.

---

## 6. Abläufe

### 6.1 Zustandsabfrage

```mermaid
sequenceDiagram
    participant UI as Oberfläche (tick)
    participant W as web.py
    participant S as DriveService
    participant T as Poll-Thread
    participant D as Antrieb
    loop alle 0,5 s
        T->>S: poll_once()
        S->>D: Statuswort, Fehler, Istwerte, E/A, Monitor
        D-->>S: Werte
        S->>S: _snapshot, _history, Bewegung fertig?
    end
    loop alle 0,5 s
        UI->>W: GET /api/state
        W->>S: touch() + state()
        S-->>UI: JSON
        UI->>UI: render(S)
    end
```

Abfrage und Anzeige laufen unabhängig voneinander. `state()` liest nur den letzten Schnappschuss und greift nicht auf den Antrieb zu.

### 6.2 Parameter schreiben

`Oberfläche → POST /api/write → DriveService.write()`:

1. Steuerung frei? Sonst Fehler „Parameter schreiben ist gesperrt“.
2. Parameter in `_PROTECTED`? Dann Fehler. Diese Parameter laufen nur über eigene Funktionen.
3. `encode()` prüft den Wertebereich, bevor etwas gesendet wird.
4. `LexiumClient.write()` verweigert schreibgeschützte und ungeprüfte Parameter.
5. Zurücklesen; die Oberfläche zeigt den tatsächlich gespeicherten Wert.

Geschriebene Werte liegen im RAM des Antriebs. Dauerhaft werden sie erst mit „EEPROM“ (`PAReeprSave = 1`, fertig wenn er wieder 0 liest).

### 6.3 Betriebsart starten (`motion`)

1. Prüfen: Steuerung frei, Endstufe in „Operation enabled“; laufenden Jog stoppen.
2. Wenn eine andere Betriebsart aktiv ist: Motor muss stehen (`|_v_act| ≤ 5`), dann `DCOMopmode` schreiben und warten, bis `_DCOMopmd_act` sie meldet.
3. Je Betriebsart:

| Betriebsart | Ablauf |
|---|---|
| `pp` Profile Position | `PPv_target`, `PPp_target` schreiben → Steuerwort `0x002F` (+`0x0040` relativ) → mit Bit 4 (`0x003F`) → warten auf Statusbit 12 (Quittung) → Bit 4 wieder weg |
| `pv` Profile Velocity | Steuerwort `0x000F` (Halt aus) → `PVv_target` schreiben, wirkt sofort |
| `hm` Homing | `HMmethod` (bei 35 `HMp_setP`, sonst optional `HMv`/`HMv_out`) → `0x000F` → `0x001F` (Bit 4 bleibt gesetzt, solange die Referenzfahrt läuft) |

4. `self._motion` setzen und den Bewegungswächter starten. `poll_once()` erkennt das Ende (PP: Statusbit 10, Homing: Bit 12 oder 13) und setzt `_motion` zurück.
5. `stop_motion()`: bei Profile Velocity `PVv_target = 0`, sonst Halt (Bit 8, `0x010F`).

> **Achtung:** Die Bits 4–6 und 8 des Steuerworts beschreibt das Benutzerhandbuch nur als „betriebsartspezifisch“. Die Belegung folgt dem Antriebsprofil CiA 402 (DriveCom). Am echten Antrieb ist das noch nicht getestet, siehe [Kapitel 13](#13-bekannte-grenzen-und-offene-punkte).

---

## 7. Besonderheiten des LXM32U

Diese Punkte sind am Prototyp ermittelt oder stammen aus dem Handbuch **LXM32M, Dok.-Nr. 0198441113766.14** (der LXM32U ist laut Hersteller baugleich).

| Thema | Verhalten | Wo im Code |
|---|---|---|
| Schnittstelle | USB-C meldet sich als CDC-Port (`/dev/cu.usbmodem…`, Windows `COMn`), USB-Kennung `1CBE:0002` | `connection.is_lexium_port` |
| Kommunikation | Modbus RTU 19200 Baud, 8E1, Unit-ID 1 | `LexiumClient.rtu` |
| **Registerbreite** | **Jeder Parameter wird mit 2 Registern gelesen/geschrieben, High-Word zuerst – auch 16-bit-Typen.** Ein Zugriff mit 1 Register ergibt Modbus-Ausnahme 3. *Steht nicht im Handbuch.* | `wide_access=True`, `Parameter.wire_count` |
| Exklusiver Zugriff | Über USB lässt sich die Endstufe nur einschalten, wenn `AccessExcl = 1` ist | `set_exclusive`, `control` (Hinweis im Fehlertext) |
| Zugriffsinfo | `_AccessInfo`: High-Byte = Kanal, Low-Byte = exklusiv | `_access_text` |
| Zustandsmaschine | `DCOMcontrol` (6914) / `_DCOMstatus` (6916) nach CiA 402 | `_CONTROL_SEQUENCES`, `ds402.py` |
| Fehlerspeicher | `ERR_reset = 1` setzt den Lesezeiger; jeder Lesezugriff auf `_ERR_number` lädt den nächsten Eintrag | `error_memory` |
| EEPROM | `PAReeprSave = 1`, fertig wenn wieder 0 | `save_eeprom` |
| Firmware | `_prgNoDEV` 91200 → „PR0912.00“, dazu `_prgVerDEV`/`_prgRevDEV` | `firmware_text` |
| USB-C-Buchse | Prototyp erkennt das Kabel nur in einer Steckrichtung (Aufkleber am Gerät) | Hinweistext im Verbindungsdialog |

---

## 8. Sicherheitskonzept

Das Tool kann einen Motor bestromen und bewegen. Deshalb gibt es mehrere voneinander unabhängige Schutzschichten. **Bei Änderungen keine davon umgehen.**

| Schicht | Umsetzung |
|---|---|
| Steuerung standardmäßig gesperrt | Ohne `--enable-control` verweigert `_require_control()` alles, was den Antrieb verändert. Lesen geht immer. |
| Nur lokal erreichbar | Server bindet nur an `127.0.0.1`; `Host`-Header muss lokal sein (Schutz vor DNS-Rebinding). |
| Keine fremden Seiten | POST nur mit Header `X-Lexium: 1`. Fremde Webseiten können ihn wegen CORS nicht setzen. |
| Bestätigung | Endstufe, exklusiver Zugriff, Fault Reset, Senden, EEPROM und jede Bewegung fragen vorher nach. |
| Geschützte Parameter | `_PROTECTED` (Steuerwort, Betriebsart, Zielwerte, Zugriff, EEPROM …) nur über eigene Funktionen schreibbar. |
| Geprüfte Adressen | `verified = false` → `LexiumClient.write` verweigert (außer mit `allow_unverified`, nur intern). |
| Wertebereich | `encode()` prüft `min`/`max` aus dem Handbuch, bevor gesendet wird. |
| Jog-Wächter | Ohne Wiederholung des Jog-Befehls für 0,4 s → Stopp. |
| Bewegungswächter | Ohne Abfrage der Oberfläche für 1,5 s → Halt bzw. Drehzahl 0. |
| Aufräumen | Trennen, Strg+C, SIGTERM, Beenden der App: Jog aus, exklusiven Zugriff freigeben. |

STO und die Hardware-Eingänge des Antriebs wirken unabhängig davon weiter. Das Tool ersetzt keine Sicherheitsfunktion der Maschine.

---

## 9. Parameter- und Fehlerdaten

**Woher die Daten kommen:**

- `data/lxm32_parameters.json` und `data/lxm32_errors.json` werden aus dem Text des Handbuchs erzeugt. Sie sollen **nicht von Hand geändert** werden, weil sie sonst beim nächsten Erzeugen überschrieben werden.
- Korrekturen und eigene Parameter kommen nach `data/parameters.toml` bzw. `data/errors.toml`. Diese haben Vorrang.

**Neu erzeugen** (z. B. bei einer neuen Handbuch-Version):

```bash
# 1. Handbuch als Text mit Seitentrennern "=== SEITE n ===" (z. B. mit pypdf) nach manual.txt
# 2. Daten erzeugen
python3 tools/extract_lxm32_params.py manual.txt src/lexium32u_tool/data/lxm32_parameters.json
python3 tools/extract_lxm32_errors.py manual.txt src/lexium32u_tool/data/lxm32_errors.json
# 3. Prüfen
.venv/bin/pytest -q
git diff --stat
```

Der Parameter-Extraktor sucht das Kapitel „Liste der Parameter sortiert nach Parametername“ und zerlegt die Einträge: Name, Beschreibung, Einheit, Min/Werk/Max, Typ, R/W, persistent, Modbus-Adresse, Auswahlwerte. Die Skalierung ergibt sich aus „In Schritten von …“ oder den Nachkommastellen. Die Gruppe für den Parameterbaum ergibt sich aus dem Namenspräfix (Liste `GROUPS`). Ändert sich das PDF-Layout, sind `clean_lines()` und `_entry()` die Stellen zum Anpassen.

---

## 10. Typische Änderungen – Schritt für Schritt

### 10.1 Einen Parameter korrigieren oder ergänzen

In `src/lexium32u_tool/data/parameters.toml`:

```toml
[parameters.MeinParameter]
address = 1234          # Modbus-Adresse laut Handbuch
type = "int32"
scale = 0.01
unit = "A"
access = "rw"
verified = true         # erst nach Abgleich mit dem Handbuch!
description = "Kurzbeschreibung"
```

Gleichnamige Einträge überschreiben die Datenbank. Danach erscheint der Parameter automatisch in der Parameterliste und im Monitor.

### 10.2 Einen Istwert dauerhaft anzeigen oder aufzeichnen

- In der Übersicht als Kachel: `KPI` in `index.html` ergänzen und den Namen in `LIVE_PARAMS` (`service.py`) aufnehmen. Er wird dann auch aufgezeichnet.
- Nur mitlesen ohne Kachel: `STATUS_EXTRA` in `service.py`.

### 10.3 Einen neuen API-Endpunkt

1. Methode im `DriveService` schreiben: Antrieb nur unter `self._lock`; `self._require_control("…")`, wenn sie etwas verändert; Fehler als `LexiumError`.
2. In `web.py` in `do_GET` bzw. `do_POST` einen Zweig ergänzen.
3. Test in `tests/test_web.py`, mit dem Simulator.
4. In der Oberfläche aufrufen: `const r = await run(() => api("/api/…", {…}), "Erfolgsmeldung"); if (r) render(r);`

### 10.4 Eine neue Ansicht in der Oberfläche

1. Knopf in der Werkzeugleiste: `<button class="tb" data-view="neu">…</button>`
2. Ansicht: `<section class="view" id="v-neu" hidden>…</section>`
3. Daten laden beim Öffnen: in `show(v)` eine Zeile `if (v === "neu") …` ergänzen.
4. Laufend aktualisieren: am Ende von `render(s)` `if (view === "neu") …` ergänzen.

### 10.5 Eine neue Betriebsart

1. `MOTION_MODES` und `_MODE_TEXT` in `service.py` ergänzen (Wert von `DCOMopmode` laut Handbuch).
2. In `_start_motion()` den Ablauf ergänzen, in `_halt_motion()` das Anhalten, in `_check_motion_done()` das Ende.
3. Neue Zielwert-Parameter in `_PROTECTED` aufnehmen.
4. Den Simulator in `_advance()` und `_control()` erweitern.
5. Oberfläche: Reiter in `#modeTabs` mit `data-tab`, Panel `id="mt-…" class="mpanel"`, Start-Knopf mit `startMotion()`. Den Knopf in `render()` zu `["ppStart", "pvStart", "hmStart"]` hinzufügen.
6. Tests: Start ohne Steuerung, ohne Endstufe, normaler Ablauf, Wächter.

### 10.6 Farben oder Design ändern

Nur die Variablen in `:root` (hell) und `html[data-theme="dark"]` (dunkel) anpassen. Die Farbwerte stammen aus beobachteten Schneider-Electric-Vorlagen, nicht aus einer offiziellen Brand Guideline. Liegt die offizielle Guideline vor, hat sie Vorrang. Das Logo wird nicht nachgebaut: Eine offizielle Datei als `static/logo.svg` ablegen, dann erscheint sie in der Kopfzeile.

### 10.7 Mac-App ändern

`macapp/LexiumApp.swift` bearbeiten, dann `tools/build_mac_app.sh`. Die gebaute App liegt in `dist/` (nicht in Git). Die App verweist fest auf den Projektordner. Wird er verschoben, muss sie neu gebaut werden.

---

## 11. Tests

```bash
.venv/bin/pytest -q                 # alle
.venv/bin/pytest -q -k motion       # nur passende
```

58 Tests, alle ohne Hardware:

- `test_core.py`: Parameter-Kodierung (Vorzeichen, Wortreihenfolge, Skalierung, Bereich, 2-Register-Zugriff), Laden der Parameter, `LexiumClient` mit Fake-Backend (Schreibregeln, Zeitüberschreitung, Modbus-Ausnahmen), Statuswort und Lexium-Statusbits, Fehlertexte. Die Kommandozeile hat noch keine eigenen Tests.
- `test_web.py`:
  - Simulator-Verhalten wie am Prototyp
  - Service: Zustand, Steuerung, exklusiver Zugriff, Schreibregeln, Fehlerspeicher, EEPROM
  - Jog mit Wächter, Betriebsarten mit Wächter
  - Port-Erkennung
  - HTTP: Sicherheitsregeln, Sperre ohne `--enable-control`

Hilfen in `test_web.py`: `_service(control=…)` (Service mit Simulator), `_enabled_service()` (Fault Reset, exklusiv, Endstufe ein), `_wait_for(check, svc=svc)`. Mit `svc=svc` meldet sich die „Oberfläche“ laufend, sonst greift nach 1,5 s der Bewegungswächter. Der Fixture `server` startet einen echten HTTP-Server auf einem freien Port.

**Regel:** Jede neue Funktion, die den Antrieb verändert, braucht mindestens einen Test „gesperrt ohne Steuerung“ und einen Test für den normalen Ablauf im Simulator.

---

## 12. Konventionen

- **Sprache:** Oberfläche, Fehlermeldungen und Kommentare auf Deutsch; Bezeichner im Code englisch bzw. wie im Handbuch (`PPp_target`).
- **Fehler:** Für den Anwender bestimmte Fehler immer als `LexiumError` mit verständlichem Text, der möglichst die Lösung nennt („Zuerst exklusiven Zugriff holen …“).
- **Quellen:** Adressen und Bedeutungen mit Quelle kommentieren: Handbuch oder „am Gerät ermittelt“. Annahmen als solche kennzeichnen.
- **Keine neuen Abhängigkeiten** ohne guten Grund. Das Tool soll offline und ohne Build-Schritt laufen.
- **Commits:** kurze deutsche Betreffzeile, darunter Stichpunkte.

---

## 13. Bekannte Grenzen und offene Punkte

| Punkt | Stand |
|---|---|
| Am Antrieb getestet | Lesen, Status, Fehler, exklusiver Zugriff, Endstufe ein/aus |
| Nur im Simulator getestet | Jog, Parameter senden, EEPROM, Profile Position, Profile Velocity, Homing |
| Steuerwort-Bits 4–6, 8 | Annahme nach CiA 402; Handbuch nennt sie nur „betriebsartspezifisch“ → am Antrieb vorsichtig prüfen |
| Profile Torque | bewusst nicht eingebaut (Motor kann ohne Last hochdrehen) |
| Windows | Code vorbereitet (Port-Erkennung, Meldungen), aber nicht getestet |
| Mac-App | an den Projektordner gebunden; Weitergabe an andere Macs erfordert eine eigenständige Version (z. B. PyInstaller) und für Gatekeeper eine Notarisierung |
| Schrift dunkle Variante | Poppins, fällt ohne Installation auf Arial zurück |
| Logo | nur Platzhalter-Schriftzug, offizielle Datei fehlt |
| USB-C am Prototyp | nur eine Steckrichtung funktioniert (Hardware: CC-Widerstände/D±-Paare bzw. Lötstellen der B-Reihe prüfen) |
| Oberfläche in einer Datei | bewusst ohne Build-Schritt; bei deutlichem Wachstum Aufteilung in mehrere JS-Dateien unter `static/` erwägen (`package-data` erfasst `static/*` bereits) |
