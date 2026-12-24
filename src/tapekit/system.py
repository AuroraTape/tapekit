# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""The transport for the operating system tapekit is running on."""

from __future__ import annotations

import sys

from .errors import TransportError
from .transport import Transport


def system_transport() -> Transport:
    """Return a transport for the devices of this machine."""
    if sys.platform == "darwin":
        from .macos import IOKitTransport

        return IOKitTransport()
    if sys.platform.startswith("linux"):
        from .linux import SGTransport

        return SGTransport()
    raise TransportError(f"tapekit has no transport for {sys.platform} yet")
