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

On macOS, building the package compiles a small C library with `cc`, so the
Xcode command line tools must be installed.

## Device names

`tapekit list` prints the tape drives and the medium changers with the names
the other commands take. The names depend on the operating system:

- macOS: `tape0`, `changer0`, and so on, in the order of the I/O Registry.
- Linux: the sg node, such as `/dev/sg3`. Opening it needs read and write
  permission on the node, which usually means running as root.

Both transports open the device for exclusive access, and fail when another
process, such as a mounted altfs, has it. On Linux this covers the sg node
only. A process that uses the drive through its st node (`/dev/nst0`) is not
noticed.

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
update while the drive itself answered KAJ8. On Linux the level comes from
sysfs, which also keeps what the host read when it found the drive.

## Development

```sh
uv run pytest
uv run ruff check
```

## License

BSD-3-Clause. See [LICENSE](LICENSE).
