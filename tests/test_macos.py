# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""What can be checked without a drive: the library loads and reports absence."""

import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="IOKit exists only on macOS")

if sys.platform == "darwin":
    from tapekit import TransportError
    from tapekit.macos import _DELIVERY, _IOKIT, DEVICE_TYPES, IOKitTransport, _failure
    from tapekit.transport import Direction


def test_constants_match_the_c_source():
    source = (Path(__file__).parent.parent / "native/macos/tapekit_iokit.c").read_text()
    defines = {
        name: int(value) for name, value in re.findall(r"#define TK_(\w+)\s+(-?\d+)", source)
    }
    import tapekit.macos as macos

    for name in ("OK", "NO_DEVICE", "BUSY", "IOKIT", "NO_MEMORY", "ARGUMENT", "DELIVERY"):
        assert getattr(macos, f"_{name}") == defines[name]
    for direction in Direction:
        assert direction.value == defines[f"DIRECTION_{direction.name}"]


def test_enumerate_names_devices_by_type_and_index():
    devices = IOKitTransport().enumerate()
    for prefix in DEVICE_TYPES:
        names = [info.name for info in devices if info.name.startswith(prefix)]
        assert names == [f"{prefix}{index}" for index in range(len(names))]


def test_open_missing_device():
    with pytest.raises(TransportError, match="cannot open tape4096: no such device"):
        IOKitTransport().open("tape4096")


@pytest.mark.parametrize("name", ["", "0", "tape", "tape01", "tape-1", "disk0", "tape0 "])
def test_open_rejects_other_names(name):
    with pytest.raises(TransportError, match="not tape<N> or changer<N>"):
        IOKitTransport().open(name)


def test_execute_without_open():
    with IOKitTransport() as transport:
        with pytest.raises(TransportError, match="no device is open"):
            transport.execute(bytes(6), timeout=1)


def test_missing_library(tmp_path):
    with pytest.raises(TransportError, match="cannot load"):
        IOKitTransport(tmp_path / "missing.dylib")


def test_failure_messages():
    assert str(_failure("tape0: command 0x12", _DELIVERY, 0x01)) == (
        "tape0: command 0x12: the command timed out"
    )
    assert "task status 0x7f" in str(_failure("x", _DELIVERY, 0x7F))
    assert str(_failure("cannot open tape0", _IOKIT, 0xE00002C2)) == (
        "cannot open tape0: IOKit error 0xe00002c2"
    )


@pytest.mark.parametrize(
    "kwargs", [{}, {"data_in_len": 36}, {"data_out": b"\x01\x02"}], ids=["none", "in", "out"]
)
def test_execute_passes_its_arguments_to_the_library(kwargs):
    import ctypes

    transport = IOKitTransport()
    # A null handle: the library checks it after ctypes has converted every argument.
    transport._handle = ctypes.c_void_p()
    transport._name = "tape0"
    with pytest.raises(TransportError, match=r"tape0: command 0x12: error -5$"):
        transport.execute(bytes([0x12, 0, 0, 0, 36, 0]), timeout=1.5, **kwargs)
    transport._handle = None


def test_execute_rejects_a_cdb_length_iokit_cannot_send():
    import ctypes

    transport = IOKitTransport()
    transport._handle = ctypes.c_void_p()
    with pytest.raises(ValueError, match="6, 10, 12, or 16"):
        transport.execute(bytes(7), timeout=1)
    transport._handle = None
