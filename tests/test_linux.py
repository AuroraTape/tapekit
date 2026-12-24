# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""The sg transport against a stand-in for the ioctl, and what Linux shows without a drive."""

import ctypes
import errno
import os
import sys

import pytest

from tapekit import Result, TransportError
from tapekit.linux import BLKSECTGET, SG_GET_VERSION_NUM, SG_IO, SGTransport, _SgIoHdr
from tapekit.sense import NOT_READY, fixed_sense
from tapekit.system import system_transport
from tapekit.transport import CHECK_CONDITION, GOOD

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs Linux")

INQUIRY = bytes([0x12, 0, 0, 0, 36, 0])


class Driver:
    """Stands in for the sg driver behind ``fcntl.ioctl``."""

    def __init__(self, version=30536, max_transfer=262144):
        self.version = version
        self.max_transfer = max_transfer
        self.result = Result(GOOD)
        self.host_status = 0
        self.driver_status = 0
        self.error = None  # errno of an SG_IO that fails
        self.seen = []  # one dict per SG_IO

    def __call__(self, fd, request, arg):
        if request == SG_GET_VERSION_NUM:
            if self.version is None:
                raise OSError(errno.ENOTTY, os.strerror(errno.ENOTTY))
            arg.value = self.version
        elif request == BLKSECTGET:
            if self.max_transfer is None:
                raise OSError(errno.ENOTTY, os.strerror(errno.ENOTTY))
            arg.value = self.max_transfer
        elif request == SG_IO:
            self.sg_io(arg)
        else:
            raise AssertionError(f"unexpected ioctl 0x{request:x}")
        return 0

    def sg_io(self, hdr):
        self.seen.append(
            {
                "interface_id": hdr.interface_id,
                "direction": hdr.dxfer_direction,
                "cdb": ctypes.string_at(hdr.cmdp, hdr.cmd_len),
                "dxfer_len": hdr.dxfer_len,
                "data_out": ctypes.string_at(hdr.dxferp, hdr.dxfer_len)
                if hdr.dxfer_direction == -2
                else b"",
                "mx_sb_len": hdr.mx_sb_len,
                "timeout": hdr.timeout,
            }
        )
        if self.error is not None:
            raise OSError(self.error, os.strerror(self.error))
        hdr.host_status = self.host_status
        hdr.driver_status = self.driver_status
        hdr.status = self.result.status
        if hdr.dxfer_direction == -3:
            data = self.result.data[: hdr.dxfer_len]
            ctypes.memmove(hdr.dxferp, data, len(data))
            hdr.resid = hdr.dxfer_len - len(data)
        sense = self.result.sense[: hdr.mx_sb_len]
        ctypes.memmove(hdr.sbp, sense, len(sense))
        hdr.sb_len_wr = len(sense)


@pytest.fixture
def node(tmp_path):
    """A file to open in place of an sg node."""
    path = tmp_path / "sg7"
    path.write_bytes(b"")
    return path


def opened(node, driver):
    transport = SGTransport(dev=node.parent, ioctl=driver)
    transport.open(str(node))
    return transport


def sysfs_entry(sysfs, node, device_type, vendor="IBM", model="ULT3580-TD6", rev="KAJ8"):
    device = sysfs / node / "device"
    device.mkdir(parents=True)
    for name, text in (("type", device_type), ("vendor", vendor), ("model", model), ("rev", rev)):
        if text is not None:
            (device / name).write_text(f"{text}\n")


def test_header_has_the_layout_of_the_kernel():
    # sizeof(struct sg_io_hdr) with 8-byte and with 4-byte pointers.
    assert ctypes.sizeof(_SgIoHdr) == {8: 88, 4: 64}[ctypes.sizeof(ctypes.c_void_p)]


def test_enumerate_lists_tape_drives_and_changers(tmp_path):
    sysfs = tmp_path / "scsi_generic"
    sysfs_entry(sysfs, "sg10", 1, model="ULT3580-HH5", rev="H976")
    sysfs_entry(sysfs, "sg0", 0, vendor="ATA", model="disk")
    sysfs_entry(sysfs, "sg2", 8, model="3573-TL", rev="F.11")
    sysfs_entry(sysfs, "sg1", "1")
    sysfs_entry(sysfs, "sg3", 1, vendor=None, model=None, rev=None)
    sysfs_entry(sysfs, "sg4", None)
    (sysfs / "power").mkdir()
    devices = SGTransport(sysfs=sysfs, dev=tmp_path / "dev").enumerate()
    dev = tmp_path / "dev"
    assert [(info.name, info.description) for info in devices] == [
        (f"{dev}/sg1", "IBM ULT3580-TD6 KAJ8 (tape drive)"),
        (f"{dev}/sg2", "IBM 3573-TL F.11 (medium changer)"),
        (f"{dev}/sg3", "(tape drive)"),
        (f"{dev}/sg10", "IBM ULT3580-HH5 H976 (tape drive)"),
    ]


def test_enumerate_without_the_sg_driver(tmp_path):
    assert SGTransport(sysfs=tmp_path / "missing").enumerate() == []


def test_open_takes_a_path_or_a_node_name(node):
    driver = Driver()
    for name in (str(node), "sg7"):
        with SGTransport(dev=node.parent, ioctl=driver) as transport:
            transport.open(name)
            assert transport.max_transfer == 262144
        assert transport.max_transfer is None


def test_open_missing_device(tmp_path):
    transport = SGTransport(dev=tmp_path, ioctl=Driver())
    with pytest.raises(TransportError, match="cannot open sg9: no such device"):
        transport.open("sg9")
    with pytest.raises(TransportError, match="without a name"):
        transport.open("")


def test_open_while_another_process_has_the_device(node, monkeypatch):
    def busy(path, flags):
        assert flags & os.O_EXCL and flags & os.O_NONBLOCK and flags & os.O_RDWR
        raise OSError(errno.EBUSY, os.strerror(errno.EBUSY))

    monkeypatch.setattr(os, "open", busy)
    with pytest.raises(TransportError, match="cannot open sg7: another process has the device"):
        SGTransport(dev=node.parent, ioctl=Driver()).open("sg7")


def test_open_without_permission(node, monkeypatch):
    def denied(path, flags):
        raise OSError(errno.EACCES, os.strerror(errno.EACCES))

    monkeypatch.setattr(os, "open", denied)
    with pytest.raises(TransportError, match="cannot open sg7: Permission denied"):
        SGTransport(dev=node.parent, ioctl=Driver()).open("sg7")


@pytest.mark.parametrize(
    "version, message", [(None, "is not an sg device"), (20136, "version 20136 has no SG_IO")]
)
def test_open_rejects_what_cannot_take_sg_io(node, monkeypatch, version, message):
    closed = []
    close = os.close
    monkeypatch.setattr(os, "close", lambda fd: (closed.append(fd), close(fd)))
    transport = SGTransport(dev=node.parent, ioctl=Driver(version=version))
    with pytest.raises(TransportError, match=message):
        transport.open("sg7")
    assert len(closed) == 1
    with pytest.raises(TransportError, match="no device is open"):
        transport.execute(INQUIRY, timeout=1)


def test_open_twice(node):
    with opened(node, Driver()) as transport:
        with pytest.raises(TransportError, match="is already open"):
            transport.open("sg7")


def test_no_transfer_limit_when_the_driver_gives_none(node):
    for limit in (None, 0):
        with opened(node, Driver(max_transfer=limit)) as transport:
            assert transport.max_transfer is None


def test_execute_data_in(node):
    driver = Driver()
    driver.result = Result(GOOD, data=b"abcdefgh")
    with opened(node, driver) as transport:
        result = transport.execute(INQUIRY, timeout=60, data_in_len=36)
    assert result == Result(GOOD, b"abcdefgh", b"")
    assert driver.seen == [
        {
            "interface_id": ord("S"),
            "direction": -3,
            "cdb": INQUIRY,
            "dxfer_len": 36,
            "data_out": b"",
            "mx_sb_len": 96,
            "timeout": 60000,
        }
    ]


def test_execute_data_out(node):
    driver = Driver()
    with opened(node, driver) as transport:
        cdb = bytes([0x3B, 0x07, 0, 0, 0, 0, 0, 0, 4, 0])
        result = transport.execute(cdb, timeout=0.0004, data_out=b"\x00\x01\x02\x03")
    assert result == Result(GOOD)
    assert driver.seen[0]["direction"] == -2
    assert driver.seen[0]["data_out"] == b"\x00\x01\x02\x03"
    assert driver.seen[0]["timeout"] == 1


def test_execute_without_data(node):
    driver = Driver()
    with opened(node, driver) as transport:
        assert transport.execute(bytes(6), timeout=1.5) == Result(GOOD)
    assert driver.seen[0]["direction"] == -1
    assert driver.seen[0]["dxfer_len"] == 0
    assert driver.seen[0]["timeout"] == 1500


def test_execute_returns_check_condition_with_its_sense_data(node):
    sense = fixed_sense(NOT_READY, 0x3A, 0x00)
    driver = Driver()
    driver.result = Result(CHECK_CONDITION, sense=sense)
    driver.driver_status = 0x08
    with opened(node, driver) as transport:
        assert transport.execute(bytes(6), timeout=1) == Result(CHECK_CONDITION, b"", sense)


@pytest.mark.parametrize(
    "host_status, driver_status, message",
    [
        (0x03, 0, "sg7: command 0x12: the command timed out"),
        (0x01, 0, "sg7: command 0x12: the device could not be reached"),
        (0x7F, 0, "sg7: command 0x12: host status 0x7f"),
        (0, 0x06, "sg7: command 0x12: the command timed out"),
        (0, 0x04, "sg7: command 0x12: driver status 0x04"),
    ],
)
def test_execute_raises_when_the_command_was_not_completed(
    node, host_status, driver_status, message
):
    driver = Driver()
    driver.host_status = host_status
    driver.driver_status = driver_status
    transport = SGTransport(dev=node.parent, ioctl=driver)
    transport.open("sg7")
    with transport:
        with pytest.raises(TransportError, match=f"^{message}$"):
            transport.execute(INQUIRY, timeout=1, data_in_len=36)


def test_execute_raises_when_the_ioctl_fails(node):
    driver = Driver()
    driver.error = errno.ENODEV
    with opened(node, driver) as transport:
        with pytest.raises(TransportError, match=f"command 0x12: {os.strerror(errno.ENODEV)}"):
            transport.execute(INQUIRY, timeout=1, data_in_len=36)


def test_execute_rejects_a_cdb_that_does_not_fit_the_header(node):
    with opened(node, Driver()) as transport:
        with pytest.raises(ValueError, match="up to 255 bytes"):
            transport.execute(bytes(256), timeout=1)


def test_execute_without_open():
    with SGTransport() as transport:
        with pytest.raises(TransportError, match="no device is open"):
            transport.execute(bytes(6), timeout=1)


@linux_only
def test_system_transport_is_the_sg_transport():
    assert isinstance(system_transport(), SGTransport)


@linux_only
def test_open_refuses_a_device_that_is_not_an_sg_node():
    with pytest.raises(TransportError, match="/dev/null is not an sg device"):
        SGTransport().open("/dev/null")


@linux_only
def test_enumerate_names_sg_nodes():
    for info in SGTransport().enumerate():
        assert info.name.startswith("/dev/sg")
        assert info.description.endswith(("(tape drive)", "(medium changer)"))
