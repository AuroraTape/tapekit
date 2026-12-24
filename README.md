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

On a real drive, the macOS transport and `tapekit dump` have been run once,
against an IBM LTO-6 drive (ULTRIUM-TD6) on an Intel Mac.

A transport for Linux (SG_IO) and a firmware update tool are planned.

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

## Development

```sh
uv run pytest
uv run ruff check
```

## License

BSD-3-Clause. See [LICENSE](LICENSE).
