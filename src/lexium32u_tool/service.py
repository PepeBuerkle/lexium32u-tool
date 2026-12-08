"""Hintergrunddienst für die Weboberfläche: Verbindung, zyklische Abfrage,
Aufzeichnung, Parameter, Diagnose und (gesperrte) Steuerung.

Alle Zugriffe auf den Antrieb laufen über ein Lock, weil der serielle Port
nur eine Anfrage gleichzeitig verträgt.
"""

from __future__ import annotations

import csv
import io
import re
import threading
import time
from collections import deque
from datetime import datetime
from typing import Callable

from lexium32u_tool.connection import LexiumClient, LexiumError
from lexium32u_tool.ds402 import StatusWord
from lexium32u_tool.errors import describe as describe_error
from lexium32u_tool.errors import load_errors
from lexium32u_tool.parameters import Parameter

LIVE_PARAMS = ["_p_act", "_v_act", "_I_act", "_UDC_act"]
# Werden je Zyklus mitgelesen, falls der Antrieb sie kennt
STATUS_EXTRA = ["_IO_DI_act", "_IO_DQ_act", "_DCOMopmd_act"]
MAX_RECORD_ROWS = 200_000
MAX_WATCH = 12
JOG_TIMEOUT = 0.4          # s ohne Lebenszeichen vom Browser → Jog stoppen
MOTION_TIMEOUT = 1.5       # s ohne Abfrage der Oberfläche → laufende Bewegung anhalten

# Betriebsarten, die das Tool starten kann (Werte von DCOMopmode laut Handbuch)
MOTION_MODES = {"pp": 1, "pv": 3, "hm": 6}
_MODE_TEXT = {"pp": "Profile Position", "pv": "Profile Velocity", "hm": "Homing"}
# Steuerwort-Bits 4–6 und 8 sind im Handbuch nur "betriebsartspezifisch"; Belegung nach
# CiA 402 (DriveCom): Bit 4 neuer Sollwert / Homing starten, Bit 5 sofort übernehmen,
# Bit 6 relativ, Bit 8 Halt. Statuswort: Bit 10 Ziel erreicht, Bit 12 betriebsartspezifisch
# (PP: Sollwert quittiert, HM: Homing abgeschlossen), Bit 13 Homing-Fehler, Bit 15 ref_ok.
_CW_ENABLED = 0x000F
_CW_NEW_SETPOINT = 0x0010
_CW_IMMEDIATE = 0x0020
_CW_RELATIVE = 0x0040
_CW_HALT = 0x0100

# DS402-Steuerworte (CiA 402, Bitbelegung laut LXM32M-Handbuch DCOMcontrol)
_CONTROL_SEQUENCES: dict[str, list[int]] = {
    "fault_reset": [0x0000, 0x0080, 0x0000],   # steigende Flanke Bit 7
    "enable": [0x0006, 0x0007, 0x000F],        # Shutdown → Switch on → Enable operation
    "disable": [0x0006],                       # Endstufe aus (Ready to switch on)
    "quick_stop": [0x0002],
}
CONTROL_ACTIONS = tuple(_CONTROL_SEQUENCES)
_EXPECTED_STATE = {
    "fault_reset": None,          # Ergebnis hängt vom Fehler ab
    "enable": "Operation enabled",
    "disable": "Ready to switch on",
    "quick_stop": None,
}
# Parameter, die nur über eigene Funktionen geschrieben werden
_PROTECTED = {"DCOMcontrol", "AccessExcl", "AccessLock", "DEVcmdinterf", "DCOMopmode",
              "JOGactivate", "PAReeprSave", "PARuserReset", "ERR_reset",
              "PPp_target", "PVv_target", "HMp_setP"}
_ERROR_MEMORY_FIELDS = ["_ERR_class", "_ERR_time", "_ERR_qual", "_ERR_enable_cycl", "_ERR_enable_time"]
_DEVICE_INFO = ["_prgNoDEV", "_prgVerDEV", "_prgRevDEV"]


def default_client_factory(cfg: dict) -> LexiumClient:
    if cfg.get("simulate"):
        from lexium32u_tool.simulator import SimulatedDrive

        return LexiumClient(SimulatedDrive(), name="Simulator")
    unit = int(cfg.get("unit", 1))
    if cfg.get("serial"):
        return LexiumClient.rtu(
            cfg["serial"],
            baudrate=int(cfg.get("baud", 19200)),
            parity=cfg.get("parity", "E"),
            stopbits=int(cfg.get("stopbits", 1)),
            unit_id=unit,
        )
    if cfg.get("host"):
        return LexiumClient.tcp(cfg["host"], port=int(cfg.get("port", 502)), unit_id=unit)
    raise LexiumError("Bitte seriellen Port oder IP-Adresse angeben")


def homing_methods(param: Parameter | None) -> list[dict]:
    """Homing-Methoden aus der Handbuch-Beschreibung von HMmethod ("1: LIMN mit Indexpuls ...")."""
    if param is None:
        return []
    text = param.description.split("Abkürzungen")[0]
    found = re.findall(r"(\d+): (.+?)(?= \d+: |$)", text)
    return [{"value": int(v), "text": t.strip()} for v, t in found]


def firmware_text(number: int, version: int, revision: int) -> str:
    """_prgNoDEV 91200 → 'PR0912.00', _prgVerDEV 123 + _prgRevDEV 45 → 'V01.23.45'."""
    return f"PR{number // 100:04d}.{number % 100:02d} V{version // 100:02d}.{version % 100:02d}.{revision:02d}"


class DriveService:
    def __init__(
        self,
        params: dict[str, Parameter],
        *,
        client_factory: Callable[[dict], LexiumClient] = default_client_factory,
        poll_interval: float = 0.5,
        control_enabled: bool = False,
    ) -> None:
        self.params = params
        self.client_factory = client_factory
        self.poll_interval = poll_interval
        self.control_enabled = control_enabled
        self._lock = threading.RLock()
        self._client: LexiumClient | None = None
        self._target = ""
        self._poller: threading.Thread | None = None
        self._stop = threading.Event()
        self._snapshot: dict = {}
        self._comm_error = ""
        self._comm_log: deque = deque(maxlen=50)
        self._history: deque = deque(maxlen=240)
        self._recording = False
        self._record_rows: list[list] = []
        self._record_cols: list[str] = []
        self._record_started = ""
        self._exclusive = False
        self._access_info = None
        self._cmd_interface = None
        self._unsupported: set[str] = set()
        self.watch: list[str] = []
        self._jog_bits = 0
        self._jog_seen = 0.0
        self._jog_thread: threading.Thread | None = None
        self._motion: str | None = None
        self._motion_started = 0.0
        self._client_seen = time.monotonic()
        self._motion_thread: threading.Thread | None = None

    # --- Verbindung --------------------------------------------------------
    def connect(self, cfg: dict) -> None:
        self.disconnect()
        client = self.client_factory(cfg)
        client.connect()
        with self._lock:
            self._client = client
            self._target = client.name
            self._comm_error = ""
            self._history.clear()
            self._unsupported.clear()
            self._cmd_interface = self._try_read(client, "DEVcmdinterf")
        self.poll_once()
        self._stop.clear()
        self._poller = threading.Thread(target=self._poll_loop, daemon=True, name="lexium-poll")
        self._poller.start()

    def disconnect(self) -> None:
        self._stop.set()
        self._jog_bits = 0
        self._motion = None
        if self._poller and self._poller is not threading.current_thread():
            self._poller.join(timeout=3)
        self._poller = None
        with self._lock:
            if self._client:
                for name, value in (("JOGactivate", 0), ("AccessExcl", 0)):
                    if name == "AccessExcl" and not self._exclusive:
                        continue
                    try:
                        self._client.write(self.params[name], value, allow_unverified=True)
                    except (LexiumError, KeyError):
                        pass  # Verbindung schon weg; Antrieb gibt beim Aus-/Einschalten frei
                self._exclusive = False
                self._client.close()
            self._client = None
            self._snapshot = {}
            self._recording = False

    @property
    def connected(self) -> bool:
        return self._client is not None

    def _require(self) -> LexiumClient:
        if self._client is None:
            raise LexiumError("Nicht verbunden")
        return self._client

    def _try_read(self, client: LexiumClient, name: str):
        """Liest einen optionalen Parameter; merkt sich, wenn der Antrieb ihn nicht kennt."""
        if name not in self.params or name in self._unsupported:
            return None
        try:
            return client.read(self.params[name])
        except LexiumError as exc:
            if "Ausnahme" in str(exc):
                self._unsupported.add(name)
                return None
            raise

    def _log(self, text: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        if not self._comm_log or self._comm_log[-1]["text"] != text:
            self._comm_log.append({"time": stamp, "text": text})

    # --- zyklische Abfrage -------------------------------------------------
    def _poll_loop(self) -> None:
        while not self._stop.wait(self.poll_interval):
            self.poll_once()

    def poll_once(self) -> None:
        with self._lock:
            client = self._client
            if client is None:
                return
            try:
                status = int(client.read(self.params["_DCOMstatus"]))
                error = int(client.read(self.params["_LastError"]))
                info = self._try_read(client, "_AccessInfo")
                self._access_info = None if info is None else int(info)
                excl = self._try_read(client, "AccessExcl")
                self._exclusive = bool(excl) if excl is not None else False
                live = {n: client.read(self.params[n]) for n in LIVE_PARAMS if n in self.params}
                extra = {n: self._try_read(client, n) for n in STATUS_EXTRA}
                watch = {n: self._try_read(client, n) for n in self.watch}
            except LexiumError as exc:
                self._comm_error = str(exc)
                self._log(str(exc))
                return
            stamp = datetime.now().isoformat(timespec="milliseconds")
            self._comm_error = ""
            self._check_motion_done(status)
            self._snapshot = {"time": stamp, "status": status, "error": error,
                              "live": live, "extra": extra, "watch": watch}
            self._history.append({"time": stamp, **live, **{k: v for k, v in watch.items()
                                                           if isinstance(v, (int, float))}})
            if self._recording and len(self._record_rows) < MAX_RECORD_ROWS:
                values = {**live, **watch}
                self._record_rows.append([stamp, f"0x{status:04X}", f"{error:04X}",
                                          *(values.get(c, "") for c in self._record_cols)])

    def state(self) -> dict:
        with self._lock:
            snap = dict(self._snapshot)
            result = {
                "connected": self.connected,
                "target": self._target,
                "comm_error": self._comm_error,
                "comm_log": list(self._comm_log),
                "control_enabled": self.control_enabled,
                "recording": self._recording,
                "record_rows": len(self._record_rows),
                "record_started": self._record_started,
                "history": list(self._history),
                "exclusive": self._exclusive,
                "access_info": _access_text(self._access_info),
                "control_mode": {1: "Lokal (E/A)", 2: "Feldbus"}.get(self._cmd_interface, "–"),
                "watch": list(self.watch),
                "jogging": self._jog_bits,
                "motion": self._motion,
            }
        if snap:
            sw = StatusWord(snap["status"])
            info = load_errors().get(snap["error"])
            extra = snap.get("extra", {})
            opmode = extra.get("_DCOMopmd_act")
            result.update(
                time=snap["time"],
                status={
                    "raw": f"0x{sw.raw:04X}",
                    "state": sw.state,
                    "bits": sw.active_bits,
                    "fault": sw.fault,
                    "warning": sw.warning,
                    "halt": bool(sw.raw & 0x0100),
                    "target_reached": bool(sw.raw & 0x0400),
                    "mode_bit12": bool(sw.raw & 0x1000),
                    "mode_bit13": bool(sw.raw & 0x2000),
                    "ref_ok": bool(sw.raw & 0x8000),
                },
                error={
                    "code": f"{snap['error']:04X}",
                    "text": describe_error(snap["error"]),
                    "class": info.error_class if info else None,
                    "power_cycle": info.needs_power_cycle if info else False,
                },
                live={
                    name: {"value": value, "unit": self.params[name].unit,
                           "description": self.params[name].short or self.params[name].description}
                    for name, value in snap["live"].items()
                },
                io={"di": extra.get("_IO_DI_act"), "dq": extra.get("_IO_DQ_act")},
                opmode={"value": opmode,
                        "name": self.params["_DCOMopmd_act"].option_name(opmode)
                        if opmode is not None and "_DCOMopmd_act" in self.params else ""},
                watch_values={
                    name: {"value": value, "unit": self.params[name].unit}
                    for name, value in snap.get("watch", {}).items()
                },
            )
        return result

    # --- Parameter ---------------------------------------------------------
    def param_list(self) -> list[dict]:
        return [
            {
                "name": p.name, "address": p.address, "type": p.type, "unit": p.unit,
                "access": p.access, "verified": p.verified, "description": p.description,
                "short": p.short or p.description, "group": p.group or "Eigene Parameter",
                "display": p.display, "min": p.min, "max": p.max, "default": p.default,
                "persistent": p.persistent, "options": list(p.options),
                "writable": p.writable and p.verified and p.name not in _PROTECTED,
            }
            for p in self.params.values()
        ]

    def _param(self, name: str) -> Parameter:
        if name not in self.params:
            raise LexiumError(f"Unbekannter Parameter {name!r}")
        return self.params[name]

    def read(self, name: str) -> float | int:
        prm = self._param(name)
        with self._lock:
            return self._require().read(prm)

    def read_many(self, names: list[str]) -> dict[str, dict]:
        """Liest mehrere Parameter; Fehler einzelner Parameter brechen nicht ab."""
        result = {}
        with self._lock:
            client = self._require()
            for name in names:
                try:
                    result[name] = {"value": client.read(self._param(name))}
                except LexiumError as exc:
                    if "Keine Antwort" in str(exc):
                        raise
                    result[name] = {"error": str(exc)}
        return result

    def write(self, name: str, value: float) -> float | int:
        self._require_control("Parameter schreiben")
        prm = self._param(name)
        if name in _PROTECTED:
            raise LexiumError(f"{name} wird nur über die Steuerungs-Funktionen geschrieben")
        try:
            prm.encode(value)                  # Wertebereich prüfen, bevor gesendet wird
        except ValueError as exc:
            raise LexiumError(str(exc)) from None
        with self._lock:
            client = self._require()
            client.write(prm, value)           # verweigert ungeprüfte/schreibgeschützte
            return client.read(prm)

    def set_watch(self, names: list[str]) -> list[str]:
        unknown = [n for n in names if n not in self.params]
        if unknown:
            raise LexiumError(f"Unbekannte Parameter: {', '.join(unknown)}")
        self.watch = list(dict.fromkeys(names))[:MAX_WATCH]
        return self.watch

    # --- Diagnose ----------------------------------------------------------
    def device_info(self) -> dict:
        names = [p.name for p in self.params.values() if p.group == "Gerät & Firmware"]
        values = self.read_many(names)
        get = lambda n: values.get(n, {}).get("value")  # noqa: E731
        firmware = ""
        if all(isinstance(get(n), int) for n in _DEVICE_INFO):
            firmware = firmware_text(*(get(n) for n in _DEVICE_INFO))
        with self._lock:
            target = self._target
        return {
            "target": target,
            "firmware": firmware,
            "items": [
                {"name": n, "short": self.params[n].short, "unit": self.params[n].unit, **values[n]}
                for n in names
            ],
        }

    def error_memory(self, max_entries: int = 20) -> list[dict]:
        """Liest den Fehlerspeicher vom ältesten Eintrag an (ERR_reset setzt nur den Lesezeiger)."""
        entries = []
        with self._lock:
            client = self._require()
            client.write(self.params["ERR_reset"], 1, allow_unverified=True)
            for _ in range(max_entries):
                code = int(client.read(self.params["_ERR_number"]))
                if code == 0:
                    break
                entry = {"code": f"{code:04X}", "text": describe_error(code)}
                for name in _ERROR_MEMORY_FIELDS:
                    if name in self.params:
                        entry[name.removeprefix("_ERR_")] = client.read(self.params[name])
                entries.append(entry)
        return entries

    # --- Steuerung ---------------------------------------------------------
    def _require_control(self, what: str = "Steuerung") -> None:
        if not self.control_enabled:
            raise LexiumError(
                f"{what} ist gesperrt. Server mit --enable-control starten, um es freizugeben."
            )

    def control(self, action: str) -> str:
        """Sendet die DS402-Befehlsfolge und gibt den neuen Zustand zurück."""
        self._require_control()
        if action not in _CONTROL_SEQUENCES:
            raise LexiumError(f"Unbekannte Aktion {action!r}")
        prm = self.params["DCOMcontrol"]
        with self._lock:
            client = self._require()
            if action in ("quick_stop", "disable"):
                self._stop_jog(client)
                self._motion = None
            for word in _CONTROL_SEQUENCES[action]:
                client.write(prm, word, allow_unverified=True)
                time.sleep(0.1)
            state = StatusWord(int(client.read(self.params["_DCOMstatus"]))).state
        self.poll_once()
        expected = _EXPECTED_STATE[action]
        if expected and state != expected:
            hint = ""
            if action == "enable" and not self._exclusive:
                hint = " Möglicherweise braucht der USB-Kanal exklusiven Zugriff."
            raise LexiumError(f"Befehl gesendet, aber Antrieb ist in „{state}“ statt „{expected}“.{hint}")
        return state

    def set_exclusive(self, on: bool) -> bool:
        """Exklusiven Zugriff für diesen Kanal anfordern (AccessExcl) oder freigeben."""
        self._require_control()
        with self._lock:
            client = self._require()
            client.write(self.params["AccessExcl"], 1 if on else 0, allow_unverified=True)
            self._exclusive = bool(int(client.read(self.params["AccessExcl"])))
        self.poll_once()
        if self._exclusive != on:
            raise LexiumError(
                "Antrieb hat den exklusiven Zugriff nicht "
                + ("erteilt" if on else "freigegeben")
                + ". Ggf. ist eine Betriebsart aktiv oder ein anderer Kanal hat ihn."
            )
        return self._exclusive

    def save_eeprom(self, timeout: float = 10.0) -> None:
        """Persistente Parameter im EEPROM speichern (PAReeprSave = 1, fertig bei 0)."""
        self._require_control("Speichern im EEPROM")
        prm = self.params["PAReeprSave"]
        with self._lock:
            client = self._require()
            client.write(prm, 1, allow_unverified=True)
            deadline = time.monotonic() + timeout
            while client.read(prm) != 0:
                if time.monotonic() > deadline:
                    raise LexiumError("EEPROM-Speichern nicht innerhalb von 10 s abgeschlossen")
                time.sleep(0.2)

    def jog(self, direction: int, fast: bool = False) -> None:
        """Tippbetrieb: direction +1/-1 startet bzw. hält die Bewegung, 0 stoppt.

        Der Browser muss den Befehl während der Bewegung mindestens alle
        JOG_TIMEOUT Sekunden wiederholen, sonst stoppt ein Wächter den Jog.
        """
        if direction == 0:
            with self._lock:
                if self._client:
                    self._stop_jog(self._client)
            self.poll_once()
            return
        self._require_control("Tippbetrieb")
        bits = (1 if direction > 0 else 2) | (4 if fast else 0)
        with self._lock:
            client = self._require()
            state = StatusWord(int(client.read(self.params["_DCOMstatus"]))).state
            if state != "Operation enabled":
                raise LexiumError(f"Für den Tippbetrieb muss die Endstufe eingeschaltet sein (Zustand: {state})")
            if self._motion:
                raise LexiumError(f"Erst die laufende Bewegung ({_MODE_TEXT[self._motion]}) stoppen")
            if self._try_read(client, "_DCOMopmd_act") != -1:
                client.write(self.params["DCOMopmode"], -1)
                time.sleep(0.1)
            changed = bits != self._jog_bits
            if changed:
                client.write(self.params["JOGactivate"], bits, allow_unverified=True)
                self._jog_bits = bits
            self._jog_seen = time.monotonic()
        if changed:
            self.poll_once()
        if not (self._jog_thread and self._jog_thread.is_alive()):
            self._jog_thread = threading.Thread(target=self._jog_watchdog, daemon=True, name="lexium-jog")
            self._jog_thread.start()

    def _stop_jog(self, client: LexiumClient) -> None:
        if self._jog_bits:
            self._jog_bits = 0
            client.write(self.params["JOGactivate"], 0, allow_unverified=True)

    def _jog_watchdog(self) -> None:
        while self._jog_bits:
            time.sleep(0.05)
            if time.monotonic() - self._jog_seen > JOG_TIMEOUT:
                with self._lock:
                    if self._client and self._jog_bits:
                        try:
                            self._stop_jog(self._client)
                        except LexiumError as exc:
                            self._log(f"Jog-Stopp fehlgeschlagen: {exc}")
                        self._log("Tippbetrieb gestoppt: kein Lebenszeichen vom Browser")

    # --- Betriebsarten Profile Position / Velocity / Homing ----------------
    def touch(self) -> None:
        """Lebenszeichen der Oberfläche (jede Statusabfrage)."""
        self._client_seen = time.monotonic()

    def mode_info(self) -> dict:
        names = ["PPp_target", "PPv_target", "PVv_target", "HMmethod", "HMv", "HMv_out", "HMp_setP",
                 "HMp_home", "PPoption", "RAMP_v_acc", "RAMP_v_dec", "RAMP_v_max"]
        return {
            "modes": [{"key": k, "value": v, "name": _MODE_TEXT[k]} for k, v in MOTION_MODES.items()],
            "homing_methods": homing_methods(self.params.get("HMmethod")),
            "params": {n: {"unit": self.params[n].unit, "short": self.params[n].short,
                           "min": self.params[n].min, "max": self.params[n].max,
                           "default": self.params[n].default}
                       for n in names if n in self.params},
            "timeout": MOTION_TIMEOUT,
        }

    def motion(self, mode: str, values: dict) -> str:
        """Startet eine Bewegung in Profile Position ("pp"), Profile Velocity ("pv") oder Homing ("hm").

        values: pp → position, velocity, relative; pv → velocity; hm → method, velocity,
        velocity_out, position (nur Methode 35: Maßsetzposition).
        """
        self._require_control(f"Betriebsart {_MODE_TEXT.get(mode, mode)}")
        if mode not in MOTION_MODES:
            raise LexiumError(f"Unbekannte Betriebsart {mode!r}")
        try:
            return self._start_motion(mode, values)
        except ValueError as exc:                     # Bereichsprüfung beim Kodieren
            raise LexiumError(str(exc)) from None

    def _start_motion(self, mode: str, values: dict) -> str:
        P = self.params
        with self._lock:
            client = self._require()
            state = StatusWord(int(client.read(P["_DCOMstatus"]))).state
            if state != "Operation enabled":
                raise LexiumError(f"Dafür muss die Endstufe eingeschaltet sein (Zustand: {state})")
            self._stop_jog(client)
            if self._try_read(client, "_DCOMopmd_act") != MOTION_MODES[mode]:
                if abs(client.read(P["_v_act"])) > 5:
                    raise LexiumError("Zum Wechsel der Betriebsart muss der Motor stehen")
                client.write(P["DCOMopmode"], MOTION_MODES[mode])
                self._wait(lambda: self._try_read(client, "_DCOMopmd_act") == MOTION_MODES[mode],
                           "Antrieb hat die Betriebsart nicht übernommen")
            cw = P["DCOMcontrol"]
            if mode == "pp":
                client.write(P["PPv_target"], _number(values, "velocity"))
                client.write(P["PPp_target"], _number(values, "position"), allow_unverified=True)
                word = _CW_ENABLED | _CW_IMMEDIATE | (_CW_RELATIVE if values.get("relative") else 0)
                client.write(cw, word, allow_unverified=True)
                client.write(cw, word | _CW_NEW_SETPOINT, allow_unverified=True)
                self._wait(lambda: int(client.read(P["_DCOMstatus"])) & 0x1000,
                           "Antrieb hat die Zielposition nicht quittiert")
                client.write(cw, word, allow_unverified=True)
            elif mode == "pv":
                client.write(cw, _CW_ENABLED, allow_unverified=True)
                client.write(P["PVv_target"], _number(values, "velocity"), allow_unverified=True)
            else:
                method = int(_number(values, "method"))
                if method not in {m["value"] for m in homing_methods(P.get("HMmethod"))}:
                    raise LexiumError(f"Homing-Methode {method} gibt es laut Handbuch nicht")
                client.write(P["HMmethod"], method)
                if method == 35:
                    client.write(P["HMp_setP"], _number(values, "position"), allow_unverified=True)
                else:
                    for key, name in (("velocity", "HMv"), ("velocity_out", "HMv_out")):
                        if values.get(key) not in (None, ""):
                            client.write(P[name], _number(values, key))
                client.write(cw, _CW_ENABLED, allow_unverified=True)
                client.write(cw, _CW_ENABLED | _CW_NEW_SETPOINT, allow_unverified=True)
            self._motion = mode
            self._motion_started = time.monotonic()
            self._client_seen = time.monotonic()
        self.poll_once()
        if not (self._motion_thread and self._motion_thread.is_alive()):
            self._motion_thread = threading.Thread(target=self._motion_watchdog, daemon=True,
                                                   name="lexium-motion")
            self._motion_thread.start()
        return _MODE_TEXT[mode]

    def stop_motion(self) -> None:
        """Bewegung mit der eingestellten Rampe anhalten (Profile Velocity: v = 0, sonst Halt)."""
        with self._lock:
            client = self._require()
            self._halt_motion(client)
        self.poll_once()

    def _halt_motion(self, client: LexiumClient) -> None:
        mode = self._motion
        self._motion = None
        if mode == "pv" or self._try_read(client, "_DCOMopmd_act") == MOTION_MODES["pv"]:
            client.write(self.params["PVv_target"], 0, allow_unverified=True)
        else:
            client.write(self.params["DCOMcontrol"], _CW_ENABLED | _CW_HALT, allow_unverified=True)

    def _check_motion_done(self, status: int) -> None:
        if self._motion in ("pp", "hm") and time.monotonic() - self._motion_started > 0.3:
            done = status & 0x0400 if self._motion == "pp" else status & 0x3000
            if done:
                self._motion = None

    def _motion_watchdog(self) -> None:
        while self._motion:
            time.sleep(0.1)
            if self._motion and time.monotonic() - self._client_seen > MOTION_TIMEOUT:
                with self._lock:
                    if self._client and self._motion:
                        try:
                            self._halt_motion(self._client)
                        except LexiumError as exc:
                            self._log(f"Anhalten fehlgeschlagen: {exc}")
                        self._log("Bewegung angehalten: kein Lebenszeichen von der Oberfläche")

    @staticmethod
    def _wait(check, message: str, timeout: float = 1.0) -> None:
        deadline = time.monotonic() + timeout
        while not check():
            if time.monotonic() > deadline:
                raise LexiumError(message)
            time.sleep(0.05)

    # --- Aufzeichnung ------------------------------------------------------
    def start_recording(self) -> None:
        with self._lock:
            self._require()
            self._record_cols = LIVE_PARAMS + [w for w in self.watch if w not in LIVE_PARAMS]
            self._record_rows = []
            self._record_started = datetime.now().isoformat(timespec="seconds")
            self._recording = True

    def stop_recording(self) -> None:
        with self._lock:
            self._recording = False

    def recording_csv(self) -> str:
        with self._lock:
            rows = list(self._record_rows)
            cols = list(self._record_cols) or LIVE_PARAMS
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";")
        writer.writerow(["Zeit", "_DCOMstatus", "_LastError", *cols])
        writer.writerows(rows)
        return buf.getvalue()


def _number(values: dict, key: str) -> float:
    try:
        return float(values[key])
    except (KeyError, TypeError, ValueError):
        raise LexiumError(f"Wert für „{key}“ fehlt oder ist keine Zahl") from None


_CHANNELS = {1: "E/A", 2: "HMI", 3: "Modbus RS485", 4: "Feldbus-Hauptkanal", 5: "Feldbus Kanal 2"}


def _access_text(info: int | None) -> str:
    """_AccessInfo als Klartext (High-Byte Kanal, Low-Byte exklusiv)."""
    if info is None:
        return ""
    channel = _CHANNELS.get(info >> 8, f"Kanal {info >> 8}")
    return f"{channel}, " + ("exklusiv" if info & 0xFF else "nicht exklusiv")
