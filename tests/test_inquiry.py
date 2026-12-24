# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
import pytest
from drives import Drive, standard_data, vpd_page

from tapekit import ResponseError, Result, ScsiError
from tapekit.commands import inquiry as inq
from tapekit.fake import FakeDevice, FakeTransport
from tapekit.transport import BUSY


def opened(device):
    transport = FakeTransport({"tape0": device})
    transport.open("tape0")
    return transport


def test_build_cdb():
    assert inq.build_cdb(255) == bytes([0x12, 0x00, 0x00, 0x00, 0xFF, 0x00])
    assert inq.build_cdb(0x1234, evpd=True, page=0x80) == bytes([0x12, 0x01, 0x80, 0x12, 0x34, 0])
    assert inq.build_cdb(4, evpd=True) == bytes([0x12, 0x01, 0x00, 0x00, 0x04, 0x00])


@pytest.mark.parametrize(
    "args, kwargs",
    [
        ((-1,), {}),
        ((0x10000,), {}),
        ((255,), {"page": 0x80}),
        ((255,), {"evpd": True, "page": 256}),
    ],
)
def test_build_cdb_rejects_bad_arguments(args, kwargs):
    with pytest.raises(ValueError):
        inq.build_cdb(*args, **kwargs)


def test_parse_standard():
    info = inq.parse_standard(standard_data())
    assert info.peripheral_qualifier == 0
    assert info.device_type == inq.DEVICE_TYPE_TAPE
    assert info.removable
    assert info.version == 0x06
    assert (info.vendor, info.product, info.revision) == ("IBM", "ULTRIUM-HH5", "H976")
    assert info.raw == standard_data()


def test_parse_standard_peripheral_byte():
    data = bytearray(standard_data(device_type=inq.DEVICE_TYPE_CHANGER))
    data[0] |= 0x20  # peripheral qualifier 1
    info = inq.parse_standard(bytes(data))
    assert (info.peripheral_qualifier, info.device_type) == (1, inq.DEVICE_TYPE_CHANGER)


def test_parse_standard_text_fields():
    data = standard_data(vendor=b"HP\0\0", product=b"Ultrium 5-SCSI", revision=b"Z6\xffD")
    info = inq.parse_standard(data)
    assert (info.vendor, info.product, info.revision) == ("HP", "Ultrium 5-SCSI", "Z6�D")


def test_parse_standard_too_short():
    with pytest.raises(ResponseError, match="35 bytes"):
        inq.parse_standard(standard_data()[:35])


def test_inquiry():
    device = Drive()
    info = inq.inquiry(opened(device))
    assert (info.vendor, info.product, info.revision) == ("IBM", "ULTRIUM-HH5", "H976")
    assert device.calls == [(inq.build_cdb(255), b"", 255, inq.TIMEOUT)]


def test_inquiry_timeout_is_passed_on():
    device = Drive()
    inq.inquiry(opened(device), timeout=5)
    assert device.calls[0].timeout == 5


def test_inquiry_scsi_error():
    device = FakeDevice()
    device.on(inq.OPCODE, Result(BUSY))
    with pytest.raises(ScsiError, match=r"INQUIRY failed: BUSY \(0x08\)$") as excinfo:
        inq.inquiry(opened(device))
    assert excinfo.value.sense is None
    assert excinfo.value.cdb == inq.build_cdb(255)


def test_inquiry_vpd():
    device = Drive(pages={0x80: vpd_page(0x80, b"1068000073")})
    assert inq.inquiry_vpd(opened(device), 0x80) == b"1068000073"
    assert device.calls == [(inq.build_cdb(255, evpd=True, page=0x80), b"", 255, inq.TIMEOUT)]


def test_inquiry_vpd_longer_than_the_first_request():
    body = bytes(range(256)) + b"tail"
    device = Drive(pages={0x83: vpd_page(0x83, body)})
    assert inq.inquiry_vpd(opened(device), 0x83) == body
    assert [call.data_in_len for call in device.calls] == [255, 4 + len(body)]
    assert device.calls[1].cdb == inq.build_cdb(4 + len(body), evpd=True, page=0x83)


def test_inquiry_vpd_unsupported_page():
    with pytest.raises(ScsiError) as excinfo:
        inq.inquiry_vpd(opened(Drive()), 0xB0)
    assert str(excinfo.value) == (
        "INQUIRY page 0xB0 failed: CHECK CONDITION (0x02), sense ILLEGAL REQUEST (5/24/00)"
    )
    assert excinfo.value.sense.asc == 0x24


@pytest.mark.parametrize(
    "data, message",
    [
        (b"\x01\x80", "shorter than its header"),
        (vpd_page(0x83, b"abc"), "received page 0x83"),
        (vpd_page(0x80, b"1068000073")[:-1], "truncated: 13 of 14 bytes"),
    ],
)
def test_inquiry_vpd_bad_response(data, message):
    with pytest.raises(ResponseError, match=message):
        inq.inquiry_vpd(opened(Drive(pages={0x80: data})), 0x80)


def test_unit_serial_number():
    device = Drive(pages={0x80: vpd_page(0x80, b"1068000073  ")})
    assert inq.unit_serial_number(opened(device)) == "1068000073"
    device = Drive(pages={0x80: vpd_page(0x80, b"      beaf11")})
    assert inq.unit_serial_number(opened(device)) == "beaf11"
