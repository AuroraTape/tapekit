# SPDX-License-Identifier: BSD-3-Clause
"""The ``tapekit`` command."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Callable

from . import __version__
from .dump import CHUNK_SIZE, take_dumps
from .errors import TapekitError
from .system import system_transport
from .transport import Transport


def _list(args: argparse.Namespace, transport: Transport) -> int:
    for info in transport.enumerate():
        print(f"{info.name}\t{info.description}")
    return 0


def _dump(args: argparse.Namespace, transport: Transport) -> int:
    if not args.output_dir.is_dir():
        print(f"tapekit: {args.output_dir} is not a directory", file=sys.stderr)
        return 1
    transport.open(args.device)
    saved = 0
    for path in take_dumps(
        transport, args.output_dir, force=args.force, chunk_size=args.chunk_size
    ):
        print(path)
        saved += 1
    if not saved:
        print("tapekit: the drive is keeping no dump, and none was forced", file=sys.stderr)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tapekit", description="Tools for SCSI tape drives.")
    parser.add_argument("--version", action="version", version=f"tapekit {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    list_ = commands.add_parser("list", help="list the tape drives and medium changers")
    list_.set_defaults(func=_list)

    dump = commands.add_parser(
        "dump",
        help="save the drive dumps of an IBM tape drive",
        description=(
            "Save the dump the drive is keeping, if any, then force a new dump and save it too. "
            "The path of each saved file is printed."
        ),
    )
    dump.add_argument("device", help="device name, as printed by 'tapekit list'")
    dump.add_argument(
        "-o", "--output-dir", type=Path, default=Path("."), help="where to save the dumps"
    )
    dump.add_argument(
        "--no-force",
        dest="force",
        action="store_false",
        help="save only the dump the drive is keeping; do not force a new one",
    )
    dump.add_argument(
        "--chunk-size",
        type=int,
        default=CHUNK_SIZE,
        metavar="BYTES",
        help="the most to read in one command (default: %(default)s)",
    )
    dump.set_defaults(func=_dump)
    return parser


def main(
    argv: Sequence[str] | None = None, *, transport: Callable[[], Transport] = system_transport
) -> int:
    """Run the command and return its exit status."""
    args = _parser().parse_args(argv)
    try:
        with transport() as opened:
            return args.func(args, opened)
    except (TapekitError, OSError) as e:
        print(f"tapekit: {e}", file=sys.stderr)
        return 1
