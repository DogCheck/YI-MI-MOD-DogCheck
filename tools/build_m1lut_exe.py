#!/usr/bin/env python3
"""Build a standalone Windows one-file GUI for the M1 LUT converter.

PyInstaller is installed locally under work/pyi_build_deps (not system-wide):
  python -m pip install --target work/pyi_build_deps pyinstaller==6.22.3
Then run this script. It writes only to outputs/lut_m9/exe_build and outputs/lut_m9.
"""
from __future__ import annotations
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT.parents[1]
OUT = PROJECT / "outputs" / "lut_m9"
KIT_TOOLS = OUT / "M1_LUT_Converter" / "tools"
BUILD = OUT / "exe_build"
DEPS = ROOT / "work" / "pyi_build_deps"
ENTRY = ROOT / "tools" / "m1lut_gui.py"


def make_icon(path: Path):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((12, 12, 244, 244), radius=46, fill="#182430")
    d.rounded_rectangle((38, 38, 218, 218), radius=28, outline="#33475b", width=4)
    d.rounded_rectangle((60, 172, 196, 184), radius=6, fill="#e05a2b")
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 86)
    except OSError:
        font = ImageFont.load_default()
    d.text((128, 112), "M1", font=font, anchor="mm", fill="#ffffff")
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])


def main():
    if not (DEPS / "PyInstaller").exists():
        raise SystemExit(f"PyInstaller missing at {DEPS}")
    if not (KIT_TOOLS / "samples.npz").exists():
        raise SystemExit(f"Missing converter runtime at {KIT_TOOLS}")
    if not (KIT_TOOLS / "pack_m1_lut.py").exists():
        raise SystemExit(f"Missing converter runtime at {KIT_TOOLS}")
    BUILD.mkdir(parents=True, exist_ok=True)
    icon = BUILD / "m1lut.ico"
    make_icon(icon)
    sys.path.insert(0, str(DEPS))
    from PyInstaller.__main__ import run

    dist = BUILD / "dist"
    work = BUILD / "work"
    spec = BUILD / "spec"
    for p in (dist, work, spec):
        if p.exists():
            shutil.rmtree(p)
        p.mkdir(parents=True, exist_ok=True)
    # Stage an isolated source tree. The repository's original tools/cube2look.py
    # expects project image data; the kit's stripped modules use samples.npz only.
    # Keeping them away from the repository tools directory avoids PyInstaller
    # resolving the wrong same-named modules from the entry script's folder.
    src = BUILD / "src"
    if src.exists():
        shutil.rmtree(src)
    src.mkdir(parents=True)
    for name in ("films.py", "lut.py", "colour_model.py", "cube2look.py", "pack_m1_lut.py", "samples.npz"):
        shutil.copy2(KIT_TOOLS / name, src / name)
    staged_entry = src / "m1lut_gui.py"
    shutil.copy2(ENTRY, staged_entry)
    args = [
        str(staged_entry),
        "--noconfirm", "--clean", "--onefile", "--windowed", "--noupx",
        "--name", "M1LUT_Converter",
        "--distpath", str(dist),
        "--workpath", str(work),
        "--specpath", str(spec),
        "--icon", str(icon),
        "--paths", str(src),
        "--add-data", f"{src / 'samples.npz'};.",
        "--hidden-import", "cube2look",
        "--hidden-import", "pack_m1_lut",
        "--hidden-import", "colour_model",
        "--hidden-import", "films",
        "--hidden-import", "lut",
        "--exclude-module", "matplotlib",
        "--exclude-module", "scipy",
        "--exclude-module", "pandas",
        "--exclude-module", "IPython",
        "--exclude-module", "pytest",
    ]
    run(args)
    built = dist / "M1LUT_Converter.exe"
    if not built.exists():
        raise SystemExit("PyInstaller did not produce the EXE")
    final = OUT / "M1LUT转换工具.exe"
    shutil.copy2(built, final)
    print(f"Built: {final} ({final.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
