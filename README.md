# tapekit

tapekit sends SCSI commands to tape drives from Python. It does not depend on
LTFS, so it can be installed on machines that have no LTFS software.

The package is at an early stage. It currently has:

- `tapekit.transport`: the interface that carries a CDB to a device and returns
  the SCSI status, the data, and the sense data.
- `tapekit.fake`: a transport that answers from Python handlers, for testing
  command sequences without a drive.
- `tapekit.commands.inquiry`: INQUIRY, including vital product data pages.

Transports for Linux (SG_IO) and macOS (IOKit), a drive dump tool, and a
firmware update tool are planned.

## Development

```sh
uv run pytest
uv run ruff check
```

## License

BSD-3-Clause. See [LICENSE](LICENSE).
