# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
import io
from datetime import datetime

import pytest
from drives import IBMDrive, standard_data

from tapekit import ResponseError, ScsiError, TransportError, UnsupportedError
from tapekit.commands import inquiry, read_buffer
from tapekit.dump import DumpError, dump_buffer_id, dump_present, read_dump, take_dumps
from tapekit.fake import FakeTransport

NOW = datetime(2026, 12, 25, 9, 30, 5)
KEPT = bytes(range(256)) * 40  # 10240 bytes
FORCED = b"forced!!" * 3


def opened(device):
    transport = FakeTransport({"tape0": device})
    transport.open("tape0")
    return transport


def read_offsets(device):
    """The offset and length of each READ BUFFER for data, as sent."""
    return [
        (int.from_bytes(call.cdb[3:6], "big"), call.data_in_len)
        for call in device.calls
        if call.cdb[0] == 0x3C and call.cdb[1] == 0x02
    ]


@pytest.mark.parametrize(
    "product, buffer_id",
    [(b"ULTRIUM-HH5", 0x01), (b"ULT3580-TD9", 0x01), (b"03592E08", 0x00), (b"0359260F", 0x00)],
)
def test_dump_buffer_id(product, buffer_id):
    assert dump_buffer_id(inquiry.parse_standard(standard_data(product=product))) == buffer_id


@pytest.mark.parametrize(
    "kwargs", [{"vendor": b"HP", "product": b"Ultrium 5-SCSI"}, {"device_type": 0x08}]
)
def test_dump_buffer_id_of_other_devices(kwargs):
    with pytest.raises(UnsupportedError, match="IBM tape drives"):
        dump_buffer_id(inquiry.parse_standard(standard_data(**kwargs)))


def test_dump_present():
    assert dump_present(opened(IBMDrive(dump=KEPT)))
    assert not dump_present(opened(IBMDrive()))


def test_dump_present_needs_byte_21():
    device = IBMDrive()
    device.on(0x03, bytes(18))
    with pytest.raises(ResponseError, match="18 bytes"):
        dump_present(opened(device))


def test_read_dump_in_chunks():
    device = IBMDrive(dump=KEPT)
    out = io.BytesIO()
    assert read_dump(opened(device), 0x01, out, chunk_size=4096) == len(KEPT)
    assert out.getvalue() == KEPT
    assert read_offsets(device) == [(0, 4096), (4096, 4096), (8192, 2048)]


def test_read_dump_keeps_to_the_transfer_limit_of_the_transport():
    device = IBMDrive(dump=KEPT)
    transport = opened(device)
    transport.max_transfer = 8192
    out = io.BytesIO()
    read_dump(transport, 0x01, out)
    assert out.getvalue() == KEPT
    assert read_offsets(device) == [(0, 8192), (8192, 2048)]


def test_read_dump_rounds_the_chunk_to_the_offset_boundary():
    device = IBMDrive(dump=KEPT)
    out = io.BytesIO()
    read_dump(opened(device), 0x01, out, chunk_size=4099)
    assert out.getvalue() == KEPT
    assert read_offsets(device)[:2] == [(0, 4096), (4096, 4096)]


def test_read_dump_with_shifted_offsets():
    # Offset boundary 0x86: capacity and offsets count units of 64 bytes.
    device = IBMDrive(dump=KEPT, offset_boundary=0x86)
    out = io.BytesIO()
    assert read_dump(opened(device), 0x01, out, chunk_size=4096) == len(KEPT)
    assert out.getvalue() == KEPT
    assert read_offsets(device) == [(0, 4096), (64, 4096), (128, 2048)]


def test_read_dump_from_a_buffer_without_offsets():
    device = IBMDrive(dump=KEPT, offset_boundary=0xFF)
    out = io.BytesIO()
    read_dump(opened(device), 0x01, out, chunk_size=4096)
    assert out.getvalue() == KEPT
    assert read_offsets(device) == [(0, len(KEPT))]


def test_read_dump_chunk_smaller_than_the_offset_boundary():
    with pytest.raises(ValueError, match="offset boundary of 4 bytes"):
        read_dump(opened(IBMDrive(dump=KEPT)), 0x01, io.BytesIO(), chunk_size=3)


def test_read_dump_empty_buffer():
    with pytest.raises(DumpError, match="empty dump buffer"):
        read_dump(opened(IBMDrive()), 0x01, io.BytesIO())


def test_read_dump_short_read():
    device = IBMDrive(dump=KEPT)

    def one_byte_short(cdb, data_out):
        data = device.read_buffer(cdb, data_out)
        return data[:-1] if cdb[1] == 0x02 else data

    device.on(0x3C, one_byte_short)
    with pytest.raises(ResponseError, match="at offset 0 returned 4095 of 4096 bytes"):
        read_dump(opened(device), 0x01, io.BytesIO(), chunk_size=4096)


def test_take_dumps_saves_the_kept_dump_before_forcing(tmp_path):
    device = IBMDrive(dump=KEPT, forced_dump=FORCED)
    paths = list(take_dumps(opened(device), tmp_path, now=NOW))
    assert paths == [
        tmp_path / "tapekit_1068000073_20261225_093005.dmp",
        tmp_path / "tapekit_1068000073_20261225_093005_f.dmp",
    ]
    assert paths[0].read_bytes() == KEPT
    assert paths[1].read_bytes() == FORCED
    assert sorted(tmp_path.iterdir()) == sorted(paths)
    # INQUIRY twice, REQUEST SENSE, the kept dump, SEND DIAGNOSTIC, the forced dump
    assert device.opcodes() == [0x12, 0x12, 0x03, 0x3C, 0x3C, 0x1D, 0x3C, 0x3C]


def test_take_dumps_does_not_read_a_dump_that_is_not_present(tmp_path):
    device = IBMDrive(forced_dump=FORCED)
    paths = list(take_dumps(opened(device), tmp_path, now=NOW))
    assert [path.name for path in paths] == ["tapekit_1068000073_20261225_093005_f.dmp"]
    assert paths[0].read_bytes() == FORCED
    assert device.opcodes() == [0x12, 0x12, 0x03, 0x1D, 0x3C, 0x3C]


def test_take_dumps_without_forcing(tmp_path):
    device = IBMDrive(dump=KEPT)
    paths = list(take_dumps(opened(device), tmp_path, force=False, now=NOW))
    assert [path.name for path in paths] == ["tapekit_1068000073_20261225_093005.dmp"]
    assert 0x1D not in device.opcodes()


def test_take_dumps_without_forcing_and_without_a_dump(tmp_path):
    device = IBMDrive()
    assert list(take_dumps(opened(device), tmp_path, force=False, now=NOW)) == []
    assert device.opcodes() == [0x12, 0x12, 0x03]
    assert list(tmp_path.iterdir()) == []


def test_take_dumps_uses_the_enterprise_buffer(tmp_path):
    device = IBMDrive(dump=KEPT, standard=standard_data(product=b"03592E08"))
    device.dump_buffer_id = 0x00
    paths = list(take_dumps(opened(device), tmp_path, force=False, now=NOW))
    assert paths[0].read_bytes() == KEPT


def test_take_dumps_refuses_other_drives_before_sending_anything_else(tmp_path):
    device = IBMDrive(dump=KEPT, standard=standard_data(vendor=b"HP", product=b"Ultrium 5-SCSI"))
    with pytest.raises(UnsupportedError):
        list(take_dumps(opened(device), tmp_path, now=NOW))
    assert device.opcodes() == [0x12]


def test_take_dumps_makes_the_serial_number_safe_for_a_file_name(tmp_path):
    device = IBMDrive(dump=KEPT, pages={0x80: b"\x01\x80\x00\x06../a b"})
    paths = list(take_dumps(opened(device), tmp_path, force=False, now=NOW))
    assert [path.name for path in paths] == ["tapekit____a_b_20261225_093005.dmp"]


def test_failed_forced_dump_keeps_the_first_file_and_no_partial_file(tmp_path):
    device = IBMDrive(dump=KEPT, forced_dump=KEPT)

    def time_out_after_the_first_forced_chunk(cdb, data_out):
        if 0x1D in device.opcodes() and cdb[1] == 0x02 and cdb[3:6] != bytes(3):
            raise TransportError("the command timed out")
        return device.read_buffer(cdb, data_out)

    device.on(0x3C, time_out_after_the_first_forced_chunk)
    dumps = take_dumps(opened(device), tmp_path, chunk_size=4096, now=NOW)
    first = next(dumps)
    with pytest.raises(TransportError, match="timed out"):
        next(dumps)
    assert first.read_bytes() == KEPT
    assert list(tmp_path.iterdir()) == [first]


def test_failed_force_reports_the_scsi_error(tmp_path):
    device = IBMDrive()
    del device._handlers[0x1D]
    with pytest.raises(ScsiError, match="^SEND DIAGNOSTIC failed"):
        list(take_dumps(opened(device), tmp_path, now=NOW))
    assert list(tmp_path.iterdir()) == []


def test_read_dump_uses_the_read_buffer_timeout():
    device = IBMDrive(dump=KEPT)
    read_dump(opened(device), 0x01, io.BytesIO())
    assert {call.timeout for call in device.calls} == {read_buffer.TIMEOUT}
