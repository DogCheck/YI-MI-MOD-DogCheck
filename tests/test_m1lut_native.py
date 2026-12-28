#!/usr/bin/env python3
"""Regression checks for the small native M1 LUT converter."""
from __future__ import annotations

import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT.parents[1]
OUT = PROJECT / "outputs" / "lut_m9_native"
EXE = OUT / "M1LUT转换工具.exe"
BUILD = ROOT / "tools" / "build_m1lut_native.py"
KIT = PROJECT / "outputs" / "lut_m9" / "M1_LUT_Converter" / "tools"
EXAMPLE = PROJECT / "outputs" / "lut_m9" / "tool_qa" / "示例色彩.cube"
QA = ROOT / "work" / "native_qa"
MAGIC = 0x3141334C
PROFILE_SIZE = 352


def run_cli(*args: object) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(EXE), "--cli", *map(str, args)],
        cwd=ROOT,
        timeout=40,
    )


def bank_bytes(profiles: list[bytes]) -> bytes:
    data = bytearray(struct.pack("<4I", MAGIC, len(profiles), PROFILE_SIZE, 0))
    for profile in profiles:
        assert len(profile) == PROFILE_SIZE
        data.extend(profile)
    checksum = (-sum(struct.unpack_from(f"<{len(data) // 4}I", data))) & 0xFFFFFFFF
    struct.pack_into("<I", data, 12, checksum)
    return bytes(data)


def validate_bank(path: Path) -> list[bytes]:
    data = path.read_bytes()
    magic, count, size, _ = struct.unpack_from("<4I", data, 0)
    assert (magic, size) == (MAGIC, PROFILE_SIZE)
    assert 1 <= count <= 26
    assert len(data) == 16 + count * PROFILE_SIZE
    assert sum(struct.unpack_from(f"<{len(data) // 4}I", data)) & 0xFFFFFFFF == 0
    profiles = []
    for i in range(count):
        rec = data[16 + i * PROFILE_SIZE:16 + (i + 1) * PROFILE_SIZE]
        mode, key = struct.unpack_from("<II", rec, 104)
        assert mode == 40 and key >> 24 == 0x6C
        assert rec[89] == 0
        assert sum(rec[i] + rec[i + 1] for i in range(72, 88)) == 4095
        assert any(rec[132:352])
        profiles.append(rec)
    return profiles


def main() -> None:
    assert BUILD.exists() and EXAMPLE.exists() and KIT.exists()
    subprocess.run([sys.executable, str(BUILD)], cwd=ROOT, check=True)
    if QA.exists():
        shutil.rmtree(QA)
    QA.mkdir(parents=True)

    reference = QA / "reference" / "M1LUT.BIN"
    reference.parent.mkdir()
    subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(KIT / "pack_m1_lut.py"),
         str(EXAMPLE), "--out", str(reference)],
        cwd=ROOT,
        check=True,
        timeout=60,
    )

    native = QA / "native" / "M1LUT.BIN"
    started = time.perf_counter()
    result = run_cli("--out", native, EXAMPLE)
    convert_seconds = time.perf_counter() - started
    assert result.returncode == 0, result.returncode
    ref_profiles = validate_bank(reference)
    nat_profiles = validate_bank(native)
    assert len(ref_profiles) == len(nat_profiles) == 1
    record_diffs = sum(a != b for a, b in zip(ref_profiles[0][:89], nat_profiles[0][:89]))
    assert record_diffs <= 3, record_diffs

    duplicate = QA / "duplicate" / "M1LUT.BIN"
    duplicate.parent.mkdir()
    result = run_cli("--append", reference, EXAMPLE, "--out", duplicate)
    assert result.returncode == 1 and not duplicate.exists()

    renamed_cube = QA / "测试色.cube"
    shutil.copy2(EXAMPLE, renamed_cube)
    appended = QA / "append" / "M1LUT.BIN"
    appended.parent.mkdir()
    result = run_cli("--append", reference, renamed_cube, "--out", appended)
    assert result.returncode == 0, result.returncode
    appended_profiles = validate_bank(appended)
    assert len(appended_profiles) == 2
    assert appended_profiles[0] == ref_profiles[0]

    inplace_dir = QA / "inplace"
    inplace_dir.mkdir()
    inplace = inplace_dir / "M1LUT.BIN"
    shutil.copy2(reference, inplace)
    result = run_cli("--append", inplace, renamed_cube, "--out", inplace)
    assert result.returncode == 0, result.returncode
    assert len(validate_bank(inplace)) == 2
    backup = inplace.with_name(inplace.name + ".bak")
    assert backup.exists() and backup.read_bytes() == reference.read_bytes()

    corrupt = QA / "corrupt.bin"
    bad = bytearray(reference.read_bytes())
    bad[-1] ^= 1
    corrupt.write_bytes(bad)
    result = run_cli("--append", corrupt, renamed_cube, "--out", QA / "badout" / "M1LUT.BIN")
    assert result.returncode == 1

    full = QA / "full.bin"
    profiles = []
    for i in range(26):
        profile = bytearray(ref_profiles[0])
        struct.pack_into("<I", profile, 108, 0x6C000000 | (1000 + i))
        profiles.append(bytes(profile))
    full.write_bytes(bank_bytes(profiles))
    result = run_cli("--append", full, renamed_cube, "--out", QA / "fullout" / "M1LUT.BIN")
    assert result.returncode == 1

    started = time.perf_counter()
    result = subprocess.run([str(EXE), "--smoke-gui"], cwd=ROOT, timeout=10)
    smoke_seconds = time.perf_counter() - started
    assert result.returncode == 0 and smoke_seconds < 6.0, (result.returncode, smoke_seconds)
    result = subprocess.run([str(EXE), "--smoke-gui", str(EXAMPLE)], cwd=ROOT, timeout=10)
    assert result.returncode == 0

    print(
        "OK native M1LUT:",
        f"exe={EXE.stat().st_size} bytes,",
        f"convert={convert_seconds:.2f}s,",
        f"record_diffs={record_diffs}/89,",
        f"gui_smoke={smoke_seconds:.2f}s",
    )


if __name__ == "__main__":
    main()
