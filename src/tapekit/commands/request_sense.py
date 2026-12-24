# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""REQUEST SENSE (0x03): ask for sense data as the data of a command.

Unlike the sense data that comes with CHECK CONDITION, this is not limited by
what the transport returns, so it reaches vendor-specific bytes at the end.
"""

from __future__ import annotations

from ..transport import Transport
from . import run

OPCODE = 0x03
TIMEOUT = 60.0  # seconds
ALLOC_LEN = 96


def build_cdb(alloc_len: int) -> bytes:
    """Build a REQUEST SENSE CDB that asks for fixed format sense data."""
    if not 0 <= alloc_len <= 0xFF:
        raise ValueError(f"allocation length is out of range: {alloc_len}")
    return bytes([OPCODE, 0, 0, 0, alloc_len, 0])


def request_sense(
    transport: Transport, *, alloc_len: int = ALLOC_LEN, timeout: float = TIMEOUT
) -> bytes:
    """Send REQUEST SENSE and return the raw sense data.

    The device clears the sense data and any unit attention it was holding for
    this host when it answers.
    """
    return run(
        transport, "REQUEST SENSE", build_cdb(alloc_len), timeout=timeout, data_in_len=alloc_len
    )
