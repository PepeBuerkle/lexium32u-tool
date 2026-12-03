"""Kommandozeile: lexium32u <befehl> ..."""

from __future__ import annotations

import argparse
import csv
import errno
import sys
import time
from datetime import datetime
from pathlib import Path

from lexium32u_tool import __version__
from lexium32u_tool.connection import LexiumClient, LexiumError
from lexium32u_tool.ds402 import StatusWord
from lexium32u_tool.errors import describe as describe_error
from lexium32u_tool.parameters import Parameter, load_parameters


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lexium32u", description="Lexium 32 Kommunikation & Diagnose")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--params-file", type=Path, help="eigene Parameterliste (TOML)")

    conn = argparse.ArgumentParser(add_help=False)
    target = conn.add_mutually_exclusive_group(required=True)
    target.add_argument("--serial", metavar="PORT", help="serieller/USB-Port, z. B. /dev/cu.usbmodem… (Mac) oder COM3 (Windows)")
    target.add_argument("--host", help="IP-Adresse des Antriebs (Modbus TCP)")
    conn.add_argument("--port", type=int, default=502, help="TCP-Port (Standard: 502)")
    conn.add_argument("--baud", type=int, default=19200, help="Baudrate seriell (Standard: 19200)")
    conn.add_argument("--parity", choices=["E", "N", "O"], default="E", help="Parität (Standard: E)")
    conn.add_argument("--stopbits", type=int, choices=[1, 2], default=1)
    conn.add_argument("--unit", type=int, default=1, help="Modbus Unit-ID (Standard: 1)")
    conn.add_argument("--timeout", type=float, default=None, help="Sekunden (TCP 3, seriell 1)")
    conn.add_argument(
        "--low-word-first", action="store_true", help="32-bit-Werte mit Low-Word zuerst"
    )
    conn.add_argument(
        "--narrow",
        action="store_true",
        help="16-bit-Parameter als 1 Register übertragen (Standard: immer 2 Register)",
    )

    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("params", help="bekannte Parameter auflisten")
    sub.add_parser("ports", help="serielle/USB-Ports auflisten")

    r = sub.add_parser("read", parents=[conn], help="Parameter lesen")
    r.add_argument("names", nargs="+", metavar="PARAM")

    w = sub.add_parser("write", parents=[conn], help="Parameter schreiben")
    w.add_argument("name", metavar="PARAM")
    w.add_argument("value", type=float)
    w.add_argument("--allow-unverified", action="store_true")

    raw = sub.add_parser("raw", parents=[conn], help="Holding-Register direkt lesen")
    raw.add_argument("address", type=int)
    raw.add_argument("count", type=int, nargs="?", default=2)

    sub.add_parser("status", parents=[conn], help="Antriebszustand (DS402) und letzten Fehler anzeigen")

    web = sub.add_parser("web", help="Browser-Oberfläche starten")
    web.add_argument("--port", type=int, default=8032, help="lokaler Port (Standard: 8032)")
    web.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch öffnen")
    web.add_argument("--interval", type=float, default=0.5, help="Abfrageintervall in Sekunden")
    web.add_argument(
        "--enable-control",
        action="store_true",
        help="Steuerfunktionen (Fault Reset, Endstufe ein/aus, Quick Stop) freigeben",
    )

    m = sub.add_parser("monitor", parents=[conn], help="Parameter zyklisch lesen")
    m.add_argument("names", nargs="+", metavar="PARAM")
    m.add_argument("--interval", type=float, default=1.0, help="Sekunden zwischen Messungen")
    m.add_argument("--csv", type=Path, help="Messwerte zusätzlich in CSV schreiben")
    return p


def _lookup(params: dict[str, Parameter], name: str) -> Parameter:
    try:
        return params[name]
    except KeyError:
        raise LexiumError(f"Unbekannter Parameter {name!r} – siehe 'lexium32u params'") from None


def _format(param: Parameter, value: float | int) -> str:
    if param.display == "hex" and isinstance(value, int):
        text = f"0x{value & ((1 << (16 * param.register_count)) - 1):0{4 * param.register_count}X}"
    else:
        text = f"{value:g}" if isinstance(value, float) else str(value)
    return f"{text} {param.unit}".rstrip()


def _client(args: argparse.Namespace) -> LexiumClient:
    common = dict(
        unit_id=args.unit,
        high_word_first=not args.low_word_first,
        wide_access=not args.narrow,
    )
    if args.serial:
        return LexiumClient.rtu(
            args.serial,
            baudrate=args.baud,
            parity=args.parity,
            stopbits=args.stopbits,
            timeout=args.timeout or 1.0,
            **common,
        )
    return LexiumClient.tcp(args.host, port=args.port, timeout=args.timeout or 3.0, **common)


def cmd_ports(_params, _args) -> None:
    from serial.tools import list_ports

    from lexium32u_tool.connection import is_lexium_port

    ports = sorted(list_ports.comports(), key=lambda p: p.device)
    if not ports:
        print("Keine seriellen Ports gefunden.")
    for port in ports:
        usb = f"  USB {port.vid:04x}:{port.pid:04x}" if port.vid is not None else ""
        hint = "  ← Lexium" if is_lexium_port(port) else ""
        text = " ".join(x for x in (port.manufacturer, port.product) if x) or port.description or ""
        print(f"{port.device:<36} {text}{usb}{hint}")


def cmd_params(params: dict[str, Parameter], _args) -> None:
    print(f"{'Name':<14} {'Adr.':>6} {'Typ':<7} {'Zugr.':<5} {'geprüft':<7} Beschreibung")
    for prm in params.values():
        check = "ja" if prm.verified else "NEIN"
        print(
            f"{prm.name:<14} {prm.address:>6} {prm.type:<7} {prm.access:<5} {check:<7} {prm.description}"
        )


def cmd_read(params, args) -> None:
    selected = [_lookup(params, n) for n in args.names]
    with _client(args) as client:
        for prm in selected:
            print(f"{prm.name:<14} = {_format(prm, client.read(prm))}")


def cmd_write(params, args) -> None:
    prm = _lookup(params, args.name)
    with _client(args) as client:
        client.write(prm, args.value, allow_unverified=args.allow_unverified)
        print(f"{prm.name:<14} ← {args.value:g}  (gelesen: {_format(prm, client.read(prm))})")


def cmd_raw(_params, args) -> None:
    with _client(args) as client:
        for offset, word in enumerate(client.read_registers(args.address, args.count)):
            print(f"{args.address + offset:>6}: {word:>6}  0x{word:04X}")


def cmd_status(params, args) -> None:
    with _client(args) as client:
        status = StatusWord(int(client.read(_lookup(params, "_DCOMstatus"))))
        print(f"Statuswort : {status}")
        print(f"Aktive Bits: {', '.join(status.active_bits) or '-'}")
        if "_LastError" in params:
            err = int(client.read(params["_LastError"]))
            print(f"Letzter Fehler: {err:04X} – {describe_error(err)}")


def cmd_monitor(params, args) -> None:
    selected = [_lookup(params, n) for n in args.names]
    writer = None
    fh = None
    if args.csv:
        fh = args.csv.open("w", newline="", encoding="utf-8")
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(["Zeit"] + [p.name for p in selected])
    try:
        with _client(args) as client:
            print("Abbruch mit Strg+C")
            while True:
                stamp = datetime.now().isoformat(timespec="milliseconds")
                values = [client.read(p) for p in selected]
                print(stamp, "  ".join(f"{p.name}={_format(p, v)}" for p, v in zip(selected, values)))
                if writer:
                    writer.writerow([stamp, *values])
                    fh.flush()
                time.sleep(args.interval)
    except KeyboardInterrupt:
        print()
    finally:
        if fh:
            fh.close()


def cmd_web(params, args) -> None:
    from lexium32u_tool.service import DriveService
    from lexium32u_tool.web import serve

    service = DriveService(params, poll_interval=args.interval, control_enabled=args.enable_control)
    try:
        serve(service, port=args.port, open_browser=not args.no_browser)
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE and getattr(exc, "winerror", None) != 10048:
            raise
        sys.exit(
            f"Port {args.port} ist schon belegt – vermutlich läuft das Tool bereits.\n"
            f"Im Browser öffnen: http://127.0.0.1:{args.port}/\n"
            f"Oder anderen Port wählen: lexium32u web --port {args.port + 1}"
        )


COMMANDS = {
    "params": cmd_params,
    "ports": cmd_ports,
    "read": cmd_read,
    "write": cmd_write,
    "raw": cmd_raw,
    "status": cmd_status,
    "monitor": cmd_monitor,
    "web": cmd_web,
}


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        params = load_parameters(args.params_file)
        COMMANDS[args.command](params, args)
    except LexiumError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
