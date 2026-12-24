# tapekit

tapekit sends SCSI commands to tape drives from Python. It does not depend on
LTFS, so it can be installed on machines that have no LTFS software.

The package is at an early stage. It currently has:

- `tapekit.transport`: the interface that carries a CDB to a device and returns
  the SCSI status, the data, and the sense data.
- `tapekit.fake`: a transport that answers from Python handlers, for testing
  command sequences without a drive.
- `tapekit.macos`: the transport for macOS, over IOKit.
- `tapekit.commands.inquiry`: INQUIRY, including vital product data pages.

- `tapekit dump`: saves the drive dumps of an IBM tape drive.

- `tapekit fwupdate`: updates the firmware of an IBM tape drive.

On a real drive, the macOS transport, `tapekit dump`, and `tapekit fwupdate`
have each been run once, against an IBM LTO-6 drive (ULTRIUM-TD6) on an Intel
Mac. The firmware update took that drive from J450 to KAJ8.

A transport for Linux (SG_IO) is planned.

On macOS, building the package compiles a small C library with `cc`, so the
Xcode command line tools must be installed.

## Taking a drive dump

```sh
tapekit list
tapekit dump tape0 -o /var/tmp
```

`tapekit dump` saves the dump the drive is keeping, if it has one, as
`tapekit_<serial>_<date>_<time>.dmp`. It then forces a new dump and saves it
under the same name ending in `_f.dmp`. Forcing a dump replaces the one in the
drive, which is why the existing dump is saved first. `--no-force` saves only
the existing dump.

## Updating drive firmware

```sh
tapekit fwupdate tape0 LTO6_KAJ8.fcp_fh.fmrz --check
tapekit fwupdate tape0 LTO6_KAJ8.fcp_fh.fmrz
```

An update that is interrupted can leave the drive unusable, so `tapekit
fwupdate` first checks that:

- the LOAD ID and the RU name in the image header are those of the drive, which
  means the image is for its hardware level,
- the drive does not already have the firmware level of the image, and
- no cartridge is in the drive.

`--check` stops after these checks. Without it, the command asks for
confirmation, sends the image, and waits until the drive reports the new
firmware level. Do not power off the drive while it runs.

Known problem: the command returns before the drive has restarted. The LTO-6
drive reported the new level as soon as it had saved the image, and restarted
after the command had returned. Leave the drive powered on and connected until
it has restarted. In that run, sending the image and waiting took 87 seconds.

`tapekit list` reads the firmware level from the I/O Registry of macOS, which
keeps the level from when the host found the drive. It showed J450 after the
update while the drive itself answered KAJ8.

## Development

```sh
uv run pytest
uv run ruff check
```

## License

BSD-3-Clause. See [LICENSE](LICENSE).
