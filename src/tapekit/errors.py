# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""Exceptions raised by tapekit."""

from __future__ import annotations

from .sense import Sense, parse_sense
from .transport import STATUS_NAMES, Result


class TapekitError(Exception):
    """Base class of the errors tapekit raises."""


class TransportError(TapekitError):
    """The command did not reach the device, or the device did not answer."""


class ScsiError(TapekitError):
    """The device completed the command with a status other than GOOD."""

    def __init__(self, command: str, cdb: bytes, result: Result):
        self.command = command
        self.cdb = cdb
        self.result = result
        self.sense: Sense | None = parse_sense(result.sense)
        status = STATUS_NAMES.get(result.status, "unknown status")
        message = f"{command} failed: {status} (0x{result.status:02X})"
        if self.sense is not None:
            message += f", sense {self.sense}"
        elif result.sense:
            message += f", sense data {result.sense.hex()}"
        super().__init__(message)


class ResponseError(TapekitError):
    """The device returned GOOD status with data that cannot be interpreted."""


class UnsupportedError(TapekitError):
    """The device is not one that the requested operation is written for."""
