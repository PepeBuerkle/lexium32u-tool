"""Kommandozeile: lexium32u <befehl> ..."""

from __future__ import annotations

import argparse
import csv
import sys
import time
from datetime import datetime
from pathlib import Path

from lexium32u_tool import __version__
from lexium32u_tool.connection import LexiumClient, LexiumError
from lexium32u_tool.ds402 import StatusWord
from lexium32u_tool.parameters import Parameter, load_parameters


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lexium32u", description="Lexium 32 Kommunikation & Diagnose")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--params-file", type=Path, help="eigene Parameterliste (TOML)")

    conn = argparse.ArgumentParser(add_help=False)
    conn.add_argument("--host", required=True, help="IP-Adresse des Antriebs")
    conn.add_argument("--port", type=int, default=502)
    conn.add_argument("--unit", type=int, default=1, help="Modbus Unit-ID (Standard: 1)")
    conn.add_argument("--timeout", type=float, default=3.0)
    conn.add_argument(
        "--low-word-first", action="store_true", help="32-bit-Werte mit Low-Word zuerst"
    )

    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("params", help="bekannte Parameter auflisten")

    r = sub.add_parser("read", parents=[conn], help="Parameter lesen")
    r.add_argument("names", nargs="+", metavar="PARAM")

    w = sub.add_parser("write", parents=[conn], help="Parameter schreiben")
    w.add_argument("name", metavar="PARAM")
    w.add_argument("value", type=float)
    w.add_argument("--allow-unverified", action="store_true")

    raw = sub.add_parser("raw", parents=[conn], help="Holding-Register direkt lesen")
    raw.add_argument("address", type=int)
    raw.add_argument("count", type=int, nargs="?", default=1)

    sub.add_parser("status", parents=[conn], help="Antriebszustand (DS402) und letzten Fehler anzeigen")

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
    text = f"{value:g}" if isinstance(value, float) else str(value)
    return f"{text} {param.unit}".rstrip()


def _client(args: argparse.Namespace) -> LexiumClient:
    return LexiumClient(
        args.host,
        port=args.port,
        unit_id=args.unit,
        timeout=args.timeout,
        high_word_first=not args.low_word_first,
    )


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
        status = StatusWord(int(client.read(_lookup(params, "DCOMstatus"))))
        print(f"Statuswort : {status}")
        print(f"Aktive Bits: {', '.join(status.active_bits) or '-'}")
        if "_LastError" in params:
            err = int(client.read(params["_LastError"]))
            print(f"Letzter Fehler: 0x{err:04X}" + ("" if err else " (kein Fehler)"))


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


COMMANDS = {
    "params": cmd_params,
    "read": cmd_read,
    "write": cmd_write,
    "raw": cmd_raw,
    "status": cmd_status,
    "monitor": cmd_monitor,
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
