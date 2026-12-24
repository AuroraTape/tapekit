# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""Sense data: the error detail a device returns with CHECK CONDITION."""

from __future__ import annotations

from dataclasses import dataclass

SENSE_KEY_NAMES = (
    "NO SENSE",
    "RECOVERED ERROR",
    "NOT READY",
    "MEDIUM ERROR",
    "HARDWARE ERROR",
    "ILLEGAL REQUEST",
    "UNIT ATTENTION",
    "DATA PROTECT",
    "BLANK CHECK",
    "VENDOR SPECIFIC",
    "COPY ABORTED",
    "ABORTED COMMAND",
    "RESERVED (0xC)",
    "VOLUME OVERFLOW",
    "MISCOMPARE",
    "COMPLETED",
)

NO_SENSE = 0x0
RECOVERED_ERROR = 0x1
NOT_READY = 0x2
MEDIUM_ERROR = 0x3
HARDWARE_ERROR = 0x4
ILLEGAL_REQUEST = 0x5
UNIT_ATTENTION = 0x6
DATA_PROTECT = 0x7
BLANK_CHECK = 0x8
ABORTED_COMMAND = 0xB


@dataclass(frozen=True)
class Sense:
    """Sense key, additional sense code, and additional sense code qualifier."""

    key: int
    asc: int
    ascq: int
    # A deferred error belongs to an earlier command, not to the one that
    # received this sense data.
    deferred: bool
    raw: bytes

    @property
    def key_name(self) -> str:
        return SENSE_KEY_NAMES[self.key]

    def __str__(self) -> str:
        return f"{self.key_name} ({self.key:X}/{self.asc:02X}/{self.ascq:02X})"


def parse_sense(raw: bytes) -> Sense | None:
    """Parse fixed format or descriptor format sense data.

    Returns None when ``raw`` is empty, too short to hold a sense key, or
    starts with a response code that is neither format.
    """
    if len(raw) < 3:
        return None
    response_code = raw[0] & 0x7F
    if response_code in (0x70, 0x71):
        key = raw[2] & 0x0F
        # ASC and ASCQ are absent when the device truncates the sense data.
        asc = raw[12] if len(raw) > 12 else 0
        ascq = raw[13] if len(raw) > 13 else 0
    elif response_code in (0x72, 0x73):
        key = raw[1] & 0x0F
        asc = raw[2]
        ascq = raw[3] if len(raw) > 3 else 0
    else:
        return None
    return Sense(key, asc, ascq, deferred=bool(response_code & 0x01), raw=bytes(raw))


def fixed_sense(key: int, asc: int, ascq: int) -> bytes:
    """Build 18 bytes of fixed format sense data for a current error."""
    raw = bytearray(18)
    raw[0] = 0x70
    raw[2] = key & 0x0F
    raw[7] = len(raw) - 8  # additional sense length
    raw[12] = asc
    raw[13] = ascq
    return bytes(raw)
