# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""Take drive dumps from IBM tape drives.

A drive dump is the drive's own debug log. The drive keeps one dump at a time:
it makes one by itself after some errors, and the host can force a new one,
which replaces the dump the drive was keeping. So the dump that is already
there is saved first, and a forced dump is taken after it.

The procedure follows the IBM LTO SCSI Reference (GA32-0928):

- Byte 21, bit 1 of the REQUEST SENSE data (DUMP) tells whether a dump is
  present. Reading the dump buffer while none is present loses information
  from the next forced dump, so the buffer is read only when the bit is set.
- The dump is read with READ BUFFER, in pieces at increasing offsets. The
  reference asks for pieces larger than 64 KiB and smaller than 1 MiB.
- SEND DIAGNOSTIC with diagnostic ID 0x0160 forces a dump.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from .commands import inquiry, read_buffer, request_sense, send_diagnostic
from .errors import ResponseError, TapekitError, UnsupportedError
from .transport import Transport

CHUNK_SIZE = 512 * 1024

# Diagnostic page 0x80, page length 4, diagnostic ID 0x0160 (Force Dump).
FORCE_DUMP_PARAMS = bytes([0x80, 0x00, 0x00, 0x04, 0x01, 0x60, 0x00, 0x00])

BUFFER_ID_LTO = 0x01
# aurora-ltfs reads the dump of enterprise drives (TS11xx) from this buffer.
# The LTO reference does not cover them.
BUFFER_ID_ENTERPRISE = 0x00

_DUMP_BYTE = 21
_DUMP_BIT = 0x02


class DumpError(TapekitError):
    """A dump could not be taken."""


def dump_buffer_id(info: inquiry.StandardInquiry) -> int:
    """Return the ID of the buffer that holds the dump of this drive."""
    if info.device_type != inquiry.DEVICE_TYPE_TAPE or info.vendor != "IBM":
        raise UnsupportedError(
            f"taking a dump is written for IBM tape drives, not for {info.vendor} {info.product}"
        )
    if info.product.startswith("0359"):
        return BUFFER_ID_ENTERPRISE
    return BUFFER_ID_LTO


def dump_present(transport: Transport) -> bool:
    """Ask the drive whether it is keeping a dump."""
    sense = request_sense.request_sense(transport)
    if len(sense) <= _DUMP_BYTE:
        raise ResponseError(
            f"REQUEST SENSE returned {len(sense)} bytes, too few to tell if a dump is present"
        )
    return bool(sense[_DUMP_BYTE] & _DUMP_BIT)


def force_dump(transport: Transport) -> None:
    """Make the drive take a new dump, replacing the one it was keeping."""
    send_diagnostic.send_diagnostic(transport, FORCE_DUMP_PARAMS)


def read_dump(
    transport: Transport, buffer_id: int, out: BinaryIO, *, chunk_size: int = CHUNK_SIZE
) -> int:
    """Read the dump buffer into ``out`` and return the number of bytes written.

    ``chunk_size`` is the most to ask for in one READ BUFFER. It is lowered to
    what the transport says the host can transfer in one command. Lower it by
    hand when the host cannot transfer the default and the transport does not
    know.
    """
    if transport.max_transfer is not None:
        chunk_size = min(chunk_size, transport.max_transfer)
    descriptor = read_buffer.read_descriptor(transport, buffer_id)
    size = descriptor.size
    if size == 0:
        raise DumpError("the drive reports an empty dump buffer")

    alignment = descriptor.alignment
    if alignment is None:
        chunk_size = size  # the buffer can only be read from offset 0
    else:
        chunk_size -= chunk_size % alignment
        if chunk_size <= 0:
            raise ValueError(f"chunk size is smaller than the offset boundary of {alignment} bytes")

    offset = 0
    while offset < size:
        length = min(chunk_size, size - offset)
        data = read_buffer.read_data(transport, buffer_id, descriptor.offset_field(offset), length)
        if len(data) != length:
            raise ResponseError(
                f"READ BUFFER at offset {offset} returned {len(data)} of {length} bytes"
            )
        out.write(data)
        offset += length
    return size


def _save_dump(transport: Transport, buffer_id: int, path: Path, chunk_size: int) -> None:
    # A dump that stopped halfway must not be taken for a complete one.
    part = path.with_name(path.name + ".part")
    try:
        with open(part, "wb") as out:
            read_dump(transport, buffer_id, out, chunk_size=chunk_size)
        os.replace(part, path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def take_dumps(
    transport: Transport,
    directory: Path,
    *,
    force: bool = True,
    chunk_size: int = CHUNK_SIZE,
    now: datetime | None = None,
) -> Iterator[Path]:
    """Save the dumps of the open drive into ``directory``, yielding each file.

    The dump the drive is keeping, if any, is saved as
    ``tapekit_<serial>_<date>_<time>.dmp``. With ``force``, a new dump is then
    forced and saved under the same name ending in ``_f.dmp``.

    This is a generator so that the caller knows which files were complete
    when a later step raises.
    """
    buffer_id = dump_buffer_id(inquiry.inquiry(transport))
    serial = re.sub(r"[^A-Za-z0-9_-]", "_", inquiry.unit_serial_number(transport)) or "unknown"
    base = f"tapekit_{serial}_{now or datetime.now():%Y%m%d_%H%M%S}"

    if dump_present(transport):
        path = directory / f"{base}.dmp"
        _save_dump(transport, buffer_id, path, chunk_size)
        yield path
    if force:
        force_dump(transport)
        path = directory / f"{base}_f.dmp"
        _save_dump(transport, buffer_id, path, chunk_size)
        yield path
