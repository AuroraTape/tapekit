# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""The boundary with the device: enumerate, open, close, and send a CDB.

A transport carries bytes and interprets none of them. Building CDBs and
reading the responses belongs to ``tapekit.commands``.
"""

from __future__ import annotations

import abc
import enum
from dataclasses import dataclass

GOOD = 0x00
CHECK_CONDITION = 0x02
BUSY = 0x08
RESERVATION_CONFLICT = 0x18
TASK_SET_FULL = 0x28
TASK_ABORTED = 0x40

STATUS_NAMES = {
    GOOD: "GOOD",
    CHECK_CONDITION: "CHECK CONDITION",
    0x04: "CONDITION MET",
    BUSY: "BUSY",
    RESERVATION_CONFLICT: "RESERVATION CONFLICT",
    TASK_SET_FULL: "TASK SET FULL",
    0x30: "ACA ACTIVE",
    TASK_ABORTED: "TASK ABORTED",
}


class Direction(enum.Enum):
    """Direction of the data phase, seen from the host."""

    NONE = 0
    IN = 1  # device to host
    OUT = 2  # host to device


@dataclass(frozen=True)
class DeviceInfo:
    """A device found by ``Transport.enumerate``."""

    name: str  # what ``Transport.open`` takes
    description: str = ""


@dataclass(frozen=True)
class Result:
    """What the device returned for one command."""

    status: int  # SCSI status byte
    data: bytes = b""  # data-in bytes actually transferred
    sense: bytes = b""  # raw sense data, empty when the device sent none


class Transport(abc.ABC):
    """Access to one device at a time.

    ``open`` does not reserve the device and does not check its model, so any
    device that accepts CDBs can be opened. A transport is also a context
    manager that closes the device on exit.
    """

    # The most bytes the host can transfer in one command to the open device.
    # None when the transport does not know of a limit.
    max_transfer: int | None = None

    @abc.abstractmethod
    def enumerate(self) -> list[DeviceInfo]:
        """List the devices this transport can open."""

    @abc.abstractmethod
    def open(self, name: str) -> None:
        """Open the device. Raises TransportError when it cannot be opened."""

    @abc.abstractmethod
    def close(self) -> None:
        """Close the device. Closing a transport that is not open does nothing."""

    def execute(
        self,
        cdb: bytes,
        *,
        timeout: float,
        data_out: bytes = b"",
        data_in_len: int = 0,
    ) -> Result:
        """Send one CDB and return the status, the data, and the sense data.

        The direction of the data phase follows from the arguments: ``data_out``
        is sent to the device, and ``data_in_len`` is the largest number of
        bytes to receive. A command cannot have both. ``timeout`` is in seconds.

        A status other than GOOD is returned in the result, not raised.
        TransportError is raised when the command did not reach the device or
        the device did not answer.
        """
        if not cdb:
            raise ValueError("CDB is empty")
        if timeout <= 0:
            raise ValueError(f"timeout must be positive: {timeout}")
        if data_in_len < 0:
            raise ValueError(f"data_in_len is negative: {data_in_len}")
        if data_out and data_in_len:
            raise ValueError("a command cannot have both data_out and data_in_len")
        if data_out:
            direction = Direction.OUT
        elif data_in_len:
            direction = Direction.IN
        else:
            direction = Direction.NONE
        return self._execute(bytes(cdb), direction, bytes(data_out), data_in_len, timeout)

    @abc.abstractmethod
    def _execute(
        self, cdb: bytes, direction: Direction, data_out: bytes, data_in_len: int, timeout: float
    ) -> Result:
        """Send a CDB whose arguments ``execute`` has already checked."""

    def __enter__(self) -> Transport:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
