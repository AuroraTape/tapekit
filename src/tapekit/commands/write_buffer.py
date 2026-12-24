# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""WRITE BUFFER (0x3B)."""

from __future__ import annotations

from ..transport import Transport
from . import run

OPCODE = 0x3B
# The longest WRITE BUFFER timeout in the aurora-ltfs tables for IBM drives.
TIMEOUT = 720.0  # seconds

MODE_DATA = 0x02
MODE_DOWNLOAD_WITH_OFFSETS_AND_SAVE = 0x07

_FIELD_MAX = 0xFFFFFF  # buffer offset and parameter list length are 3 bytes each


def build_cdb(mode: int, buffer_id: int, offset: int, param_len: int) -> bytes:
    """Build a WRITE BUFFER CDB for ``param_len`` bytes of data at ``offset``."""
    if not 0 <= mode <= 0x1F:
        raise ValueError(f"mode is out of range: {mode}")
    if not 0 <= buffer_id <= 0xFF:
        raise ValueError(f"buffer ID is out of range: {buffer_id}")
    if not 0 <= offset <= _FIELD_MAX:
        raise ValueError(f"buffer offset is out of range: {offset}")
    if not 0 <= param_len <= _FIELD_MAX:
        raise ValueError(f"parameter list length is out of range: {param_len}")
    return (
        bytes([OPCODE, mode, buffer_id])
        + offset.to_bytes(3, "big")
        + param_len.to_bytes(3, "big")
        + b"\0"
    )


def write_buffer(
    transport: Transport,
    mode: int,
    buffer_id: int,
    offset: int,
    data: bytes,
    *,
    timeout: float = TIMEOUT,
) -> None:
    """Write ``data`` to a buffer of the device at ``offset``."""
    cdb = build_cdb(mode, buffer_id, offset, len(data))
    run(transport, "WRITE BUFFER", cdb, timeout=timeout, data_out=data)
