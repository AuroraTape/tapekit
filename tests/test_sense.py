# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
from tapekit.sense import ILLEGAL_REQUEST, UNIT_ATTENTION, fixed_sense, parse_sense


def test_fixed_format():
    sense = parse_sense(fixed_sense(ILLEGAL_REQUEST, 0x24, 0x00))
    assert (sense.key, sense.asc, sense.ascq) == (ILLEGAL_REQUEST, 0x24, 0x00)
    assert not sense.deferred
    assert str(sense) == "ILLEGAL REQUEST (5/24/00)"


def test_fixed_format_deferred():
    raw = bytearray(fixed_sense(UNIT_ATTENTION, 0x29, 0x00))
    raw[0] = 0x71
    assert parse_sense(bytes(raw)).deferred


def test_fixed_format_with_valid_bit():
    raw = bytearray(fixed_sense(ILLEGAL_REQUEST, 0x24, 0x00))
    raw[0] |= 0x80
    assert parse_sense(bytes(raw)).key == ILLEGAL_REQUEST


def test_fixed_format_truncated_before_asc():
    sense = parse_sense(fixed_sense(ILLEGAL_REQUEST, 0x24, 0x00)[:8])
    assert (sense.key, sense.asc, sense.ascq) == (ILLEGAL_REQUEST, 0, 0)


def test_descriptor_format():
    sense = parse_sense(bytes([0x72, 0x06, 0x28, 0x00, 0, 0, 0, 0]))
    assert (sense.key, sense.asc, sense.ascq) == (UNIT_ATTENTION, 0x28, 0x00)
    assert not sense.deferred
    assert parse_sense(bytes([0x73, 0x06, 0x28, 0x00, 0, 0, 0, 0])).deferred


def test_not_sense_data():
    assert parse_sense(b"") is None
    assert parse_sense(b"\x70\x00") is None
    assert parse_sense(bytes(18)) is None
