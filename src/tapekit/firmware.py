# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""Update the firmware of IBM tape drives.

The procedure follows Annex C of the IBM LTO SCSI Reference (GA32-0928):

- The Firmware Designation page (INQUIRY VPD page 0x03) gives the LOAD ID and
  the RU NAME of the drive. They name its hardware level. A firmware image
  carries the same two fields in its header, and it fits the drive when both
  match.
- The image is sent with WRITE BUFFER in the mode that downloads microcode
  with offsets, saves it, and activates it (0x07), at strictly increasing
  offsets.

The reference does not say how large the pieces may be or how the drive
behaves while it activates the new firmware. After the last piece this module
waits until the drive answers INQUIRY with the firmware level of the image,
reopening the device when the transport loses it.

Known problem: that wait ends too early. An LTO-6 drive reported the new level
in the Firmware Designation page as soon as it had saved the image, and
restarted only after that. The update had returned by then. Until the wait
follows the restart, the caller has to let the drive finish restarting before
using it.

An update that stops halfway can leave a drive unusable. Before sending
anything, the update checks that the image fits the drive and that no
cartridge is loaded.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from .commands import inquiry, test_unit_ready, write_buffer
from .errors import ResponseError, ScsiError, TapekitError, TransportError, UnsupportedError
from .sense import NOT_READY, UNIT_ATTENTION
from .transport import Transport

CHUNK_SIZE = 64 * 1024
WAIT = 900.0  # seconds to wait for the new firmware after the last piece
POLL = 5.0  # seconds between two looks at the drive while waiting

VPD_FIRMWARE_DESIGNATION = 0x03

_HEADER_LEN = 32
_OFFSET_BOUNDARY = 4  # the offset boundary of the firmware buffer is 0x02
_ASC_MEDIUM_NOT_PRESENT = 0x3A
# INITIALIZING COMMAND REQUIRED: a cartridge is in the drive but not loaded,
# as after an unload that left it in the drive.
_ASC_ASCQ_CARTRIDGE_NOT_LOADED = (0x04, 0x02)
_UNIT_ATTENTION_RETRIES = 5


class FirmwareError(TapekitError):
    """The firmware cannot be updated, or the update did not take effect."""


@dataclass(frozen=True)
class Designation:
    """What identifies the hardware level of a drive or of a firmware image."""

    load_id: int
    ru_name: bytes  # 8 bytes of EBCDIC
    level: str  # firmware level, as in the product revision level of INQUIRY

    @property
    def ru_name_text(self) -> str:
        return self.ru_name.decode("cp037", errors="replace")

    def __str__(self) -> str:
        return f"level {self.level}, load ID {self.load_id:08X}, RU name {self.ru_name_text}"


@dataclass(frozen=True)
class Image:
    """A firmware image file."""

    data: bytes
    designation: Designation


def parse_image(data: bytes) -> Image:
    """Read the header of a firmware image."""
    if len(data) < _HEADER_LEN:
        raise FirmwareError(f"the image is {len(data)} bytes, shorter than its header")
    length = int.from_bytes(data[4:8], "big")
    if length != len(data):
        raise FirmwareError(
            f"the image is {len(data)} bytes, but its header says {length}: "
            "the file is damaged or is not a firmware image"
        )
    level = data[12:16]
    if not level.isalnum():
        raise FirmwareError(f"the firmware level in the image is not text: {level.hex()}")
    return Image(
        bytes(data),
        Designation(
            load_id=int.from_bytes(data[8:12], "big"),
            ru_name=bytes(data[24:32]),
            level=level.decode("ascii"),
        ),
    )


def read_designation(transport: Transport) -> Designation:
    """Read the Firmware Designation page of the drive."""
    body = inquiry.inquiry_vpd(transport, VPD_FIRMWARE_DESIGNATION)
    # Offsets in the reference count the 4-byte page header; the body starts after it.
    if len(body) < 28:
        raise ResponseError(f"the Firmware Designation page is {len(body)} bytes, shorter than 28")
    return Designation(
        load_id=int.from_bytes(body[4:8], "big"),
        ru_name=bytes(body[20:28]),
        level=body[8:12].decode("ascii", errors="replace"),
    )


def check_image_fits(image: Image, drive: Designation, *, allow_same_level: bool = False) -> None:
    """Raise FirmwareError unless the image is for the hardware level of the drive."""
    if image.designation.load_id != drive.load_id or image.designation.ru_name != drive.ru_name:
        raise FirmwareError(
            f"the image is for another drive: image has {image.designation}; drive has {drive}"
        )
    if image.designation.level == drive.level and not allow_same_level:
        raise FirmwareError(f"the drive already has firmware level {drive.level}")


def check_no_cartridge(transport: Transport) -> None:
    """Raise FirmwareError unless the drive reports that no cartridge is present."""
    error: ScsiError | None = None
    for _ in range(_UNIT_ATTENTION_RETRIES):
        try:
            test_unit_ready.test_unit_ready(transport)
        except ScsiError as e:
            error = e
            if e.sense is not None and e.sense.key == UNIT_ATTENTION:
                continue  # the next command gets the state behind the unit attention
            if (
                e.sense is not None
                and e.sense.key == NOT_READY
                and e.sense.asc == _ASC_MEDIUM_NOT_PRESENT
            ):
                return
            if (
                e.sense is not None
                and e.sense.key == NOT_READY
                and (e.sense.asc, e.sense.ascq) == _ASC_ASCQ_CARTRIDGE_NOT_LOADED
            ):
                raise FirmwareError(
                    "a cartridge is in the drive; take it out before updating the firmware"
                ) from e
            break
        else:
            raise FirmwareError(
                "a cartridge is loaded; unload it and take it out before updating the firmware"
            )
    raise FirmwareError(f"cannot tell that no cartridge is in the drive: {error}")


def send_image(
    transport: Transport,
    image: Image,
    *,
    chunk_size: int = CHUNK_SIZE,
    progress: Callable[[int, int], None] | None = None,
) -> None:
    """Send the whole image to the drive.

    The drive saves and activates the firmware once it has the last piece. A
    TransportError on the last piece is not raised, because the drive may
    restart before its answer arrives: the caller finds out by waiting for the
    new level.

    ``chunk_size`` is the most to send in one WRITE BUFFER. It is lowered to
    what the transport says the host can transfer in one command.
    """
    if transport.max_transfer is not None:
        chunk_size = min(chunk_size, transport.max_transfer)
    chunk_size -= chunk_size % _OFFSET_BOUNDARY
    if chunk_size <= 0:
        raise ValueError(f"chunk size is smaller than {_OFFSET_BOUNDARY} bytes")
    total = len(image.data)
    for offset in range(0, total, chunk_size):
        piece = image.data[offset : offset + chunk_size]
        last = offset + len(piece) == total
        try:
            write_buffer.write_buffer(
                transport, write_buffer.MODE_DOWNLOAD_WITH_OFFSETS_AND_SAVE, 0x00, offset, piece
            )
        except TransportError:
            if not last:
                raise
        if progress:
            progress(offset + len(piece), total)


def _open_by_serial(transport: Transport, serial: str, first: str) -> str | None:
    """Open the drive with this serial number, trying the name ``first`` first.

    A drive that restarts can come back under another name when the host
    numbers its devices again. Returns the name it was opened under, or None
    when it is not there yet.
    """
    transport.close()
    try:
        names = [info.name for info in transport.enumerate()]
    except TransportError:
        return None
    for name in [first] + [name for name in names if name != first]:
        if name not in names:
            continue
        try:
            transport.open(name)
            if inquiry.unit_serial_number(transport) == serial:
                return name
        except TapekitError:
            pass
        transport.close()
    return None


def wait_for_level(
    transport: Transport,
    name: str,
    serial: str,
    level: str,
    *,
    wait: float = WAIT,
    poll: float = POLL,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Designation:
    """Wait until the drive reports firmware level ``level`` and return its designation.

    The transport is left open on the drive. Raises FirmwareError when the
    level does not appear within ``wait`` seconds.

    The drive may not have restarted yet when this returns: see the known
    problem in the module docstring.
    """
    deadline = clock() + wait
    seen = "the drive did not answer"
    while True:
        try:
            designation = read_designation(transport)
            if designation.level == level:
                return designation
            seen = f"the drive reports level {designation.level}"
        except TransportError as e:
            seen = f"the drive did not answer ({e})"
            reopened = _open_by_serial(transport, serial, name)
            if reopened is not None:
                name = reopened
                continue
        except TapekitError as e:
            seen = str(e)
        if clock() >= deadline:
            raise FirmwareError(
                f"firmware level {level} did not appear within {wait:.0f} seconds: {seen}"
            )
        sleep(poll)


@dataclass(frozen=True)
class Plan:
    """What an update would do, found by the checks that precede it."""

    serial: str
    product: str
    drive: Designation
    image: Designation


def check_update(transport: Transport, image: Image, *, allow_same_level: bool = False) -> Plan:
    """Check that the open drive can take the image. Nothing is written."""
    info = inquiry.inquiry(transport)
    if info.device_type != inquiry.DEVICE_TYPE_TAPE or info.vendor != "IBM":
        raise UnsupportedError(
            "the firmware update is written for IBM tape drives, "
            f"not for {info.vendor} {info.product}"
        )
    serial = inquiry.unit_serial_number(transport)
    drive = read_designation(transport)
    check_image_fits(image, drive, allow_same_level=allow_same_level)
    check_no_cartridge(transport)
    return Plan(serial, info.product, drive, image.designation)


def update_firmware(
    transport: Transport,
    name: str,
    image: Image,
    plan: Plan,
    *,
    chunk_size: int = CHUNK_SIZE,
    progress: Callable[[int, int], None] | None = None,
    wait: float = WAIT,
    poll: float = POLL,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Designation:
    """Write the image to the open drive ``name`` and wait for it to take effect.

    ``plan`` is the result of ``check_update`` for this drive and image.
    Returns the designation the drive reports afterwards.
    """
    send_image(transport, image, chunk_size=chunk_size, progress=progress)
    return wait_for_level(
        transport,
        name,
        plan.serial,
        image.designation.level,
        wait=wait,
        poll=poll,
        sleep=sleep,
        clock=clock,
    )
