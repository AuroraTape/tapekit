# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""The commands other than INQUIRY."""

import pytest

from tapekit import ResponseError, ScsiError
from tapekit.commands import read_buffer, request_sense, send_diagnostic, write_buffer
from tapekit.commands import test_unit_ready as tur
from tapekit.fake import FakeDevice, FakeTransport


@pytest.fixture
def device():
    return FakeDevice()


@pytest.fixture
def transport(device):
    transport = FakeTransport({"tape0": device})
    transport.open("tape0")
    return transport


def test_read_buffer_cdb():
    assert read_buffer.build_cdb(0x02, 0x01, 0x080000, 0x040000) == bytes(
        [0x3C, 0x02, 0x01, 0x08, 0x00, 0x00, 0x04, 0x00, 0x00, 0x00]
    )


@pytest.mark.parametrize(
    "args", [(0x20, 0, 0, 0), (2, 0x100, 0, 0), (2, 1, 0x1000000, 0), (2, 1, 0, 0x1000000)]
)
def test_read_buffer_cdb_rejects_bad_arguments(args):
    with pytest.raises(ValueError):
        read_buffer.build_cdb(*args)


@pytest.mark.parametrize(
    "boundary, capacity, size, alignment",
    [
        (0x00, 100, 100, 1),
        (0x02, 0x300000, 0x300000, 4),
        (0x86, 0x100000, 0x4000000, 64),  # shifted by 6 bits: 64 MiB
        (0xFF, 64, 64, None),
    ],
)
def test_descriptor(boundary, capacity, size, alignment):
    descriptor = read_buffer.Descriptor(boundary, capacity)
    assert (descriptor.size, descriptor.alignment) == (size, alignment)


def test_descriptor_offset_field():
    assert read_buffer.Descriptor(0x02, 100).offset_field(8) == 8
    assert read_buffer.Descriptor(0x86, 100).offset_field(128) == 2
    assert read_buffer.Descriptor(0xFF, 100).offset_field(0) == 0
    for descriptor, offset in [((0x02, 100), 6), ((0x86, 100), 32), ((0xFF, 100), 4)]:
        with pytest.raises(ValueError):
            read_buffer.Descriptor(*descriptor).offset_field(offset)


def test_read_descriptor(device, transport):
    device.on(0x3C, bytes([0x02, 0x30, 0x00, 0x00]))
    assert read_buffer.read_descriptor(transport, 0x01) == read_buffer.Descriptor(0x02, 0x300000)
    assert device.calls == [(read_buffer.build_cdb(3, 1, 0, 4), b"", 4, read_buffer.TIMEOUT)]


def test_read_descriptor_too_short(device, transport):
    device.on(0x3C, b"\x02\x30")
    with pytest.raises(ResponseError, match="2 bytes"):
        read_buffer.read_descriptor(transport, 0x01)


def test_read_data(device, transport):
    device.on(0x3C, b"abcdefgh")
    assert read_buffer.read_data(transport, 0x01, 16, 8) == b"abcdefgh"
    assert device.calls == [(read_buffer.build_cdb(2, 1, 16, 8), b"", 8, read_buffer.TIMEOUT)]


def test_read_buffer_error_names_the_command(transport):
    with pytest.raises(ScsiError, match="^READ BUFFER failed"):
        read_buffer.read_data(transport, 0x01, 0, 8)


def test_send_diagnostic(device, transport):
    device.on(0x1D, b"")
    send_diagnostic.send_diagnostic(transport, b"\x80\x00\x00\x04\x01\x60\x00\x00")
    assert device.calls == [
        (
            bytes([0x1D, 0x10, 0x00, 0x00, 0x08, 0x00]),
            b"\x80\x00\x00\x04\x01\x60\x00\x00",
            0,
            send_diagnostic.TIMEOUT,
        )
    ]


def test_send_diagnostic_cdb_without_page_format():
    assert send_diagnostic.build_cdb(0x0123, pf=False) == bytes([0x1D, 0, 0, 0x01, 0x23, 0])
    with pytest.raises(ValueError):
        send_diagnostic.build_cdb(0x10000)


def test_request_sense(device, transport):
    device.on(0x03, bytes(range(96)))
    assert request_sense.request_sense(transport) == bytes(range(96))
    assert device.calls == [(bytes([0x03, 0, 0, 0, 96, 0]), b"", 96, request_sense.TIMEOUT)]
    with pytest.raises(ValueError):
        request_sense.build_cdb(256)


def test_write_buffer(device, transport):
    device.on(0x3B, b"")
    write_buffer.write_buffer(transport, 0x07, 0x00, 0x010000, b"\xaa" * 8)
    assert device.calls == [
        (
            bytes([0x3B, 0x07, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x08, 0x00]),
            b"\xaa" * 8,
            0,
            write_buffer.TIMEOUT,
        )
    ]


@pytest.mark.parametrize(
    "args", [(0x20, 0, 0, 0), (7, 0x100, 0, 0), (7, 0, 0x1000000, 0), (7, 0, 0, 0x1000000)]
)
def test_write_buffer_cdb_rejects_bad_arguments(args):
    with pytest.raises(ValueError):
        write_buffer.build_cdb(*args)


def test_test_unit_ready(device, transport):
    device.on(0x00, b"")
    tur.test_unit_ready(transport)
    assert device.calls == [(bytes(6), b"", 0, tur.TIMEOUT)]


def test_test_unit_ready_not_ready(transport):
    with pytest.raises(ScsiError, match="^TEST UNIT READY failed"):
        tur.test_unit_ready(transport)
