# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
import pytest
from drives import INVALID_FIELD_IN_CDB, FirmwareDrive, firmware_image, standard_data

from tapekit import ResponseError, Result, ScsiError, TransportError, UnsupportedError
from tapekit.commands import write_buffer
from tapekit.fake import FakeTransport
from tapekit.firmware import (
    FirmwareError,
    check_image_fits,
    check_no_cartridge,
    check_update,
    parse_image,
    read_designation,
    send_image,
    update_firmware,
    wait_for_level,
)
from tapekit.sense import NOT_READY, fixed_sense
from tapekit.transport import CHECK_CONDITION

IMAGE = parse_image(firmware_image())


class Clock:
    """Time that passes only when the code under test sleeps."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def __call__(self):
        return self.now


def opened(device, name="tape0", others=None):
    transport = FakeTransport({name: device, **(others or {})})
    transport.open(name)
    return transport


def writes(device):
    """The offset and length of each WRITE BUFFER, as sent."""
    return [
        (int.from_bytes(call.cdb[3:6], "big"), len(call.data_out))
        for call in device.calls
        if call.cdb[0] == 0x3B
    ]


def test_parse_image():
    designation = IMAGE.designation
    assert (designation.load_id, designation.level) == (0xA1700D81, "KAJ8")
    assert designation.ru_name == bytes.fromhex("c1d1c5c6c1e7f8f1")
    assert str(designation) == "level KAJ8, load ID A1700D81, RU name AJEFAX81"


def test_parse_image_too_short():
    with pytest.raises(FirmwareError, match="shorter than its header"):
        parse_image(firmware_image()[:31])


def test_parse_image_length_mismatch():
    with pytest.raises(FirmwareError, match="999 bytes, but its header says 1000"):
        parse_image(firmware_image()[:-1])


def test_parse_image_level_is_not_text():
    with pytest.raises(FirmwareError, match="not text"):
        parse_image(firmware_image(level=b"\x00\x01\x02\x03"))


def test_read_designation():
    designation = read_designation(opened(FirmwareDrive()))
    assert str(designation) == "level J450, load ID A1700D81, RU name AJEFAX81"


def test_read_designation_too_short():
    device = FirmwareDrive()
    device.pages[0x03] = b"\x01\x03\x00\x04" + bytes(4)
    device.on(0x12, lambda cdb, data_out: device.pages[0x03])
    with pytest.raises(ResponseError, match="shorter than 28"):
        read_designation(opened(device))


@pytest.mark.parametrize("kwargs", [{"load_id": 0xA1700D82}, {"ru_name": "AJEFAX82"}])
def test_image_for_another_hardware_level(kwargs):
    drive = read_designation(opened(FirmwareDrive()))
    with pytest.raises(FirmwareError, match="for another drive"):
        check_image_fits(parse_image(firmware_image(**kwargs)), drive)


def test_image_of_the_level_the_drive_has():
    drive = read_designation(opened(FirmwareDrive(level=b"KAJ8")))
    with pytest.raises(FirmwareError, match="already has firmware level KAJ8"):
        check_image_fits(IMAGE, drive)
    check_image_fits(IMAGE, drive, allow_same_level=True)


def test_no_cartridge():
    check_no_cartridge(opened(FirmwareDrive()))


def test_no_cartridge_after_unit_attentions():
    device = FirmwareDrive()
    device.unit_attentions = 2
    check_no_cartridge(opened(device))
    assert device.opcodes() == [0x00, 0x00, 0x00]


def test_cartridge_loaded():
    device = FirmwareDrive()
    device.cartridge = b""
    with pytest.raises(FirmwareError, match="a cartridge is loaded"):
        check_no_cartridge(opened(device))


def test_cartridge_in_the_drive_but_not_loaded():
    device = FirmwareDrive()
    # INITIALIZING COMMAND REQUIRED: what a drive answers after an unload that
    # left the cartridge in it.
    device.cartridge = Result(CHECK_CONDITION, sense=fixed_sense(NOT_READY, 0x04, 0x02))
    with pytest.raises(FirmwareError, match="a cartridge is in the drive; take it out"):
        check_no_cartridge(opened(device))


def test_cartridge_state_unknown():
    device = FirmwareDrive()
    # LOGICAL UNIT IS IN PROCESS OF BECOMING READY: a cartridge may be loading.
    device.cartridge = Result(CHECK_CONDITION, sense=fixed_sense(NOT_READY, 0x04, 0x01))
    with pytest.raises(FirmwareError, match="cannot tell that no cartridge.*2/04/01"):
        check_no_cartridge(opened(device))


def test_unit_attentions_that_do_not_end():
    device = FirmwareDrive()
    device.unit_attentions = 100
    with pytest.raises(FirmwareError, match="cannot tell that no cartridge.*UNIT ATTENTION"):
        check_no_cartridge(opened(device))
    assert len(device.calls) == 5


def test_check_update():
    device = FirmwareDrive()
    plan = check_update(opened(device), IMAGE)
    assert (plan.serial, plan.product) == ("1068000073", "ULTRIUM-TD6")
    assert (plan.drive.level, plan.image.level) == ("J450", "KAJ8")
    assert 0x3B not in device.opcodes()


def test_check_update_refuses_other_drives():
    device = FirmwareDrive()
    device.standard = standard_data(vendor=b"HP", product=b"Ultrium 6-SCSI")
    with pytest.raises(UnsupportedError, match="IBM tape drives"):
        check_update(opened(device), IMAGE)
    assert device.opcodes() == [0x12]


def test_send_image_in_pieces_at_increasing_offsets():
    device = FirmwareDrive()
    progress = []
    send_image(opened(device), IMAGE, chunk_size=256, progress=lambda *args: progress.append(args))
    assert writes(device) == [(0, 256), (256, 256), (512, 256), (768, 232)]
    assert bytes(device.received) == IMAGE.data
    assert progress == [(256, 1000), (512, 1000), (768, 1000), (1000, 1000)]
    assert {call.cdb[1] for call in device.calls} == {0x07}
    assert {call.timeout for call in device.calls} == {write_buffer.TIMEOUT}


def test_send_image_keeps_to_the_transfer_limit_of_the_transport():
    device = FirmwareDrive()
    transport = opened(device)
    transport.max_transfer = 600
    send_image(transport, IMAGE)
    assert writes(device) == [(0, 600), (600, 400)]
    assert bytes(device.received) == IMAGE.data


def test_send_image_rounds_the_chunk_to_the_offset_boundary():
    device = FirmwareDrive()
    send_image(opened(device), IMAGE, chunk_size=402)
    assert writes(device) == [(0, 400), (400, 400), (800, 200)]
    with pytest.raises(ValueError):
        send_image(opened(FirmwareDrive()), IMAGE, chunk_size=3)


def test_send_image_stops_at_a_scsi_error():
    device = FirmwareDrive()
    answers = iter([b"", INVALID_FIELD_IN_CDB])
    device.on(0x3B, lambda cdb, data_out: next(answers))
    with pytest.raises(ScsiError, match="^WRITE BUFFER failed"):
        send_image(opened(device), IMAGE, chunk_size=256)
    assert len(writes(device)) == 2


def test_send_image_raises_a_transport_error_before_the_last_piece():
    device = FirmwareDrive()

    def fail(cdb, data_out):
        raise TransportError("the command timed out")

    device.on(0x3B, fail)
    with pytest.raises(TransportError):
        send_image(opened(device), IMAGE, chunk_size=256)
    assert len(writes(device)) == 1


def test_send_image_leaves_a_transport_error_on_the_last_piece_to_the_wait():
    device = FirmwareDrive()

    def restart_without_answering(cdb, data_out):
        device.write_buffer(cdb, data_out)
        if len(device.received) == len(IMAGE.data):
            raise TransportError("the device is not responding")
        return b""

    device.on(0x3B, restart_without_answering)
    send_image(opened(device), IMAGE, chunk_size=256)
    assert device.level == b"KAJ8"


def test_update_firmware():
    device = FirmwareDrive()
    transport = opened(device)
    plan = check_update(transport, IMAGE)
    after = update_firmware(transport, "tape0", IMAGE, plan, chunk_size=256)
    assert after.level == "KAJ8"
    assert bytes(device.received) == IMAGE.data


def test_update_waits_while_the_drive_restarts():
    device = FirmwareDrive(offline=3)
    transport = opened(device)
    clock = Clock()
    plan = check_update(transport, IMAGE)
    after = update_firmware(transport, "tape0", IMAGE, plan, poll=5, sleep=clock.sleep, clock=clock)
    assert after.level == "KAJ8"
    assert clock.sleeps == [5, 5]
    # The transport is open on the drive again.
    assert read_designation(transport).level == "KAJ8"


def test_update_finds_the_drive_under_another_name_after_the_restart():
    device = FirmwareDrive(offline=1)
    other = FirmwareDrive(pages={0x80: b"\x01\x80\x00\x0aOTHERDRIVE"})
    transport = opened(device, others={"tape1": other})

    def renumber():
        transport.devices.clear()
        transport.devices.update({"tape0": other, "tape1": device})

    device.on_restart = renumber
    clock = Clock()
    plan = check_update(transport, IMAGE)
    after = update_firmware(transport, "tape0", IMAGE, plan, sleep=clock.sleep, clock=clock)
    assert after.level == "KAJ8"
    assert transport._device is device
    assert 0x3B not in other.opcodes()


def test_wait_gives_up_when_the_level_does_not_change():
    device = FirmwareDrive()
    clock = Clock()
    with pytest.raises(
        FirmwareError, match="KAJ8 did not appear within 20 seconds: the drive reports level J450"
    ):
        wait_for_level(
            opened(device), "tape0", "1068000073", "KAJ8",
            wait=20, poll=5, sleep=clock.sleep, clock=clock,
        )  # fmt: skip
    assert clock.sleeps == [5, 5, 5, 5]


def test_wait_gives_up_when_the_drive_does_not_come_back():
    device = FirmwareDrive()
    transport = opened(device)
    transport.devices.clear()
    transport.close()
    clock = Clock()
    with pytest.raises(FirmwareError, match="did not appear within 10 seconds.*did not answer"):
        wait_for_level(
            transport, "tape0", "1068000073", "KAJ8",
            wait=10, poll=5, sleep=clock.sleep, clock=clock,
        )  # fmt: skip


def test_bad_microcode_is_reported():
    device = FirmwareDrive(load_id=0xA1700D82, ru_name="AJEFAX82")
    with pytest.raises(ScsiError, match=r"HARDWARE ERROR \(4/82/83\)"):
        send_image(opened(device), IMAGE)
