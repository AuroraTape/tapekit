# Copyright 2026, Aurora Tape Project contributors. All rights reserved.
# SPDX-License-Identifier: BSD-3-Clause
import pytest
from drives import Drive, FirmwareDrive, IBMDrive, firmware_image, standard_data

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


def fwupdate(argv, device, capsys, tmp_path, image=None):
    path = tmp_path / "LTO6_KAJ8.fcp_fh.fmrz"
    path.write_bytes(firmware_image() if image is None else image)
    return run(["fwupdate", "tape0", str(path), *argv], device, capsys)


def test_fwupdate_check_writes_nothing(tmp_path, capsys):
    device = FirmwareDrive()
    status, out, err = fwupdate(["--check"], device, capsys, tmp_path)
    assert (status, err) == (0, "")
    assert out.splitlines() == [
        "drive:  ULTRIUM-TD6 1068000073, level J450, load ID A1700D81, RU name AJEFAX81",
        "image:  LTO6_KAJ8.fcp_fh.fmrz, level KAJ8, load ID A1700D81, RU name AJEFAX81",
        "The image fits the drive and no cartridge is loaded. Nothing was written.",
    ]
    assert 0x3B not in device.opcodes()


def test_fwupdate_yes(tmp_path, capsys):
    device = FirmwareDrive()
    status, out, err = fwupdate(["--yes", "--chunk-size", "256"], device, capsys, tmp_path)
    assert (status, err) == (0, "")
    assert out.splitlines()[-2:] == [
        "The drive now reports level KAJ8, load ID A1700D81, RU name AJEFAX81.",
        "It may still restart to activate the firmware. Leave it powered on until it has.",
    ]
    assert device.level == b"KAJ8"
    assert device.opcodes().count(0x3B) == 4


def test_fwupdate_without_a_terminal_needs_yes(tmp_path, capsys):
    device = FirmwareDrive()
    status, out, err = fwupdate([], device, capsys, tmp_path)
    assert status == 1
    assert "without --yes" in err
    assert 0x3B not in device.opcodes()


@pytest.mark.parametrize("answer, written", [("y", True), ("yes", True), ("", False), ("n", False)])
def test_fwupdate_asks_on_a_terminal(tmp_path, capsys, monkeypatch, answer, written):
    device = FirmwareDrive()
    prompts = []
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or answer)
    status, out, err = fwupdate([], device, capsys, tmp_path)
    assert prompts == ["Write firmware level KAJ8 to drive 1068000073? [y/N] "]
    assert (status == 0, 0x3B in device.opcodes()) == (written, written)


def test_fwupdate_wrong_image(tmp_path, capsys):
    device = FirmwareDrive()
    image = firmware_image(load_id=0xA1700D83, ru_name="AJEFAX83")
    status, out, err = fwupdate(["--yes"], device, capsys, tmp_path, image=image)
    assert (status, out) == (1, "")
    assert err.startswith("tapekit: the image is for another drive")
    assert 0x3B not in device.opcodes()


def test_fwupdate_same_level(tmp_path, capsys):
    device = FirmwareDrive(level=b"KAJ8")
    status, out, err = fwupdate(["--yes"], device, capsys, tmp_path)
    assert (status, err) == (1, "tapekit: the drive already has firmware level KAJ8\n")
    status, out, err = fwupdate(["--yes", "--allow-same-level"], device, capsys, tmp_path)
    assert status == 0
    assert 0x3B in device.opcodes()


def test_fwupdate_cartridge_loaded(tmp_path, capsys):
    device = FirmwareDrive()
    device.cartridge = b""
    status, out, err = fwupdate(["--yes"], device, capsys, tmp_path)
    assert (status, out) == (1, "")
    assert "a cartridge is loaded" in err
    assert 0x3B not in device.opcodes()


def test_fwupdate_damaged_image_is_refused_before_opening_the_drive(tmp_path, capsys):
    device = FirmwareDrive()
    status, out, err = fwupdate(["--yes"], device, capsys, tmp_path, image=firmware_image()[:-4])
    assert (status, out) == (1, "")
    assert "damaged or is not a firmware image" in err
    assert device.calls == []


def test_fwupdate_missing_image(tmp_path, capsys):
    device = FirmwareDrive()
    status, out, err = run(["fwupdate", "tape0", str(tmp_path / "none")], device, capsys)
    assert status == 1
    assert "No such file" in err
    assert device.calls == []
