# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""The transport for macOS, over IOKit.

IOKit is reached through a small C library, ``libtapekit_iokit.dylib``, built
from ``native/macos/tapekit_iokit.c`` when the package is built on macOS.

Devices are named by peripheral device type and index: ``tape0`` and
``changer0`` are the first tape drive and the first medium changer in the I/O
Registry. The index of a tape drive is the number that the aurora-ltfs iokit
driver takes as its device name.

macOS gives a device to one process at a time. ``open`` raises TransportError
while another process, such as a mounted altfs, has the device.
"""

from __future__ import annotations

import ctypes
import math
import re
from pathlib import Path

from .errors import TransportError
from .transport import CHECK_CONDITION, DeviceInfo, Direction, Result, Transport

LIBRARY = Path(__file__).with_name("libtapekit_iokit.dylib")

# Peripheral device types, by the prefix of the device name.
DEVICE_TYPES = {"tape": 0x01, "changer": 0x08}

# Return values of the C library.
_OK = 0
_NO_DEVICE = -1
_BUSY = -2
_IOKIT = -3
_NO_MEMORY = -4
_ARGUMENT = -5
_DELIVERY = -6

_SENSE_LEN = 18
_LIST_BUFFER_LEN = 64 * 1024
_CDB_LENGTHS = (6, 10, 12, 16)
_TIMEOUT_MS_MAX = 0xFFFFFFFF

# Task status values of a task that did not complete (IOKit/scsi/SCSITask.h).
_DELIVERY_FAILURES = {
    0x01: "the command timed out",
    0x02: "the command timed out in the protocol layer",
    0x03: "the device is not responding",
    0x04: "the device is not present",
    0x05: "the command could not be delivered",
    0xFF: "the command ended without a status",
}

_NAME = re.compile(r"(tape|changer)(0|[1-9][0-9]*)")


def _load(path: Path) -> ctypes.CDLL:
    try:
        lib = ctypes.CDLL(str(path))
    except OSError as e:
        raise TransportError(f"cannot load {path}: {e}") from e
    detail = ctypes.POINTER(ctypes.c_uint32)
    lib.tk_list.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t, detail]
    lib.tk_list.restype = ctypes.c_int
    lib.tk_open.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p), detail]
    lib.tk_open.restype = ctypes.c_int
    lib.tk_close.argtypes = [ctypes.c_void_p]
    lib.tk_close.restype = None
    lib.tk_execute.argtypes = [
        ctypes.c_void_p,  # handle
        ctypes.c_char_p,  # cdb
        ctypes.c_uint8,  # cdb_len
        ctypes.c_int,  # direction
        ctypes.c_void_p,  # data
        ctypes.c_uint64,  # data_len
        ctypes.c_uint32,  # timeout_ms
        ctypes.POINTER(ctypes.c_uint8),  # status
        ctypes.c_char_p,  # sense
        ctypes.POINTER(ctypes.c_uint64),  # transferred
        detail,
    ]
    lib.tk_execute.restype = ctypes.c_int
    return lib


def _failure(action: str, ret: int, detail: int) -> TransportError:
    if ret == _NO_DEVICE:
        reason = "no such device"
    elif ret == _BUSY:
        reason = f"another process has the device (IOKit 0x{detail:08x})"
    elif ret == _IOKIT:
        reason = f"IOKit error 0x{detail:08x}"
    elif ret == _NO_MEMORY:
        reason = "out of memory"
    elif ret == _DELIVERY:
        reason = _DELIVERY_FAILURES.get(
            detail, f"the command failed with task status 0x{detail:02x}"
        )
    else:
        reason = f"error {ret}"
    return TransportError(f"{action}: {reason}")


class IOKitTransport(Transport):
    """Sends CDBs through the SCSITask user client of IOKit."""

    def __init__(self, library: Path = LIBRARY) -> None:
        self._lib = _load(library)
        self._handle: ctypes.c_void_p | None = None
        self._name = ""

    def enumerate(self) -> list[DeviceInfo]:
        devices = []
        buf = ctypes.create_string_buffer(_LIST_BUFFER_LEN)
        detail = ctypes.c_uint32(0)
        for prefix, device_type in DEVICE_TYPES.items():
            count = self._lib.tk_list(device_type, buf, len(buf), ctypes.byref(detail))
            if count < 0:
                raise _failure(f"cannot list {prefix} devices", count, detail.value)
            lines = buf.value.decode("utf-8", errors="replace").splitlines()
            for index in range(count):
                # The library leaves out the lines that do not fit its buffer.
                fields = lines[index].split("\t") if index < len(lines) else []
                description = " ".join(field.strip() for field in fields if field.strip())
                devices.append(DeviceInfo(f"{prefix}{index}", description))
        return devices

    def open(self, name: str) -> None:
        if self._handle is not None:
            raise TransportError(f"{self._name} is already open")
        match = _NAME.fullmatch(name)
        if match is None:
            raise TransportError(f"cannot open {name}: the name is not tape<N> or changer<N>")
        handle = ctypes.c_void_p()
        detail = ctypes.c_uint32(0)
        ret = self._lib.tk_open(
            DEVICE_TYPES[match.group(1)],
            int(match.group(2)),
            ctypes.byref(handle),
            ctypes.byref(detail),
        )
        if ret != _OK:
            raise _failure(f"cannot open {name}", ret, detail.value)
        self._handle = handle
        self._name = name

    def close(self) -> None:
        if self._handle is not None:
            self._lib.tk_close(self._handle)
            self._handle = None

    def _execute(
        self, cdb: bytes, direction: Direction, data_out: bytes, data_in_len: int, timeout: float
    ) -> Result:
        if self._handle is None:
            raise TransportError("no device is open")
        if len(cdb) not in _CDB_LENGTHS:
            raise ValueError(f"IOKit takes a CDB of 6, 10, 12, or 16 bytes, not {len(cdb)}")
        if direction is Direction.OUT:
            data = ctypes.create_string_buffer(data_out, len(data_out))
        elif direction is Direction.IN:
            data = ctypes.create_string_buffer(data_in_len)
        else:
            data = None
        # IOKit reads a timeout of 0 as no timeout.
        timeout_ms = min(max(math.ceil(timeout * 1000), 1), _TIMEOUT_MS_MAX)
        status = ctypes.c_uint8(0)
        sense = ctypes.create_string_buffer(_SENSE_LEN)
        transferred = ctypes.c_uint64(0)
        detail = ctypes.c_uint32(0)
        ret = self._lib.tk_execute(
            self._handle,
            cdb,
            len(cdb),
            direction.value,
            data,
            len(data) if data is not None else 0,
            timeout_ms,
            ctypes.byref(status),
            sense,
            ctypes.byref(transferred),
            ctypes.byref(detail),
        )
        if ret != _OK:
            raise _failure(f"{self._name}: command 0x{cdb[0]:02X}", ret, detail.value)
        return Result(
            status.value,
            data.raw[: transferred.value] if direction is Direction.IN else b"",
            # IOKit fills the sense buffer only for CHECK CONDITION.
            sense.raw if status.value == CHECK_CONDITION else b"",
        )
