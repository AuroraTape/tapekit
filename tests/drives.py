# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""Fake drives shared by the tests. All of their data is synthetic."""

from tapekit import Result, TransportError
from tapekit.fake import FakeDevice
from tapekit.sense import HARDWARE_ERROR, ILLEGAL_REQUEST, NOT_READY, UNIT_ATTENTION, fixed_sense
from tapekit.transport import CHECK_CONDITION

INVALID_FIELD_IN_CDB = Result(CHECK_CONDITION, sense=fixed_sense(ILLEGAL_REQUEST, 0x24, 0x00))


def standard_data(vendor=b"IBM", product=b"ULTRIUM-HH5", revision=b"H976", device_type=0x01):
    data = bytearray(70)
    data[0] = device_type
    data[1] = 0x80  # removable medium
    data[2] = 0x06  # SPC-4
    data[3] = 0x02  # response data format
    data[4] = len(data) - 5  # additional length
    data[8:16] = vendor.ljust(8)
    data[16:32] = product.ljust(16)
    data[32:36] = revision.ljust(4)
    return bytes(data)


def vpd_page(page, body):
    return bytes([0x01, page]) + len(body).to_bytes(2, "big") + body


class Drive(FakeDevice):
    """Answers INQUIRY the way a drive does: by the EVPD bit and the page code."""

    def __init__(self, standard=None, pages=None):
        super().__init__()
        self.standard = standard_data() if standard is None else standard
        self.pages = pages or {}
        self.on(0x12, self.inquiry)

    def inquiry(self, cdb, data_out):
        if not cdb[1] & 0x01:
            return self.standard
        if cdb[2] in self.pages:
            return self.pages[cdb[2]]
        return INVALID_FIELD_IN_CDB


class IBMDrive(Drive):
    """A drive that keeps a dump and takes a new one when told to.

    ``dump`` is the dump the drive is keeping, or None. Forcing a dump replaces
    it with ``forced_dump``.
    """

    def __init__(self, dump=None, forced_dump=b"forced!!" * 3, offset_boundary=0x02, **kwargs):
        kwargs.setdefault("pages", {0x80: vpd_page(0x80, b"1068000073")})
        super().__init__(**kwargs)
        self.dump = dump
        self.forced_dump = forced_dump
        self.offset_boundary = offset_boundary
        self.dump_buffer_id = 0x01
        self.on(0x03, self.request_sense)
        self.on(0x3C, self.read_buffer)
        self.on(0x1D, self.send_diagnostic)

    @property
    def shift(self):
        return self.offset_boundary & 0x7F if 0x80 <= self.offset_boundary <= 0xFE else 0

    def request_sense(self, cdb, data_out):
        sense = bytearray(96)
        sense[0] = 0x70
        sense[7] = len(sense) - 8
        if self.dump is not None:
            sense[21] |= 0x02
        return bytes(sense)

    def read_buffer(self, cdb, data_out):
        mode, buffer_id = cdb[1] & 0x1F, cdb[2]
        offset = int.from_bytes(cdb[3:6], "big")
        length = int.from_bytes(cdb[6:9], "big")
        if buffer_id != self.dump_buffer_id:
            return INVALID_FIELD_IN_CDB
        content = self.dump or b""
        if mode == 0x03:
            return bytes([self.offset_boundary]) + (len(content) >> self.shift).to_bytes(3, "big")
        if mode != 0x02:
            return INVALID_FIELD_IN_CDB
        if self.shift:
            offset <<= self.shift
        elif self.offset_boundary == 0xFF:
            if offset:
                return INVALID_FIELD_IN_CDB
        elif offset % (1 << self.offset_boundary):
            return INVALID_FIELD_IN_CDB
        return content[offset : offset + length]

    def send_diagnostic(self, cdb, data_out):
        if data_out != bytes([0x80, 0x00, 0x00, 0x04, 0x01, 0x60, 0x00, 0x00]):
            return INVALID_FIELD_IN_CDB
        self.dump = self.forced_dump
        return b""

    def opcodes(self):
        return [call.cdb[0] for call in self.calls]


def firmware_image(level=b"KAJ8", load_id=0xA1700D81, ru_name="AJEFAX81", size=1000):
    """A synthetic image with the header of Annex C and a counting body."""
    data = bytearray(index % 251 for index in range(size))
    data[4:8] = size.to_bytes(4, "big")
    data[8:12] = load_id.to_bytes(4, "big")
    data[12:16] = level
    data[16:24] = bytes(8)
    data[24:32] = ru_name.encode("cp037")
    return bytes(data)


class FirmwareDrive(IBMDrive):
    """A drive that takes a firmware image and restarts with its level.

    ``cartridge`` is None for an empty drive, or the Result that TEST UNIT
    READY returns. After the last piece of an image the drive does not answer
    ``offline`` commands, as while it restarts. ``on_restart`` is called when
    it starts answering again.
    """

    def __init__(self, level=b"J450", load_id=0xA1700D81, ru_name="AJEFAX81", offline=0, **kwargs):
        super().__init__(standard=standard_data(product=b"ULTRIUM-TD6", revision=level), **kwargs)
        self.level = level
        self.load_id = load_id
        self.ru_name = ru_name
        self.cartridge = None
        self.unit_attentions = 0
        self.offline = offline
        self.on_restart = None
        self.received = bytearray()
        self._pending = None
        self._down = 0
        self.on(0x00, self.test_unit_ready)
        self.on(0x3B, self.write_buffer)

    def handle(self, call):
        if self._down:
            self.calls.append(call)
            self._down -= 1
            if not self._down:
                self._restart()
            raise TransportError("the device is not responding")
        return super().handle(call)

    def _restart(self):
        self.level = self._pending
        self._pending = None
        if self.on_restart:
            self.on_restart()

    def inquiry(self, cdb, data_out):
        if not cdb[1] & 0x01:
            data = bytearray(self.standard)
            data[32:36] = self.level
            return bytes(data)
        if cdb[2] == 0x03:
            body = bytes(4) + self.load_id.to_bytes(4, "big") + self.level + bytes(8)
            return vpd_page(0x03, body + self.ru_name.encode("cp037") + bytes(5))
        return super().inquiry(cdb, data_out)

    def test_unit_ready(self, cdb, data_out):
        if self.unit_attentions:
            self.unit_attentions -= 1
            return Result(CHECK_CONDITION, sense=fixed_sense(UNIT_ATTENTION, 0x29, 0x00))
        if self.cartridge is not None:
            return self.cartridge
        return Result(CHECK_CONDITION, sense=fixed_sense(NOT_READY, 0x3A, 0x00))

    def write_buffer(self, cdb, data_out):
        offset = int.from_bytes(cdb[3:6], "big")
        if cdb[1] != 0x07 or offset != len(self.received) or offset % 4:
            return INVALID_FIELD_IN_CDB
        self.received += data_out
        if len(self.received) < int.from_bytes(self.received[4:8], "big"):
            return b""
        if int.from_bytes(self.received[8:12], "big") != self.load_id:
            # BAD MICROCODE DETECTED
            return Result(CHECK_CONDITION, sense=fixed_sense(HARDWARE_ERROR, 0x82, 0x83))
        self._pending = bytes(self.received[12:16])
        if self.offline:
            self._down = self.offline
        else:
            self._restart()
        return b""
