"""Hintergrunddienst für die Weboberfläche: Verbindung, Live-Abfrage,
Aufzeichnung und (gesperrte) Steuerung. Thread-sicher über ein Lock."""

from __future__ import annotations

import csv
import io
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
MAX_RECORD_ROWS = 200_000

# DS402-Steuerworte (CiA 402, Bitbelegung laut LXM32M-Handbuch DCOMcontrol)
_CONTROL_SEQUENCES: dict[str, list[int]] = {
    "fault_reset": [0x0000, 0x0080, 0x0000],   # steigende Flanke Bit 7
    "enable": [0x0006, 0x0007, 0x000F],        # Shutdown → Switch on → Enable operation
    "disable": [0x0006],                       # Endstufe aus (Ready to switch on)
    "quick_stop": [0x0002],
}
CONTROL_ACTIONS = tuple(_CONTROL_SEQUENCES)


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
        self._history: deque = deque(maxlen=240)
        self._recording = False
        self._record_rows: list[list] = []
        self._record_started = ""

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
        self.poll_once()
        self._stop.clear()
        self._poller = threading.Thread(target=self._poll_loop, daemon=True, name="lexium-poll")
        self._poller.start()

    def disconnect(self) -> None:
        self._stop.set()
        if self._poller and self._poller is not threading.current_thread():
            self._poller.join(timeout=3)
        self._poller = None
        with self._lock:
            if self._client:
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

    # --- Live-Abfrage ------------------------------------------------------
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
                live = {
                    name: client.read(self.params[name])
                    for name in LIVE_PARAMS
                    if name in self.params
                }
            except LexiumError as exc:
                self._comm_error = str(exc)
                return
            stamp = datetime.now().isoformat(timespec="milliseconds")
            self._comm_error = ""
            self._snapshot = {"time": stamp, "status": status, "error": error, "live": live}
            self._history.append({"time": stamp, **live})
            if self._recording and len(self._record_rows) < MAX_RECORD_ROWS:
                self._record_rows.append([stamp, f"0x{status:04X}", f"{error:04X}", *live.values()])

    def state(self) -> dict:
        with self._lock:
            snap = dict(self._snapshot)
            result = {
                "connected": self.connected,
                "target": self._target,
                "comm_error": self._comm_error,
                "control_enabled": self.control_enabled,
                "recording": self._recording,
                "record_rows": len(self._record_rows),
                "record_started": self._record_started,
                "history": list(self._history),
            }
        if snap:
            sw = StatusWord(snap["status"])
            info = load_errors().get(snap["error"])
            result.update(
                time=snap["time"],
                status={
                    "raw": f"0x{sw.raw:04X}",
                    "state": sw.state,
                    "bits": sw.active_bits,
                    "fault": sw.fault,
                    "warning": sw.warning,
                },
                error={
                    "code": f"{snap['error']:04X}",
                    "text": describe_error(snap["error"]),
                    "class": info.error_class if info else None,
                    "power_cycle": info.needs_power_cycle if info else False,
                },
                live={
                    name: {"value": value, "unit": self.params[name].unit,
                           "description": self.params[name].description}
                    for name, value in snap["live"].items()
                },
            )
        return result

    # --- Parameter ---------------------------------------------------------
    def param_list(self) -> list[dict]:
        return [
            {
                "name": p.name, "address": p.address, "type": p.type, "unit": p.unit,
                "access": p.access, "verified": p.verified, "description": p.description,
                "display": p.display, "writable": p.writable and p.verified,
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

    def write(self, name: str, value: float) -> float | int:
        prm = self._param(name)
        if name == "DCOMcontrol":
            raise LexiumError("Das Steuerwort wird nur über die Steuerungs-Funktionen geschrieben")
        with self._lock:
            client = self._require()
            client.write(prm, value)          # verweigert ungeprüfte Parameter
            return client.read(prm)

    # --- Steuerung ---------------------------------------------------------
    def control(self, action: str) -> None:
        if not self.control_enabled:
            raise LexiumError(
                "Steuerung ist gesperrt. Server mit --enable-control starten, um sie freizugeben."
            )
        if action not in _CONTROL_SEQUENCES:
            raise LexiumError(f"Unbekannte Aktion {action!r}")
        prm = self.params["DCOMcontrol"]
        with self._lock:
            client = self._require()
            for word in _CONTROL_SEQUENCES[action]:
                client.write(prm, word, allow_unverified=True)
                time.sleep(0.05)
        self.poll_once()

    # --- Aufzeichnung ------------------------------------------------------
    def start_recording(self) -> None:
        with self._lock:
            self._require()
            self._record_rows = []
            self._record_started = datetime.now().isoformat(timespec="seconds")
            self._recording = True

    def stop_recording(self) -> None:
        with self._lock:
            self._recording = False

    def recording_csv(self) -> str:
        with self._lock:
            rows = list(self._record_rows)
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";")
        writer.writerow(["Zeit", "_DCOMstatus", "_LastError", *LIVE_PARAMS])
        writer.writerows(rows)
        return buf.getvalue()
