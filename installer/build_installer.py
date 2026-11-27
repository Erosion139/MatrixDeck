"""Builds installer/Output/MatrixDeck-Setup-<version>.exe on Windows.

1. installs the app's requirements + PyInstaller into a private build environment
2. bundles MatrixDeck into a standalone folder with PyInstaller (no Python needed to run it)
3. packs that folder into an installer with Inno Setup (installed with winget if missing)

Build files go to %LOCALAPPDATA%\\MatrixDeckBuild so nothing bulky lands in the project folder.
Run via build_installer.bat. --dry-run prints the steps without running them.
"""
import glob
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.dirname(HERE)
BUILD = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "MatrixDeckBuild")
DRY = "--dry-run" in sys.argv


def run(cmd, check=True):
    print("\n> " + subprocess.list2cmdline(cmd), flush=True)
    if DRY:
        return 0
    return subprocess.call(cmd) if not check else subprocess.check_call(cmd)


def find_iscc():
    cands = [shutil.which("ISCC"), shutil.which("iscc")]
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            sub = "Programs" if env == "LOCALAPPDATA" else ""
            cands += glob.glob(os.path.join(base, sub, "Inno Setup*", "ISCC.exe"))
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                try:
                    with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1",
                                        0, winreg.KEY_READ | view) as k:
                        loc = winreg.QueryValueEx(k, "InstallLocation")[0]
                        cands.append(os.path.join(loc, "ISCC.exe"))
                except OSError:
                    pass
    except ImportError:
        pass
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def main():
    sys.path.insert(0, SRC)
    import config
    version = config.APP_VERSION
    dist = os.path.join(BUILD, "dist")
    ico = os.path.join(SRC, "matrixdeck.ico")
    print(f"Building MatrixDeck {version}\n  project: {SRC}\n  build files: {BUILD}")

    # 1. dependencies
    run([sys.executable, "-m", "pip", "install", "--upgrade", "pip"])
    run([sys.executable, "-m", "pip", "install", "-r", os.path.join(SRC, "requirements.txt"), "pyinstaller>=6.0"])

    # 2. standalone app folder
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed",
         "--name", "MatrixDeck", "--icon", ico,
         "--add-data", f"{ico}{os.pathsep}.",
         "--distpath", dist, "--workpath", os.path.join(BUILD, "work"), "--specpath", BUILD,
         "--paths", SRC,
         "--hidden-import", "pystray._win32",
         "--hidden-import", "win32timezone",
         "--hidden-import", "comtypes.stream",
         "--collect-submodules", "comtypes",
         "--collect-submodules", "pycaw",
         "--collect-all", "pyaudiowpatch",
         os.path.join(SRC, "main.py")])
    exe = os.path.join(dist, "MatrixDeck", "MatrixDeck.exe")
    if not DRY and not os.path.isfile(exe):
        sys.exit(f"PyInstaller did not produce {exe}")

    # 3. installer
    iscc = find_iscc()
    if not iscc and not DRY:
        print("\nInno Setup (free installer compiler) isn't installed - installing it with winget...")
        run(["winget", "install", "--id", "JRSoftware.InnoSetup", "-e",
             "--accept-source-agreements", "--accept-package-agreements"], check=False)
        iscc = find_iscc()
    if not iscc and not DRY:
        sys.exit("Couldn't find Inno Setup. Install it from https://jrsoftware.org/isdl.php and run this again.")
    out_dir = os.path.join(HERE, "Output")
    run([iscc or "ISCC.exe", f"/DAppVersion={version}", f"/DSrcDir={SRC}",
         f"/DDistDir={os.path.join(dist, 'MatrixDeck')}", f"/O{out_dir}",
         os.path.join(HERE, "MatrixDeck.iss")])
    setup = os.path.join(out_dir, f"MatrixDeck-Setup-{version}.exe")
    print(f"\nInstaller ready:\n  {setup}")
    if not DRY and os.name == "nt" and not os.environ.get("CI"):
        subprocess.call(["explorer", "/select,", setup])


if __name__ == "__main__":
    main()
