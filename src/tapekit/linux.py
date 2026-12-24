# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""The transport for Linux, over the SCSI generic (sg) driver.

Commands go through the SG_IO ioctl of an sg device node, called with
``fcntl.ioctl``. Devices are named by that node: ``/dev/sg3``, or ``sg3`` for
short. ``enumerate`` reads sysfs and lists the nodes of the tape drives and
the medium changers.

``open`` asks the sg driver for exclusive access to the node, so it raises
TransportError while another process, such as a mounted altfs, has the node
open. A process that uses the drive through its st node (``/dev/nst0``) does
not hold the sg node and is not noticed.

Opening a node needs read and write permission on it, which usually means
running as root.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import math
import os
import re
from pathlib import Path
from typing import Callable

from .errors import TransportError
from .transport import DeviceInfo, Direction, Result, Transport

SYSFS = Path("/sys/class/scsi_generic")
DEV = Path("/dev")

# Peripheral device types, with what ``enumerate`` calls them.
DEVICE_TYPES = {0x01: "tape drive", 0x08: "medium changer"}

# ioctl requests (scsi/sg.h, linux/fs.h).
SG_GET_VERSION_NUM = 0x2282
SG_IO = 0x2285
# On an sg node BLKSECTGET gives the largest transfer of the host path in
# bytes. On block devices it counts sectors.
BLKSECTGET = 0x1267

_SG_DXFER = {Direction.NONE: -1, Direction.OUT: -2, Direction.IN: -3}
_SG_VERSION_MIN = 30000  # the first sg driver with SG_IO

_SENSE_LEN = 96
_CDB_LEN_MAX = 255
_TIMEOUT_MS_MAX = 0xFFFFFFFF

# Host status values of a command the device did not complete (scsi/scsi_status.h).
_HOST_FAILURES = {
    0x01: "the device could not be reached",
    0x02: "the bus stayed busy",
    0x03: "the command timed out",
    0x04: "the device is not responding",
    0x05: "the command was aborted",
    0x06: "the host adapter reported a parity error",
    0x07: "the host adapter reported an error",
    0x08: "the bus or the device was reset",
    0x0E: "the transport was disrupted",
    0x0F: "the transport failed",
}

# Driver status: the low four bits say what happened. Older kernels set them;
# recent ones only set DRIVER_SENSE.
_DRIVER_MASK = 0x0F
_DRIVER_TIMEOUT = 0x06
_DRIVER_SENSE = 0x08

_NODE = re.compile(r"sg(0|[1-9][0-9]*)")


class _SgIoHdr(ctypes.Structure):
    """``struct sg_io_hdr`` of scsi/sg.h."""

    _fields_ = [
        ("interface_id", ctypes.c_int),
        ("dxfer_direction", ctypes.c_int),
        ("cmd_len", ctypes.c_ubyte),
        ("mx_sb_len", ctypes.c_ubyte),
        ("iovec_count", ctypes.c_ushort),
        ("dxfer_len", ctypes.c_uint),
        ("dxferp", ctypes.c_void_p),
        ("cmdp", ctypes.c_void_p),
        ("sbp", ctypes.c_void_p),
        ("timeout", ctypes.c_uint),  # milliseconds
        ("flags", ctypes.c_uint),
        ("pack_id", ctypes.c_int),
        ("usr_ptr", ctypes.c_void_p),
        ("status", ctypes.c_ubyte),
        ("masked_status", ctypes.c_ubyte),
        ("msg_status", ctypes.c_ubyte),
        ("sb_len_wr", ctypes.c_ubyte),
        ("host_status", ctypes.c_ushort),
        ("driver_status", ctypes.c_ushort),
        ("resid", ctypes.c_int),
        ("duration", ctypes.c_uint),
        ("info", ctypes.c_uint),
    ]


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


class SGTransport(Transport):
    """Sends CDBs through the SG_IO ioctl of the sg driver.

    ``sysfs``, ``dev``, and ``ioctl`` are where the transport finds the sg
    nodes and how it calls them. Tests replace them.
    """

    def __init__(
        self,
        sysfs: Path = SYSFS,
        dev: Path = DEV,
        ioctl: Callable[..., object] = fcntl.ioctl,
    ) -> None:
        self._sysfs = sysfs
        self._dev = dev
        self._ioctl = ioctl
        self._fd: int | None = None
        self._name = ""

    def enumerate(self) -> list[DeviceInfo]:
        try:
            nodes = [entry.name for entry in self._sysfs.iterdir() if _NODE.fullmatch(entry.name)]
        except OSError:
            return []  # the sg driver is not loaded
        devices = []
        for node in sorted(nodes, key=lambda node: int(node[2:])):
            device = self._sysfs / node / "device"
            try:
                kind = DEVICE_TYPES[int(_read(device / "type"))]
            except (KeyError, ValueError):
                continue
            words = [_read(device / name) for name in ("vendor", "model", "rev")]
            description = " ".join(word for word in words if word)
            devices.append(DeviceInfo(str(self._dev / node), f"{description} ({kind})".lstrip()))
        return devices

    def open(self, name: str) -> None:
        if self._fd is not None:
            raise TransportError(f"{self._name} is already open")
        if not name:
            raise TransportError("cannot open a device without a name")
        path = name if "/" in name else str(self._dev / name)
        try:
            # With O_NONBLOCK the open fails instead of waiting for the node.
            fd = os.open(path, os.O_RDWR | os.O_EXCL | os.O_NONBLOCK)
        except FileNotFoundError as e:
            raise TransportError(f"cannot open {name}: no such device") from e
        except OSError as e:
            reason = "another process has the device" if e.errno == errno.EBUSY else e.strerror
            raise TransportError(f"cannot open {name}: {reason}") from e
        try:
            version = ctypes.c_int(0)
            try:
                self._ioctl(fd, SG_GET_VERSION_NUM, version)
            except OSError as e:
                raise TransportError(f"cannot open {name}: {path} is not an sg device") from e
            if version.value < _SG_VERSION_MIN:
                raise TransportError(
                    f"cannot open {name}: sg driver version {version.value} has no SG_IO"
                )
            os.set_blocking(fd, True)
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        self._name = name
        self.max_transfer = self._max_transfer(fd)

    def _max_transfer(self, fd: int) -> int | None:
        limit = ctypes.c_int(0)
        try:
            self._ioctl(fd, BLKSECTGET, limit)
        except OSError:
            return None
        return limit.value if limit.value > 0 else None

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
            self.max_transfer = None

    def _execute(
        self, cdb: bytes, direction: Direction, data_out: bytes, data_in_len: int, timeout: float
    ) -> Result:
        if self._fd is None:
            raise TransportError("no device is open")
        if len(cdb) > _CDB_LEN_MAX:
            raise ValueError(f"SG_IO takes a CDB of up to {_CDB_LEN_MAX} bytes, not {len(cdb)}")
        command = ctypes.create_string_buffer(cdb, len(cdb))
        sense = ctypes.create_string_buffer(_SENSE_LEN)
        if direction is Direction.OUT:
            data = ctypes.create_string_buffer(data_out, len(data_out))
        elif direction is Direction.IN:
            data = ctypes.create_string_buffer(data_in_len)
        else:
            data = None

        hdr = _SgIoHdr()
        hdr.interface_id = ord("S")
        hdr.dxfer_direction = _SG_DXFER[direction]
        hdr.cmd_len = len(cdb)
        hdr.cmdp = ctypes.addressof(command)
        hdr.mx_sb_len = len(sense)
        hdr.sbp = ctypes.addressof(sense)
        if data is not None:
            hdr.dxfer_len = len(data)
            hdr.dxferp = ctypes.addressof(data)
        # The kernel reads a timeout of 0 as its own default.
        hdr.timeout = min(max(math.ceil(timeout * 1000), 1), _TIMEOUT_MS_MAX)

        action = f"{self._name}: command 0x{cdb[0]:02X}"
        try:
            self._ioctl(self._fd, SG_IO, hdr)
        except OSError as e:
            raise TransportError(f"{action}: {e.strerror}") from e
        if hdr.host_status:
            reason = _HOST_FAILURES.get(hdr.host_status, f"host status 0x{hdr.host_status:02x}")
            raise TransportError(f"{action}: {reason}")
        driver = hdr.driver_status & _DRIVER_MASK
        if driver == _DRIVER_TIMEOUT:
            raise TransportError(f"{action}: the command timed out")
        if driver not in (0, _DRIVER_SENSE):
            raise TransportError(f"{action}: driver status 0x{hdr.driver_status:02x}")

        received = b""
        if direction is Direction.IN:
            received = data.raw[: max(data_in_len - max(hdr.resid, 0), 0)]
        return Result(hdr.status, received, sense.raw[: hdr.sb_len_wr])
