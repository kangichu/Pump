"""
build.py — one-click build script for Pump.

Steps:
  1. Runs PyInstaller with pump.spec  → produces dist\Pump\
  2. (Optional) Compiles the Inno Setup installer → produces installer_output\Pump-Setup-x.x.x.exe

Usage
-----
    # Just the EXE bundle:
    .\\venv\\Scripts\\python build.py

    # EXE bundle + Windows installer (requires Inno Setup to be installed):
    .\\venv\\Scripts\\python build.py --installer
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_PYTHON = ROOT / "venv" / "Scripts" / "python.exe"
VENV_PYINST = ROOT / "venv" / "Scripts" / "pyinstaller.exe"
SPEC        = ROOT / "pump.spec"
DIST_DIR    = ROOT / "dist" / "Pump"
ISS_SCRIPT  = ROOT / "installer.iss"
OUT_DIR     = ROOT / "installer_output"

# Common Inno Setup install locations
_ISCC_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files (x86)\Inno Setup 5\ISCC.exe"),
]


def _run(cmd: list, label: str) -> None:
    print(f"\n{'='*60}")
    print(f"  {label}")
    print(f"{'='*60}")
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        print(f"\n[ERROR] {label} failed with exit code {result.returncode}.")
        sys.exit(result.returncode)
    print(f"\n[OK] {label} completed.")


def build_exe() -> None:
    # Clean previous build artefacts
    for d in (ROOT / "build", ROOT / "dist"):
        if d.exists():
            shutil.rmtree(d)
            print(f"Cleaned: {d}")

    _run(
        [str(VENV_PYINST), str(SPEC), "--noconfirm"],
        "PyInstaller — building EXE bundle",
    )

    if DIST_DIR.exists():
        print(f"\n[OK] EXE bundle ready at:  {DIST_DIR}")
    else:
        print("\n[ERROR] dist\\Pump\\ not found after build.")
        sys.exit(1)


def build_installer() -> None:
    iscc: Path | None = None
    for candidate in _ISCC_CANDIDATES:
        if candidate.exists():
            iscc = candidate
            break

    if iscc is None:
        # Try PATH
        found = shutil.which("iscc") or shutil.which("ISCC")
        if found:
            iscc = Path(found)

    if iscc is None:
        print(
            "\n[ERROR] Inno Setup compiler (ISCC.exe) not found.\n"
            "  Download from https://jrsoftware.org/isdl.php and install, then re-run."
        )
        sys.exit(1)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    _run(
        [str(iscc), str(ISS_SCRIPT)],
        "Inno Setup — building Windows installer",
    )

    installers = list(OUT_DIR.glob("Pump-Setup-*.exe"))
    if installers:
        print(f"\n[OK] Installer ready at:  {installers[0]}")
    else:
        print("\n[WARN] Build finished but no installer .exe found in installer_output\\.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Pump desktop app")
    parser.add_argument(
        "--installer",
        action="store_true",
        help="Also compile an Inno Setup installer after building the EXE",
    )
    args = parser.parse_args()

    build_exe()
    if args.installer:
        build_installer()

    print("\nDone.")


if __name__ == "__main__":
    main()
