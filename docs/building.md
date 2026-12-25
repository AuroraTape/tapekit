# Building and installing tapekit

tapekit is pure Python on Linux. On macOS it also has a small C library that
reaches IOKit, and building the package compiles it. This page covers setting
up a source tree, running the tests, and building the packages to install
elsewhere.

tapekit is not on PyPI yet, so every way of installing it starts from the
source.

## Requirements

- Python 3.9 or later.
- [uv](https://docs.astral.sh/uv/), for the commands on this page. Installing
  with pip needs no uv.
- On macOS: macOS 11 or later, and the Xcode command line tools for `cc`
  (`xcode-select --install`).
- On Linux: nothing more. The transport uses the sg driver of the kernel
  through `fcntl.ioctl`.

tapekit has no Python dependencies at run time.

## Working in a source tree

```sh
git clone https://github.com/AuroraTape/tapekit.git
cd tapekit
uv sync
uv run tapekit --version
```

`uv sync` creates `.venv`, installs pytest and ruff, and installs tapekit in
editable mode, so changes under `src/` take effect without reinstalling.

On macOS, `uv sync` also compiles `native/macos/tapekit_iokit.c` into
`src/tapekit/libtapekit_iokit.dylib`. The library is built for arm64 and
x86-64 in one file. After changing the C source, build it again with:

```sh
uv sync --reinstall-package tapekit
```

`uv run tapekit list` shows the tape drives and the medium changers the host
has found. It reads the I/O Registry on macOS and sysfs on Linux, and sends
nothing to the devices, so it is a safe first check that the build works. It
prints nothing when the host has no such device.

## Running the tests

```sh
uv run pytest
uv run ruff check
uv run ruff format --check
```

The tests need no drive. They run the commands, the dump, and the firmware
update against `tapekit.fake`, a transport that answers from Python. The
tests of the transport of the other operating system are skipped.

To run the tests with another Python version, name it:

```sh
uv run --python 3.9 pytest
```

### Tests against an emulated drive (Linux)

`tests/test_linux_emulated.py` sends commands through real SG_IO to a tape
drive that the tgt iSCSI target emulates on the same machine. The tests are
skipped unless `TAPEKIT_TEST_EMULATED_TAPE` names the sg node of that drive,
and they fail without sending anything when the node is some other device.

`ci/emulated-tape.sh` attaches the emulated drive. It is written for the
Ubuntu runners of GitHub Actions: it installs the `tgt` and `open-iscsi`
packages, loads kernel modules, and logs in to an iSCSI target on 127.0.0.1.
Run it on a machine you can throw away, such as a virtual machine.

```sh
sudo ci/emulated-tape.sh
uv run tapekit list              # find the node of IET VIRTUAL-TAPE
sudo chmod a+rw /dev/sgN
TAPEKIT_TEST_EMULATED_TAPE=/dev/sgN uv run pytest tests/test_linux_emulated.py
```

The emulated drive answers the standard tape commands only. It has no drive
dump and takes no firmware, so `tapekit dump` and `tapekit fwupdate` cannot be
tried against it.

### Continuous integration

`.github/workflows/ci.yml` runs on pull requests and on pushes to `main`:

- `lint`: the two ruff commands above.
- `test`: pytest on Ubuntu and on macOS. The macOS jobs also build the IOKit
  library.
- `sg-emulated-drive`: the tests against the emulated drive, on Ubuntu.

No job uses a physical drive.

## Building packages

```sh
uv build
```

This writes a source distribution and a wheel into `dist/`:

- On macOS the wheel contains the compiled library and is tagged
  `macosx_11_0_universal2`. It installs on Intel and Apple silicon Macs
  without a compiler.
- On Linux the wheel is pure Python.

A wheel built on one operating system does not serve the other: the Linux
wheel has no IOKit library. Build on each system you install on, or install
from the source distribution, which compiles the library on macOS during
installation.

## Installing

From a wheel or a source distribution built as above:

```sh
pip install dist/tapekit-0.0.1-py3-none-macosx_11_0_universal2.whl
```

Directly from the repository:

```sh
pip install git+https://github.com/AuroraTape/tapekit.git
```

On macOS this second form compiles the C library, so it needs the Xcode
command line tools.

Either way, the `tapekit` command is installed with the package. On Linux,
opening a drive usually needs root, and `sudo` does not see a virtual
environment. Call the command by its path:

```sh
sudo .venv/bin/tapekit dump /dev/sg3 -o /var/tmp
```

## When the build fails

- **The build stops at `cc`** on macOS, usually with `xcrun: error: invalid
  active developer path`: the Xcode command line tools are missing. Run
  `xcode-select --install`.
- **`cannot load .../libtapekit_iokit.dylib`** when running tapekit on macOS:
  the package was installed from a wheel built on Linux, or the library was
  deleted from the source tree. Build it again with `uv sync
  --reinstall-package tapekit`.
- **`tapekit has no transport for <platform> yet`**: tapekit has transports
  for macOS and Linux only.
