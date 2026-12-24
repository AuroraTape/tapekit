# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
import pytest

from tapekit import Result, TransportError, parse_sense
from tapekit.fake import FakeDevice, FakeTransport
from tapekit.sense import ILLEGAL_REQUEST, NOT_READY, fixed_sense
from tapekit.transport import CHECK_CONDITION, GOOD

TUR = bytes(6)
READ_BUFFER = bytes([0x3C, 0x02, 0, 0, 0, 0, 0, 0, 8, 0])
WRITE_BUFFER = bytes([0x3B, 0x05, 0, 0, 0, 0, 0, 0, 4, 0])


@pytest.fixture
def device():
    return FakeDevice()


@pytest.fixture
def transport(device):
    with FakeTransport({"tape0": device}) as transport:
        transport.open("tape0")
        yield transport


def test_enumerate(device):
    transport = FakeTransport({"tape0": device, "tape1": FakeDevice()})
    assert [info.name for info in transport.enumerate()] == ["tape0", "tape1"]


def test_open_unknown_device(device):
    with pytest.raises(TransportError, match="no such device"):
        FakeTransport({"tape0": device}).open("tape9")


def test_open_twice(transport):
    with pytest.raises(TransportError, match="already open"):
        transport.open("tape0")


def test_execute_after_close(device):
    transport = FakeTransport({"tape0": device})
    transport.open("tape0")
    transport.close()
    transport.close()
    with pytest.raises(TransportError, match="no device is open"):
        transport.execute(TUR, timeout=1)


def test_context_manager_closes(device):
    with FakeTransport({"tape0": device}) as transport:
        transport.open("tape0")
    with pytest.raises(TransportError):
        transport.execute(TUR, timeout=1)


def test_bytes_response(device, transport):
    device.on(0x3C, b"12345678")
    assert transport.execute(READ_BUFFER, timeout=5, data_in_len=8) == Result(GOOD, b"12345678")


def test_response_is_cut_to_the_requested_length(device, transport):
    device.on(0x3C, b"12345678")
    assert transport.execute(READ_BUFFER, timeout=5, data_in_len=3).data == b"123"


def test_result_response(device, transport):
    not_ready = Result(CHECK_CONDITION, sense=fixed_sense(NOT_READY, 0x3A, 0x00))
    device.on(0x00, not_ready)
    assert transport.execute(TUR, timeout=1) == not_ready


def test_function_response_receives_cdb_and_data_out(device, transport):
    received = []

    def write_buffer(cdb, data_out):
        received.append((cdb, data_out))
        return b""

    device.on(0x3B, write_buffer)
    assert transport.execute(WRITE_BUFFER, timeout=300, data_out=b"\x01\x02\x03\x04").status == GOOD
    assert received == [(WRITE_BUFFER, b"\x01\x02\x03\x04")]


def test_function_response_can_fail_the_transport(device, transport):
    def no_answer(cdb, data_out):
        raise TransportError("command timed out")

    device.on(0x00, no_answer)
    with pytest.raises(TransportError, match="timed out"):
        transport.execute(TUR, timeout=1)


def test_unhandled_opcode_is_an_illegal_request(transport):
    result = transport.execute(TUR, timeout=1)
    sense = parse_sense(result.sense)
    assert result.status == CHECK_CONDITION
    assert (sense.key, sense.asc, sense.ascq) == (ILLEGAL_REQUEST, 0x20, 0x00)


def test_calls_are_recorded(device, transport):
    device.on(0x3C, b"12345678")
    transport.execute(TUR, timeout=1)
    transport.execute(READ_BUFFER, timeout=5, data_in_len=8)
    assert device.calls == [(TUR, b"", 0, 1), (READ_BUFFER, b"", 8, 5)]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"cdb": b"", "timeout": 1},
        {"cdb": TUR, "timeout": 0},
        {"cdb": TUR, "timeout": 1, "data_in_len": -1},
        {"cdb": TUR, "timeout": 1, "data_in_len": 4, "data_out": b"\x00"},
    ],
)
def test_execute_rejects_bad_arguments(device, transport, kwargs):
    with pytest.raises(ValueError):
        transport.execute(**kwargs)
    assert device.calls == []
