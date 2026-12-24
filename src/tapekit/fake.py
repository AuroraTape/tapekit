# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""A transport that answers from Python handlers instead of a device.

It lets tests run a command sequence, such as a dump or a firmware update,
without a drive::

    device = FakeDevice()
    device.on(0x12, inquiry_data)
    with FakeTransport({"tape0": device}) as transport:
        transport.open("tape0")
        ...
    assert device.calls[0].cdb[0] == 0x12
"""

from __future__ import annotations

from typing import Callable, NamedTuple, Union

from .errors import TransportError
from .sense import ILLEGAL_REQUEST, fixed_sense
from .transport import CHECK_CONDITION, GOOD, DeviceInfo, Direction, Result, Transport

Handler = Callable[[bytes, bytes], Union[bytes, Result]]


class Call(NamedTuple):
    """One command a fake device received."""

    cdb: bytes
    data_out: bytes
    data_in_len: int
    timeout: float


class FakeDevice:
    """Answers commands by operation code and records every command it receives."""

    def __init__(self) -> None:
        self.calls: list[Call] = []
        self._handlers: dict[int, Handler | bytes | Result] = {}

    def on(self, opcode: int, response: Handler | bytes | Result) -> None:
        """Set the answer to commands with this operation code.

        ``response`` is the data-in bytes for GOOD status, a complete Result,
        or a function that takes the CDB and the data-out bytes and returns
        either of those. The function may raise TransportError to act as a
        device that does not answer.
        """
        self._handlers[opcode] = response

    def handle(self, call: Call) -> Result:
        self.calls.append(call)
        response = self._handlers.get(call.cdb[0])
        if response is None:
            # INVALID COMMAND OPERATION CODE
            return Result(CHECK_CONDITION, sense=fixed_sense(ILLEGAL_REQUEST, 0x20, 0x00))
        if callable(response):
            response = response(call.cdb, call.data_out)
        if not isinstance(response, Result):
            response = Result(GOOD, data=bytes(response))
        if len(response.data) > call.data_in_len:
            # A device sends no more than the host asked for.
            response = Result(response.status, response.data[: call.data_in_len], response.sense)
        return response


class FakeTransport(Transport):
    """A transport over the fake devices given by name."""

    def __init__(self, devices: dict[str, FakeDevice]) -> None:
        self.devices = devices
        self._device: FakeDevice | None = None

    def enumerate(self) -> list[DeviceInfo]:
        return [DeviceInfo(name, "fake device") for name in self.devices]

    def open(self, name: str) -> None:
        if self._device is not None:
            raise TransportError("a device is already open")
        if name not in self.devices:
            raise TransportError(f"no such device: {name}")
        self._device = self.devices[name]

    def close(self) -> None:
        self._device = None

    def _execute(
        self, cdb: bytes, direction: Direction, data_out: bytes, data_in_len: int, timeout: float
    ) -> Result:
        if self._device is None:
            raise TransportError("no device is open")
        return self._device.handle(Call(cdb, data_out, data_in_len, timeout))
