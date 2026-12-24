# SPDX-License-Identifier: BSD-3-Clause
import pytest
from drives import Drive, IBMDrive, standard_data

from tapekit import __version__
from tapekit.cli import main
from tapekit.fake import FakeTransport

KEPT = b"kept" * 100
FORCED = b"forced!!" * 3


def run(argv, device, capsys):
    status = main(argv, transport=lambda: FakeTransport({"tape0": device}))
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def test_version(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out == f"tapekit {__version__}\n"


def test_no_command_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2


def test_list(capsys):
    assert run(["list"], Drive(), capsys) == (0, "tape0\tfake device\n", "")


def test_dump(tmp_path, capsys):
    device = IBMDrive(dump=KEPT, forced_dump=FORCED)
    status, out, err = run(["dump", "tape0", "-o", str(tmp_path)], device, capsys)
    paths = sorted(tmp_path.iterdir())
    assert (status, err) == (0, "")
    assert out.splitlines() == [str(path) for path in paths]
    assert [path.read_bytes() for path in paths] == [KEPT, FORCED]


def test_dump_no_force(tmp_path, capsys):
    device = IBMDrive(dump=KEPT)
    status, out, err = run(["dump", "tape0", "-o", str(tmp_path), "--no-force"], device, capsys)
    (path,) = tmp_path.iterdir()
    assert (status, out, err) == (0, f"{path}\n", "")
    assert not path.name.endswith("_f.dmp")
    assert 0x1D not in device.opcodes()


def test_dump_no_force_when_the_drive_keeps_no_dump(tmp_path, capsys):
    status, out, err = run(["dump", "tape0", "-o", str(tmp_path), "--no-force"], IBMDrive(), capsys)
    assert (status, out) == (0, "")
    assert "keeping no dump" in err
    assert list(tmp_path.iterdir()) == []


def test_dump_chunk_size(tmp_path, capsys):
    device = IBMDrive(dump=KEPT)
    run(["dump", "tape0", "-o", str(tmp_path), "--no-force", "--chunk-size", "128"], device, capsys)
    assert {call.data_in_len for call in device.calls if call.cdb[:2] == b"\x3c\x02"} == {128, 16}


def test_dump_unknown_device(tmp_path, capsys):
    status, out, err = run(["dump", "tape7", "-o", str(tmp_path)], IBMDrive(), capsys)
    assert (status, out, err) == (1, "", "tapekit: no such device: tape7\n")


def test_dump_output_directory_missing(tmp_path, capsys):
    device = IBMDrive(dump=KEPT)
    status, out, err = run(["dump", "tape0", "-o", str(tmp_path / "missing")], device, capsys)
    assert (status, out) == (1, "")
    assert "is not a directory" in err
    assert device.calls == []


def test_dump_unsupported_drive(tmp_path, capsys):
    device = IBMDrive(standard=standard_data(vendor=b"HP", product=b"Ultrium 5-SCSI"))
    status, out, err = run(["dump", "tape0", "-o", str(tmp_path)], device, capsys)
    assert (status, out) == (1, "")
    assert err == (
        "tapekit: taking a dump is written for IBM tape drives, not for HP Ultrium 5-SCSI\n"
    )


def test_dump_reports_the_first_file_when_the_forced_dump_fails(tmp_path, capsys):
    device = IBMDrive(dump=KEPT)
    del device._handlers[0x1D]
    status, out, err = run(["dump", "tape0", "-o", str(tmp_path)], device, capsys)
    (path,) = tmp_path.iterdir()
    assert (status, out) == (1, f"{path}\n")
    assert err.startswith("tapekit: SEND DIAGNOSTIC failed: CHECK CONDITION")
