# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""TEST UNIT READY (0x00)."""

from __future__ import annotations

from ..transport import Transport
from . import run

OPCODE = 0x00
TIMEOUT = 60.0  # seconds

CDB = bytes(6)


def test_unit_ready(transport: Transport, *, timeout: float = TIMEOUT) -> None:
    """Return when the device is ready. Raises ScsiError when it is not.

    A tape drive is ready when a cartridge is loaded. The sense data of the
    error tells why it is not ready.
    """
    run(transport, "TEST UNIT READY", CDB, timeout=timeout)


# pytest would collect a function of this name from a module that imports it.
test_unit_ready.__test__ = False  # type: ignore[attr-defined]
