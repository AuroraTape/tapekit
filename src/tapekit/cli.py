# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""The ``tapekit`` command."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Callable

from . import __version__, firmware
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


def _fwupdate(args: argparse.Namespace, transport: Transport) -> int:
    image = firmware.parse_image(args.image.read_bytes())
    transport.open(args.device)
    plan = firmware.check_update(transport, image, allow_same_level=args.allow_same_level)
    print(f"drive:  {plan.product} {plan.serial}, {plan.drive}")
    print(f"image:  {args.image.name}, {plan.image}")
    if args.check:
        print("The image fits the drive and no cartridge is loaded. Nothing was written.")
        return 0
    if not args.yes:
        if not sys.stdin.isatty():
            print("tapekit: not updating without --yes when there is no terminal", file=sys.stderr)
            return 1
        prompt = f"Write firmware level {plan.image.level} to drive {plan.serial}? [y/N] "
        if input(prompt).strip().lower() not in ("y", "yes"):
            print("Nothing was written.")
            return 1

    print("Sending the image. Do not power off the drive or disconnect it.")

    def progress(done: int, total: int) -> None:
        if sys.stdout.isatty():
            print(f"\r{done} of {total} bytes", end="\n" if done == total else "", flush=True)

    after = firmware.update_firmware(
        transport, args.device, image, plan, chunk_size=args.chunk_size, progress=progress
    )
    print(f"The drive now reports {after}.")
    print("It may still restart to activate the firmware. Leave it powered on until it has.")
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

    fwupdate = commands.add_parser(
        "fwupdate",
        help="update the firmware of an IBM tape drive",
        description=(
            "Write a firmware image to the drive and wait until the drive reports the new level. "
            "The image has to be for the hardware level of the drive, and the drive has to be "
            "empty. An update that is interrupted can leave the drive unusable."
        ),
    )
    fwupdate.add_argument("device", help="device name, as printed by 'tapekit list'")
    fwupdate.add_argument("image", type=Path, help="firmware image file")
    fwupdate.add_argument(
        "--check", action="store_true", help="run the checks and stop before writing anything"
    )
    fwupdate.add_argument("-y", "--yes", action="store_true", help="do not ask before writing")
    fwupdate.add_argument(
        "--allow-same-level",
        action="store_true",
        help="write the image even when the drive already has its firmware level",
    )
    fwupdate.add_argument(
        "--chunk-size",
        type=int,
        default=firmware.CHUNK_SIZE,
        metavar="BYTES",
        help="the most to send in one command (default: %(default)s)",
    )
    fwupdate.set_defaults(func=_fwupdate)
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
