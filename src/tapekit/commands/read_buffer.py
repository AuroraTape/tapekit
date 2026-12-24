# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""READ BUFFER (0x3C): the descriptor of a buffer and its data."""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import ResponseError
from ..transport import Transport
from . import run

OPCODE = 0x3C
# The longest READ BUFFER timeout in the aurora-ltfs tables for IBM drives.
TIMEOUT = 660.0  # seconds

MODE_DATA = 0x02
MODE_DESCRIPTOR = 0x03

_FIELD_MAX = 0xFFFFFF  # buffer offset and allocation length are 3 bytes each
_DESCRIPTOR_LEN = 4


def build_cdb(mode: int, buffer_id: int, offset: int, alloc_len: int) -> bytes:
    """Build a READ BUFFER CDB. ``offset`` is the BUFFER OFFSET field as sent."""
    if not 0 <= mode <= 0x1F:
        raise ValueError(f"mode is out of range: {mode}")
    if not 0 <= buffer_id <= 0xFF:
        raise ValueError(f"buffer ID is out of range: {buffer_id}")
    if not 0 <= offset <= _FIELD_MAX:
        raise ValueError(f"buffer offset is out of range: {offset}")
    if not 0 <= alloc_len <= _FIELD_MAX:
        raise ValueError(f"allocation length is out of range: {alloc_len}")
    return (
        bytes([OPCODE, mode, buffer_id])
        + offset.to_bytes(3, "big")
        + alloc_len.to_bytes(3, "big")
        + b"\0"
    )


@dataclass(frozen=True)
class Descriptor:
    """The READ BUFFER descriptor: how large a buffer is and how to address it."""

    offset_boundary: int
    capacity: int  # the BUFFER CAPACITY field as received

    @property
    def shift(self) -> int:
        """How far the capacity and offset fields are shifted to hold large values.

        An offset boundary of 0x80 to 0xFE means that both fields count units
        of ``1 << shift`` bytes.
        """
        if 0x80 <= self.offset_boundary <= 0xFE:
            return self.offset_boundary & 0x7F
        return 0

    @property
    def size(self) -> int:
        """The number of bytes in the buffer."""
        return self.capacity << self.shift

    @property
    def alignment(self) -> int | None:
        """The number of bytes a data offset must be a multiple of.

        None when the buffer can only be read from offset 0.
        """
        if self.offset_boundary == 0xFF:
            return None
        if self.offset_boundary >= 0x80:
            return 1 << self.shift
        return 1 << self.offset_boundary

    def offset_field(self, offset: int) -> int:
        """Convert an offset in bytes to the BUFFER OFFSET field of the CDB."""
        alignment = self.alignment
        if alignment is None:
            if offset:
                raise ValueError("this buffer can only be read from offset 0")
        elif offset % alignment:
            raise ValueError(f"offset {offset} is not a multiple of {alignment}")
        return offset >> self.shift


def read_descriptor(
    transport: Transport, buffer_id: int, *, timeout: float = TIMEOUT
) -> Descriptor:
    """Ask for the descriptor of a buffer."""
    cdb = build_cdb(MODE_DESCRIPTOR, buffer_id, 0, _DESCRIPTOR_LEN)
    data = run(
        transport, "READ BUFFER descriptor", cdb, timeout=timeout, data_in_len=_DESCRIPTOR_LEN
    )
    if len(data) < _DESCRIPTOR_LEN:
        raise ResponseError(f"READ BUFFER descriptor is {len(data)} bytes, shorter than 4")
    return Descriptor(offset_boundary=data[0], capacity=int.from_bytes(data[1:4], "big"))


def read_data(
    transport: Transport, buffer_id: int, offset: int, length: int, *, timeout: float = TIMEOUT
) -> bytes:
    """Read up to ``length`` bytes of a buffer.

    ``offset`` is the BUFFER OFFSET field: see ``Descriptor.offset_field``.
    The device returns fewer bytes when the buffer ends first.
    """
    cdb = build_cdb(MODE_DATA, buffer_id, offset, length)
    return run(transport, "READ BUFFER", cdb, timeout=timeout, data_in_len=length)
