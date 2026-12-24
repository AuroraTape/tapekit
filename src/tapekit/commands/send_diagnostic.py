# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""SEND DIAGNOSTIC (0x1D) with a parameter list."""

from __future__ import annotations

from ..transport import Transport
from . import run

OPCODE = 0x1D
# The longest SEND DIAGNOSTIC timeout in the aurora-ltfs tables for IBM drives.
TIMEOUT = 3120.0  # seconds


def build_cdb(param_len: int, *, pf: bool = True) -> bytes:
    """Build a SEND DIAGNOSTIC CDB for a parameter list of ``param_len`` bytes.

    ``pf`` says that the parameter list is in the page format.
    """
    if not 0 <= param_len <= 0xFFFF:
        raise ValueError(f"parameter list length is out of range: {param_len}")
    return bytes([OPCODE, 0x10 if pf else 0x00, 0, param_len >> 8, param_len & 0xFF, 0])


def send_diagnostic(
    transport: Transport, params: bytes, *, pf: bool = True, timeout: float = TIMEOUT
) -> None:
    """Send a diagnostic parameter list to the device."""
    cdb = build_cdb(len(params), pf=pf)
    run(transport, "SEND DIAGNOSTIC", cdb, timeout=timeout, data_out=params)
