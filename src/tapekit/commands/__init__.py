# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""SCSI commands: building CDBs and reading what the device returns."""

from __future__ import annotations

from ..errors import ScsiError
from ..transport import GOOD, Transport


def run(
    transport: Transport,
    command: str,
    cdb: bytes,
    *,
    timeout: float,
    data_out: bytes = b"",
    data_in_len: int = 0,
) -> bytes:
    """Send a CDB and return the data-in bytes.

    Raises ScsiError, with ``command`` as the name in its message, when the
    status is not GOOD.
    """
    result = transport.execute(cdb, timeout=timeout, data_out=data_out, data_in_len=data_in_len)
    if result.status != GOOD:
        raise ScsiError(command, cdb, result)
    return result.data
