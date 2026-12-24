# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
"""Build hook: compile the IOKit pass-through library into macOS wheels."""

import subprocess
import sys
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

SOURCE = "native/macos/tapekit_iokit.c"
LIBRARY = "src/tapekit/libtapekit_iokit.dylib"
MACOS_MIN = "11.0"


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version, build_data):
        if sys.platform != "darwin":
            return
        root = Path(self.root)
        subprocess.run(
            [
                "cc", "-O2", "-Wall", "-Wextra", "-dynamiclib",
                "-arch", "arm64", "-arch", "x86_64",
                f"-mmacosx-version-min={MACOS_MIN}",
                "-o", str(root / LIBRARY), str(root / SOURCE),
                "-framework", "IOKit", "-framework", "CoreFoundation",
            ],
            check=True,
        )  # fmt: skip
        # The library is ignored by git, so the wheel has to be told about it.
        build_data["artifacts"].append(LIBRARY)
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-macosx_{MACOS_MIN.replace('.', '_')}_universal2"
