"""Make the program that people download, for the system this runs on: Listlark with a Python of its own, so that
nothing has to be installed first.

    python3 packaging/build.py [--out dist] [--cache build/downloads]

    macOS      Listlark-macOS.dmg        Listlark.app, for Macs with Apple's chips and with Intel's
    Windows    Listlark-Windows.exe      an installer (needs Inno Setup 6)
    Linux      Listlark-Linux.tar.gz     a folder with everything (x86-64)

It takes the Python of https://github.com/astral-sh/python-build-standalone, which can be moved from one folder to
another, and pypdf (to read a CV in PDF), and checks that both are the files named here before using them. Nothing is
signed with a developer's certificate: the README says how to open it the first time. `packaging/try_it.py` tries
the result, and `.github/workflows/downloads.yml` does all of it on the three systems.
"""

import argparse
import hashlib
import plistlib
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "packaging"
sys.path.insert(0, str(ROOT))

from listlark import __version__, bundle  # noqa: E402 — found once the folder above is known

PYTHON, RELEASE = "3.14.11", "20261215"
PYTHONS = f"https://github.com/astral-sh/python-build-standalone/releases/download/{RELEASE}"
RUNTIMES = {        # what each one is made for: its sha256
    "aarch64-apple-darwin": "31560ea435133f1f81691492e56a84471e618ce242a835eb87e24c79c57c993c",
    "x86_64-apple-darwin": "9e108fdb39f20ebcd1e618c3ece8d34e9b98731429e5f81729c867e94604b191",
    "x86_64-pc-windows-msvc": "2f672c11688b2da2978d8cdad544ae6b8260e015a913f0890b57855da0d7a69d",
    "x86_64-unknown-linux-gnu": "af8720bd1e0d71d84f3da6cbf0d8ac93fc1bc381e868f173c880a3f134bd0b19",
}
PYPDF = "pypdf-7.4.2-py3-none-any.whl"
PYPDF_AT = ("https://files.pythonhosted.org/packages/22/9e/d1dfa9f3fe72390050fff365c34137aab93f9d46771046fdd33ba0281ada/"
            + PYPDF)
PYPDF_SHA256 = "50c057d2928b337757944aff50d9da4f72666381f9f94f3684f490f1380bd3f7"

# What Listlark never uses of that Python: windows of its own (Tk), headers, manuals, the tests, and Python again as a
# library (the interpreter has all of it inside). On Windows, "lib" is also the folder of Python's library
UNUSED = ("include", "tcl", "libs", "Scripts", "lib/pkgconfig", "lib/tcl*", "lib/tk*", "lib/itcl*",
          "lib/thread[0-9]*", "lib/libtcl*", "lib/libpython*", "bin/idle*", "bin/pip*", "bin/pydoc*", "bin/*-config",
          "DLLs/tcl*", "DLLs/libtommath*", "DLLs/_tkinter*", "DLLs/_test*", "DLLs/_ctypes_test*", "DLLs/xxlimited*")
UNUSED_LIBRARY = ("idlelib", "tkinter", "turtledemo", "turtle.py", "test", "ensurepip", "config-*",
                  "lib-dynload/_tkinter*", "lib-dynload/_test*", "lib-dynload/_ctypes_test*", "lib-dynload/xx*")
KINDS = {".py", ".html", ".css", ".js", ".png", ".svg", ".ico", ".webmanifest"}     # the files of the app, and nothing else
NOTICE = f"""Listlark comes with these programs, each under its own license:

Python {PYTHON}, and the libraries it is built with: LICENSE.txt in the folder of Python's library, and
    https://gregoryszorc.com/docs/python-build-standalone/main/running.html#licensing
pypdf (BSD-3-Clause) and pip (MIT): the folders that end in .dist-info of site-packages
"""


def fetch(url, sha256, cache):
    """The file at `url`, from the cache if it is there. It has to be the one that is expected."""
    file = cache / url.rsplit("/", 1)[1].replace("%2B", "+")
    if not file.is_file():
        print(f"Downloading {file.name}")
        cache.mkdir(parents=True, exist_ok=True)
        part = file.with_name(file.name + ".part")
        with urllib.request.urlopen(url, timeout=120) as answer, open(part, "wb") as f:
            shutil.copyfileobj(answer, f)
        part.replace(file)
    found = hashlib.sha256(file.read_bytes()).hexdigest()
    if found != sha256:
        file.unlink()
        sys.exit(f"{file.name} is not the file that was expected (sha256 {found})")
    return file


def runtime(target, into, cache):
    """The Python for `target` in the folder `into`, without what Listlark does not use, and with pypdf."""
    name = f"cpython-{PYTHON}%2B{RELEASE}-{target}-install_only_stripped.tar.gz"
    parts = into.with_name(into.name + ".parts")
    with tarfile.open(fetch(f"{PYTHONS}/{name}", RUNTIMES[target], cache)) as archive:
        # (its manuals and terminals have names that differ only in upper and lower case: not every disk takes them)
        archive.extractall(parts, filter=lambda member, path: None if member.name.startswith("python/share/")
                           else tarfile.tar_filter(member, path))
    (parts / "python").rename(into)
    parts.rmdir()
    library = library_of(into)
    for folder, patterns in ((into, UNUSED), (library, UNUSED_LIBRARY)):
        for pattern in patterns:
            for found in folder.glob(pattern):
                shutil.rmtree(found) if found.is_dir() and not found.is_symlink() else found.unlink()
    with zipfile.ZipFile(fetch(PYPDF_AT, PYPDF_SHA256, cache)) as wheel:
        wheel.extractall(library / "site-packages")
    (into / bundle.MARK).write_text(f"The Python {PYTHON} that comes with Listlark ({target}, {RELEASE})\n", "utf-8")
    return into


def library_of(python):
    return next(folder for folder in (python / "Lib", *python.glob("lib/python3.*")) if (folder / "os.py").is_file())


def compile_library(python, runner):
    """Its library, compiled once here and not at every start: the program does not write in its own folder. `runner`
    is the interpreter that does it (of the same version: what comes out is good for any computer)."""
    subprocess.run([runner, "-m", "compileall", "-q", "-j", "0", "-s", str(python), "-p", "python",
                    "-x", r"site-packages.pip\b", "--invalidation-mode", "unchecked-hash", str(library_of(python))],
                   check=True)


def code(into):
    """The code of Listlark and its page."""
    skip = shutil.ignore_patterns("__pycache__", ".*")
    for name in ("listlark", "web"):
        shutil.copytree(ROOT / name, into / name, ignore=skip)
    odd = [str(f.relative_to(into)) for f in into.rglob("*") if f.is_file() and f.suffix not in KINDS]
    if odd:
        sys.exit(f"Files that are not of the app: {', '.join(odd)}")
    shutil.copy(ROOT / "LICENSE", into / "LICENSE.txt")
    (into / "THIRD-PARTY.txt").write_text(NOTICE, "utf-8")


# ---------- each system ----------

def macos(work, out, cache):
    contents = work / "disk" / "Listlark.app" / "Contents"
    resources = contents / "Resources"
    resources.mkdir(parents=True)
    pythons = {"arm64": runtime("aarch64-apple-darwin", resources / "python-arm64", cache),
               "x86_64": runtime("x86_64-apple-darwin", resources / "python-x86_64", cache)}
    here = subprocess.run(["uname", "-m"], capture_output=True, text=True, check=True).stdout.strip()
    for python in pythons.values():
        compile_library(python, bundle.python_in(pythons[here]))
    code(resources / "app")
    shutil.copy(HERE / "icons" / "icon.icns", resources / "listlark.icns")
    (contents / "MacOS").mkdir()
    subprocess.run(["clang", "-Os", "-Wall", "-Werror", "-arch", "arm64", "-arch", "x86_64", "-mmacosx-version-min=11.0",
                    "-o", contents / "MacOS" / "Listlark", HERE / "launcher_macos.c"], check=True)
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump({
            "CFBundleName": "Listlark", "CFBundleDisplayName": "Listlark", "CFBundleExecutable": "Listlark",
            "CFBundleIdentifier": "io.github.dirualv.listlark", "CFBundleIconFile": "listlark.icns",
            "CFBundlePackageType": "APPL", "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundleShortVersionString": __version__, "CFBundleVersion": __version__,
            "CFBundleDevelopmentRegion": "en", "CFBundleLocalizations": ["en", "es", "de"],
            "LSMinimumSystemVersion": "11.0", "LSApplicationCategoryType": "public.app-category.productivity",
            "NSHighResolutionCapable": True,
        }, f)
    app = contents.parent
    # Without a developer's certificate ("-"): it says that nothing has changed since it was made, not who made it.
    # An app with no signature at all is said to be damaged on Apple's chips, and cannot be opened in any way
    subprocess.run(["codesign", "--force", "--sign", "-", "--timestamp=none", app], check=True)
    subprocess.run(["codesign", "--verify", "--strict", app], check=True)
    (work / "disk" / "Applications").symlink_to("/Applications")
    result = out / "Listlark-macOS.dmg"
    subprocess.run(["hdiutil", "create", "-quiet", "-ov", "-volname", "Listlark", "-srcfolder", work / "disk",
                    "-fs", "HFS+", "-format", "ULMO", result], check=True)
    return result


def windows(work, out, cache):
    folder = work / "Listlark"
    folder.mkdir()
    python = runtime("x86_64-pc-windows-msvc", folder / "python", cache)
    compile_library(python, python / "python.exe")
    code(folder / "app")
    shutil.copy(HERE / "icons" / "icon.ico", folder / "listlark.ico")
    compiler = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    subprocess.run([compiler, "/Qp", f"/DVersion={__version__}", f"/DSource={folder}", f"/DOutput={out}",
                    HERE / "listlark_windows.iss"], check=True)
    return out / "Listlark-Windows.exe"


def linux(work, out, cache):
    folder = work / "Listlark"
    folder.mkdir()
    python = runtime("x86_64-unknown-linux-gnu", folder / "python", cache)
    compile_library(python, bundle.python_in(python))
    code(folder / "app")
    shutil.copy(HERE / "listlark_linux.sh", folder / "listlark")
    (folder / "listlark").chmod(0o755)

    def nobody(member):
        member.uid = member.gid = 0
        member.uname = member.gname = ""
        return member
    result = out / "Listlark-Linux.tar.gz"
    with tarfile.open(result, "w:gz") as archive:
        archive.add(folder, "Listlark", filter=nobody)
    return result


def main():
    parser = argparse.ArgumentParser(description="Make the program that people download, for this system")
    parser.add_argument("--out", type=Path, default=ROOT / "dist", help="where to leave it")
    parser.add_argument("--cache", type=Path, default=ROOT / "build" / "downloads", help="where to keep the downloads")
    args = parser.parse_args()
    make = {"darwin": macos, "win32": windows, "linux": linux}.get(sys.platform)
    if make is None:
        sys.exit("There is no program for this system")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = out / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    result = make(work, out, args.cache.resolve())
    shutil.rmtree(work)
    print(f"{result}  {result.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
