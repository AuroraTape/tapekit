# tapekit

tapekit sends SCSI commands to tape drives from Python. It does not depend on
LTFS, so it can be installed on machines that have no LTFS software.

The package is at an early stage. It currently has:

- `tapekit.transport`: the interface that carries a CDB to a device and returns
  the SCSI status, the data, and the sense data.
- `tapekit.fake`: a transport that answers from Python handlers, for testing
  command sequences without a drive.
- `tapekit.macos`: the transport for macOS, over IOKit.
- `tapekit.linux`: the transport for Linux, over the SG_IO ioctl of the sg
  driver.
- `tapekit.commands.inquiry`: INQUIRY, including vital product data pages.
- `tapekit dump`: saves the drive dumps of an IBM tape drive.
- `tapekit fwupdate`: updates the firmware of an IBM tape drive.

On a real drive, the macOS transport, `tapekit dump`, and `tapekit fwupdate`
have each been run once, against an IBM LTO-6 drive (ULTRIUM-TD6) on an Intel
Mac. The firmware update took that drive from J450 to KAJ8.

The Linux transport has been run against an IBM LTO-6 drive (ULTRIUM-TD6,
firmware KAJ8) behind a QLogic QLE2562 Fibre Channel adapter, on Linux 7.0
(x86-64). `tapekit dump` saved a forced dump and, in a later run, a dump the
drive was keeping. `tapekit fwupdate --check` passed its checks against an
image of the level the drive already had, with `--allow-same-level`. No
firmware has been written from Linux. The adapter was attached through
Thunderbolt, and on that path the kernel limited one transfer to 256 KiB,
which is below the 512 KiB that `tapekit dump` asks for by default.

## Quick start

```sh
git clone https://github.com/AuroraTape/tapekit.git
cd tapekit
uv sync
uv run tapekit list
```

`tapekit list` prints the tape drives and the medium changers the host has
found, and sends nothing to them. On macOS, `uv sync` compiles a small C
library with `cc`, so the Xcode command line tools must be installed.

## Documentation

- [Building and installing](docs/building.md): requirements, the source
  tree, the tests, and building packages.
- [Using the tapekit command](docs/usage.md): device names and access,
  `tapekit dump`, `tapekit fwupdate`, and their known problems.
- [Using tapekit from the Python prompt](docs/interactive.md): opening a
  drive by hand, reading sense data, and sending a CDB of your own.

`tapekit fwupdate` has a known problem: it returns before the drive has
restarted. Read [its section](docs/usage.md#updating-drive-firmware) before
updating a drive.

## License

BSD-3-Clause. See [LICENSE](LICENSE).
