# Using the tapekit command

The `tapekit` command has three subcommands:

| Command | What it does | What it sends to the drive |
| --- | --- | --- |
| `tapekit list` | Lists the tape drives and the medium changers | Nothing |
| `tapekit dump` | Saves the drive dumps of an IBM tape drive | Read commands, and one that makes the drive take a dump |
| `tapekit fwupdate` | Updates the firmware of an IBM tape drive | Read commands, then the firmware image |

`tapekit dump` and `tapekit fwupdate` are written for IBM tape drives and
refuse other devices. Both have been run on one IBM LTO-6 drive
(ULTRIUM-TD6); the [README](../README.md) says what was run on which system.

Every command exits with status 0 on success and 1 on failure, with the
reason on standard error after `tapekit:`. A mistake in the arguments exits
with status 2.

## Device names and access

`tapekit list` prints one line for each device: the name the other commands
take, then what the host knows about the device.

```console
$ tapekit list
tape0	IBM ULTRIUM-TD6 KAJ8
```

The names depend on the operating system:

- **macOS**: `tape0`, `changer0`, and so on, in the order of the I/O
  Registry. The numbers can change when devices are attached or removed.
- **Linux**: the sg node, such as `/dev/sg3`. `sg3` is accepted as a short
  form. Opening a node needs read and write permission on it, which usually
  means running as root. `tapekit list` itself needs no special permission.

The firmware level that `tapekit list` shows is the one the host read when it
found the drive. It stays the same after a firmware update until the host
finds the drive again.

`tapekit dump` and `tapekit fwupdate` open the device for exclusive access.
They fail with `another process has the device` while another process, such
as a mounted altfs, has it. Two limits apply:

- On Linux the exclusive access covers the sg node only. A process that uses
  the drive through its st node (`/dev/nst0`) is not noticed.
- Exclusive access is per host. When a drive is attached to two hosts, as
  through the two ports of a Fibre Channel drive, one host does not see that
  the other is using it.

## Taking a drive dump

A drive dump is the debug log of the drive, for the vendor to analyze. The
drive keeps one dump at a time. It makes one by itself after some errors, and
the host can force a new one, which replaces the dump the drive was keeping.

```console
$ tapekit dump tape0 -o /var/tmp
/var/tmp/tapekit_1068000073_20261225_093005.dmp
/var/tmp/tapekit_1068000073_20261225_093005_f.dmp
```

`tapekit dump` first saves the dump the drive is keeping, if it has one, as
`tapekit_<serial>_<date>_<time>.dmp`. It then forces a new dump and saves it
under the same name ending in `_f.dmp`. The existing dump is saved first
because forcing one replaces it. The command prints the path of each file it
has saved, so a failure in the second step still leaves the first path on
standard output.

| Option | Effect |
| --- | --- |
| `-o DIR`, `--output-dir DIR` | Where to save the dumps. The directory must exist. The default is the current directory. |
| `--no-force` | Save only the dump the drive is keeping. Nothing in the drive changes. |
| `--chunk-size BYTES` | The most to read in one command. The default is 524288 (512 KiB). |

With `--no-force`, a drive that is keeping no dump gives no file. The command
says so on standard error and exits with status 0.

A file is written under a name ending in `.part` and renamed when it is
complete, so a `.dmp` file is never a dump that stopped halfway.

The dump of the LTO-6 drive was about 6.4 MB.

### Transfer size

The drive reference asks hosts to read the dump in pieces larger than 64 KiB
and smaller than 1 MiB. Some host paths cannot transfer the default 512 KiB
in one command. On Linux tapekit asks the kernel for the limit of the path
and reads in pieces within it, so `--chunk-size` is not needed there. On
macOS tapekit does not know the limit. If a read fails there, try a smaller
`--chunk-size`, such as 262144.

## Updating drive firmware

An update that is interrupted can leave the drive unusable. Run the checks
alone first, with `--check`:

```console
$ tapekit fwupdate tape0 LTO6_KAJ8.fcp_fh.fmrz --check
drive:  ULTRIUM-TD6 1068000073, level J450, load ID A1700D81, RU name AJEFAX81
image:  LTO6_KAJ8.fcp_fh.fmrz, level KAJ8, load ID A1700D81, RU name AJEFAX81
The image fits the drive and no cartridge is loaded. Nothing was written.
```

The checks are:

- The file is a firmware image: the length in its header is the size of the
  file.
- The image is for the hardware level of the drive: the LOAD ID and the RU
  name in the image header are those the drive reports.
- The drive does not already have the firmware level of the image.
- No cartridge is in the drive. A cartridge that was unloaded but left in the
  drive counts as in the drive: take it out.

Without `--check`, the command runs the same checks, asks for confirmation,
and writes the image:

```console
$ tapekit fwupdate tape0 LTO6_KAJ8.fcp_fh.fmrz
drive:  ULTRIUM-TD6 1068000073, level J450, load ID A1700D81, RU name AJEFAX81
image:  LTO6_KAJ8.fcp_fh.fmrz, level KAJ8, load ID A1700D81, RU name AJEFAX81
Write firmware level KAJ8 to drive 1068000073? [y/N] y
Sending the image. Do not power off the drive or disconnect it.
The drive now reports level KAJ8, load ID A1700D81, RU name AJEFAX81.
It may still restart to activate the firmware. Leave it powered on until it has.
```

After the last piece of the image, the command waits up to 15 minutes for the
drive to report the firmware level of the image. If the device disappears
from the host meanwhile, the command looks for the drive again by its serial
number.

| Option | Effect |
| --- | --- |
| `--check` | Run the checks and stop. Nothing is written. |
| `-y`, `--yes` | Do not ask before writing. Required when standard input is not a terminal. |
| `--allow-same-level` | Accept an image of the level the drive already has. |
| `--chunk-size BYTES` | The most to send in one command. The default is 65536 (64 KiB). |

### Known problem: the command returns before the drive restarts

The LTO-6 drive reported the new level as soon as it had saved the image, and
restarted only after the command had returned. Leave the drive powered on and
connected until it has restarted. In that run, sending the image and waiting
took 87 seconds.

## When a command fails

- **`cannot open ...: another process has the device`**: something else has
  the drive open. Unmount the file system that uses it, or stop the program.
- **`cannot open ...: Permission denied`** on Linux: run as root, or give
  your user read and write permission on the sg node.
- **`cannot open ...: no such device`**: the name is not one that `tapekit
  list` prints now. On macOS the numbers change when devices come and go.
- **`... is written for IBM tape drives, not for ...`**: the device is not an
  IBM tape drive.
- **`a cartridge is in the drive; take it out before updating the
  firmware`**: the cartridge is unloaded but still in the drive.
- **`the image is for another drive`**: the LOAD ID or the RU name differs.
  The message shows both sides. LTO-6, for one, has a separate image for each
  combination of full-height or half-height drive and Fibre Channel or SAS
  interface.
- **`... failed: CHECK CONDITION (0x02), sense ...`**: the drive refused a
  command. The three numbers are the sense key, the additional sense code,
  and its qualifier, to look up in the SCSI reference of the drive.
