#!/usr/bin/env python3
"""Build the small native Windows LUT converter with the in-box C# compiler."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT.parents[1]
OUT = Path(os.getenv("M1_NATIVE_OUT", PROJECT / "outputs" / "lut_m9_native"))
SOURCE = ROOT / "tools" / "m1lut_native" / "M1LutTool.cs"
SAMPLES = PROJECT / "outputs" / "lut_m9" / "M1_LUT_Converter" / "tools" / "samples.npz"
ICON = PROJECT / "outputs" / "lut_m9" / "exe_build" / "m1lut.ico"
CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")


def main() -> None:
    if not CSC.exists():
        raise SystemExit(f".NET Framework C# compiler missing: {CSC}")
    if not SAMPLES.exists():
        raise SystemExit(f"Embedded samples missing: {SAMPLES}")
    if not SOURCE.exists():
        raise SystemExit(f"Source missing: {SOURCE}")

    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / "M1LUT转换工具.exe"
    command = [
        str(CSC),
        "/nologo",
        "/target:winexe",
        "/optimize+",
        "/platform:x64",
        "/debug-",
        f"/out:{target}",
        "/reference:System.dll",
        "/reference:System.Core.dll",
        "/reference:System.Drawing.dll",
        "/reference:System.Windows.Forms.dll",
        "/reference:System.IO.Compression.dll",
        f"/resource:{SAMPLES},samples.npz",
    ]
    if ICON.exists():
        command.append(f"/win32icon:{ICON}")
    command.append(str(SOURCE))
    subprocess.run(command, check=True)
    if ICON.exists():
        shutil.copy2(ICON, OUT / "M1LUT转换工具.ico")
    data = target.read_bytes()
    print(f"Built: {target}")
    print(f"Size: {len(data)} bytes")
    print(f"SHA-256: {hashlib.sha256(data).hexdigest().upper()}")


if __name__ == "__main__":
    main()
