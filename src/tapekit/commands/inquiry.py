# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""INQUIRY (0x12): standard inquiry data and vital product data pages."""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import ResponseError
from ..transport import Transport
from . import run

OPCODE = 0x12
TIMEOUT = 60.0  # seconds

# SPC-2 and earlier define the allocation length as CDB byte 4 alone. A length
# that fits in one byte reads the same under either definition.
_FIRST_ALLOC_LEN = 255
_STANDARD_MIN_LEN = 36

DEVICE_TYPE_TAPE = 0x01  # sequential-access device
DEVICE_TYPE_CHANGER = 0x08  # medium changer

VPD_UNIT_SERIAL_NUMBER = 0x80


def build_cdb(alloc_len: int, *, evpd: bool = False, page: int = 0) -> bytes:
    """Build an INQUIRY CDB.

    With ``evpd``, the device returns the vital product data page ``page``
    instead of the standard inquiry data.
    """
    if not 0 <= alloc_len <= 0xFFFF:
        raise ValueError(f"allocation length is out of range: {alloc_len}")
    if not 0 <= page <= 0xFF:
        raise ValueError(f"page code is out of range: {page}")
    if page and not evpd:
        raise ValueError("a page code requires evpd")
    return bytes([OPCODE, 0x01 if evpd else 0x00, page, alloc_len >> 8, alloc_len & 0xFF, 0])


@dataclass(frozen=True)
class StandardInquiry:
    """The fields of the standard inquiry data that identify a device."""

    peripheral_qualifier: int
    device_type: int
    removable: bool
    version: int
    vendor: str
    product: str
    revision: str
    raw: bytes


def _text(field: bytes) -> str:
    return field.decode("ascii", errors="replace").rstrip(" \0")


def parse_standard(data: bytes) -> StandardInquiry:
    """Read standard inquiry data."""
    if len(data) < _STANDARD_MIN_LEN:
        raise ResponseError(
            f"standard inquiry data is {len(data)} bytes, shorter than {_STANDARD_MIN_LEN}"
        )
    return StandardInquiry(
        peripheral_qualifier=data[0] >> 5,
        device_type=data[0] & 0x1F,
        removable=bool(data[1] & 0x80),
        version=data[2],
        vendor=_text(data[8:16]),
        product=_text(data[16:32]),
        revision=_text(data[32:36]),
        raw=bytes(data),
    )


def parse_vpd(data: bytes, page: int) -> bytes:
    """Return the body of a vital product data page, without its 4-byte header."""
    if len(data) < 4:
        raise ResponseError(f"VPD page 0x{page:02X} is {len(data)} bytes, shorter than its header")
    if data[1] != page:
        raise ResponseError(f"asked for VPD page 0x{page:02X}, received page 0x{data[1]:02X}")
    page_len = int.from_bytes(data[2:4], "big")
    if len(data) < 4 + page_len:
        raise ResponseError(
            f"VPD page 0x{page:02X} is truncated: {len(data)} of {4 + page_len} bytes"
        )
    return bytes(data[4 : 4 + page_len])


def inquiry(transport: Transport, *, timeout: float = TIMEOUT) -> StandardInquiry:
    """Send INQUIRY and return the standard inquiry data."""
    cdb = build_cdb(_FIRST_ALLOC_LEN)
    data = run(transport, "INQUIRY", cdb, timeout=timeout, data_in_len=_FIRST_ALLOC_LEN)
    return parse_standard(data)


def inquiry_vpd(transport: Transport, page: int, *, timeout: float = TIMEOUT) -> bytes:
    """Send INQUIRY for a vital product data page and return the page body."""
    command = f"INQUIRY page 0x{page:02X}"
    alloc_len = _FIRST_ALLOC_LEN
    cdb = build_cdb(alloc_len, evpd=True, page=page)
    data = run(transport, command, cdb, timeout=timeout, data_in_len=alloc_len)
    if len(data) >= 4:
        full_len = 4 + int.from_bytes(data[2:4], "big")
        if full_len > alloc_len:
            # The page did not fit. Its header says how much to ask for.
            cdb = build_cdb(full_len, evpd=True, page=page)
            data = run(transport, command, cdb, timeout=timeout, data_in_len=full_len)
    return parse_vpd(data, page)


def unit_serial_number(transport: Transport, *, timeout: float = TIMEOUT) -> str:
    """Return the serial number from the Unit Serial Number VPD page."""
    # SPC right-aligns the serial number, so the padding can come before it.
    return _text(inquiry_vpd(transport, VPD_UNIT_SERIAL_NUMBER, timeout=timeout)).lstrip(" ")
