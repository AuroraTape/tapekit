# Using tapekit from the Python prompt

The `tapekit` command covers two tasks. For anything else, such as reading a
page the command does not print or trying a command on a drive, tapekit is a
library you can drive by hand from the Python prompt. This page walks through
a session: open a drive, read what identifies it, look at an error, and send
a CDB of your own.

The session below is against an IBM LTO-6 drive with no cartridge in it. The
serial number is made up.

## Starting

In a source tree, `uv run python` starts Python with tapekit installed. On
Linux, opening a drive usually needs root:

```sh
sudo .venv/bin/python
```

`system_transport()` returns the transport for the operating system: IOKit on
macOS, the sg driver on Linux.

```python
>>> from tapekit.system import system_transport
>>> t = system_transport()
>>> t.enumerate()
[DeviceInfo(name='tape0', description='IBM ULTRIUM-TD6 KAJ8')]
>>> t.open("tape0")
```

`enumerate` sends nothing to the devices. `open` takes the device for
exclusive access and also sends nothing. It raises `TransportError` when
another process has the device. On Linux the names are sg nodes, such as
`/dev/sg3`.

A transport holds one device at a time. Call `t.close()` when you are done,
or other programs cannot open the drive until Python exits.

## Reading what identifies the drive

The modules under `tapekit.commands` each wrap one SCSI command. They build
the CDB, send it, and read the answer.

```python
>>> from tapekit.commands import inquiry
>>> info = inquiry.inquiry(t)
>>> info.vendor, info.product, info.revision
('IBM', 'ULTRIUM-TD6', 'KAJ8')
>>> info.device_type == inquiry.DEVICE_TYPE_TAPE
True
>>> inquiry.unit_serial_number(t)
'1068000073'
```

`info.raw` is the whole answer in bytes, for the fields tapekit does not name.

`inquiry_vpd` returns the body of a vital product data page, without its
4-byte header. Page 0x03 of an IBM drive is the Firmware Designation page,
which `tapekit.firmware` can read into fields:

```python
>>> page = inquiry.inquiry_vpd(t, 0x03)
>>> page[4:8].hex(), page[8:12]
('a1700d81', b'KAJ8')
>>> from tapekit import firmware
>>> print(firmware.read_designation(t))
level KAJ8, load ID A1700D81, RU name AJEFAX81
```

## Looking at an error

A command the drive completes with a status other than GOOD raises
`ScsiError`. TEST UNIT READY fails on a drive with no cartridge, which makes
it a harmless way to see one:

```python
>>> from tapekit import ScsiError
>>> from tapekit.commands import test_unit_ready
>>> try:
...     test_unit_ready.test_unit_ready(t)
... except ScsiError as e:
...     error = e
...
>>> print(error)
TEST UNIT READY failed: CHECK CONDITION (0x02), sense NOT READY (2/3A/00)
>>> error.sense.key, hex(error.sense.asc), error.sense.ascq
(2, '0x3a', 0)
>>> error.result.status
2
```

`error.sense` holds the sense key, the additional sense code, and its
qualifier. 2/3A/00 is MEDIUM NOT PRESENT. `error.result` is what the
transport returned: the status byte, the data, and the raw sense data.

The other errors tapekit raises are also subclasses of `TapekitError`:

| Exception | Meaning |
| --- | --- |
| `TransportError` | The command did not reach the device, or the device did not answer. A timeout is one. |
| `ScsiError` | The device completed the command with a status other than GOOD. |
| `ResponseError` | The device returned GOOD with data that cannot be interpreted. |
| `UnsupportedError` | The device is not one the operation is written for. |

## Sending a CDB of your own

`t.execute` sends any CDB. The data direction follows from the arguments:
`data_in_len` is the most bytes to receive, and `data_out` is the bytes to
send. `timeout` is in seconds and is required.

Here is INQUIRY built by hand, asking for 36 bytes:

```python
>>> r = t.execute(bytes([0x12, 0, 0, 0, 36, 0]), timeout=60, data_in_len=36)
>>> r.status
0
>>> r.data[8:36]
b'IBM     ULTRIUM-TD6     KAJ8'
```

`execute` does not raise for a status other than GOOD. It returns the status
and the sense data, and `parse_sense` reads them:

```python
>>> from tapekit import parse_sense
>>> r = t.execute(bytes(6), timeout=60)      # TEST UNIT READY
>>> r.status
2
>>> print(parse_sense(r.sense))
NOT READY (2/3A/00)
```

To have a failure raised instead, send the CDB through `run`, as the command
modules do. It returns the data-in bytes:

```python
>>> from tapekit.commands import run
>>> data = run(t, "INQUIRY", bytes([0x12, 0, 0, 0, 36, 0]), timeout=60, data_in_len=36)
```

`execute` sends what you give it. A drive carries out ERASE, WRITE, or FORMAT
MEDIUM the same way it answers INQUIRY, and tapekit does not check that a
CDB is harmless. Check the CDB against the SCSI reference of the drive before
sending it.

```python
>>> t.close()
```

## Trying it without a drive

`tapekit.fake` is a transport that answers from Python. It is what the tests
use, and it lets you try the calls above on a machine with no drive.

```python
>>> from tapekit.fake import FakeDevice, FakeTransport
>>> data = bytearray(36)
>>> data[0] = 0x01                          # sequential-access device
>>> data[4] = len(data) - 5                 # additional length
>>> data[8:16] = b"ACME".ljust(8)
>>> data[16:32] = b"TAPE-1".ljust(16)
>>> data[32:36] = b"0001"
>>> device = FakeDevice()
>>> device.on(0x12, bytes(data))            # the answer to INQUIRY
>>> f = FakeTransport({"fake0": device})
>>> f.open("fake0")
>>> inquiry.inquiry(f).product
'TAPE-1'
```

A fake device refuses the commands it has no answer for, and records every
command it receives:

```python
>>> print(parse_sense(f.execute(bytes(6), timeout=1).sense))
ILLEGAL REQUEST (5/20/00)
>>> [call.cdb.hex() for call in device.calls]
['12000000ff00', '000000000000']
```

`device.on` also takes a function of the CDB and the data-out bytes, for
answers that depend on the command, and a `Result` for a status other than
GOOD.
