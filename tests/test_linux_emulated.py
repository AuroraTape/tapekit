# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""The sg transport over real SG_IO, against a tape drive that tgt emulates.

These tests run only when TAPEKIT_TEST_EMULATED_TAPE names the sg node of the
drive that ``ci/emulated-tape.sh`` attaches. They refuse any other device, so
they cannot send commands to a physical drive.
"""

import os

import pytest

from tapekit import ScsiError, TransportError
from tapekit.commands import inquiry, run, test_unit_ready
from tapekit.linux import SGTransport
from tapekit.sense import ILLEGAL_REQUEST, UNIT_ATTENTION
from tapekit.transport import CHECK_CONDITION, GOOD

NODE = os.environ.get("TAPEKIT_TEST_EMULATED_TAPE", "")
EMULATED = "IET VIRTUAL-TAPE"

pytestmark = pytest.mark.skipif(not NODE, reason="TAPEKIT_TEST_EMULATED_TAPE is not set")


@pytest.fixture
def transport():
    # sysfs tells what the node is before anything is sent to it.
    described = {info.name: info.description for info in SGTransport().enumerate()}
    if not described.get(NODE, "").startswith(EMULATED):
        pytest.fail(f"{NODE} is not the emulated drive: {described.get(NODE, 'not listed')!r}")
    with SGTransport() as opened:
        opened.open(NODE)
        yield opened


def test_inquiry(transport):
    info = inquiry.inquiry(transport)
    assert (info.vendor, info.product) == ("IET", "VIRTUAL-TAPE")
    assert info.device_type == inquiry.DEVICE_TYPE_TAPE
    assert inquiry.unit_serial_number(transport)


def test_data_in_shorter_than_asked_for(transport):
    result = transport.execute(bytes([0x12, 0, 0, 0, 255, 0]), timeout=10, data_in_len=255)
    assert result.status == GOOD
    assert 36 <= len(result.data) < 255


def test_check_condition_comes_with_sense_data(transport):
    # A page code without EVPD is an invalid field in the CDB.
    with pytest.raises(ScsiError) as raised:
        run(transport, "INQUIRY", bytes([0x12, 0, 0x80, 0, 36, 0]), timeout=10, data_in_len=36)
    assert raised.value.result.status == CHECK_CONDITION
    assert (raised.value.sense.key, raised.value.sense.asc) == (ILLEGAL_REQUEST, 0x24)


def test_test_unit_ready_settles(transport):
    # The first commands after the login can get unit attentions.
    for _ in range(5):
        try:
            test_unit_ready.test_unit_ready(transport)
            return
        except ScsiError as e:
            assert e.sense is not None and e.sense.key == UNIT_ATTENTION
    pytest.fail("TEST UNIT READY kept returning unit attention")


def test_transfer_limit_is_known(transport):
    assert transport.max_transfer and transport.max_transfer >= 64 * 1024


def test_second_open_is_refused(transport):
    with pytest.raises(TransportError, match="another process has the device"):
        SGTransport().open(NODE)
