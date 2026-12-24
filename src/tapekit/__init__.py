# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""SCSI tape drive access from Python."""

from importlib.metadata import PackageNotFoundError, version

from .errors import ResponseError, ScsiError, TapekitError, TransportError, UnsupportedError
from .sense import Sense, parse_sense
from .transport import DeviceInfo, Direction, Result, Transport

try:
    __version__ = version("tapekit")
except PackageNotFoundError:  # running from a source tree that is not installed
    __version__ = "0+unknown"

__all__ = [
    "DeviceInfo",
    "Direction",
    "ResponseError",
    "Result",
    "ScsiError",
    "Sense",
    "TapekitError",
    "Transport",
    "TransportError",
    "UnsupportedError",
    "parse_sense",
]
