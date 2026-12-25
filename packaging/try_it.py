"""Try the program that `packaging/build.py` made, the way a person uses it: open it, use its page, open it again,
quit, and throw it away. Everything goes to a data folder made for it, on a free port, and no window is opened.

    python3 packaging/try_it.py dist/Listlark-macOS.dmg [--with-the-system]

`--with-the-system` also has it start by itself, and installs it on Windows: that changes the computer it runs on, and
is meant for one that is thrown away afterwards (see .github/workflows/downloads.yml).
"""

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

VERSION = re.search(r'__version__ = "(.+)"', (Path(__file__).resolve().parent.parent / "listlark/__init__.py")
                    .read_text("utf-8")).group(1)


def say(text):
    print(f"  {text}", flush=True)


def wait_for(what, reason, seconds=30):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        found = what()
        if found:
            return found
        time.sleep(0.1)
    sys.exit(f"Failed: {reason}")


def check(right, reason):
    if not right:
        sys.exit(f"Failed: {reason}")


class Listlark:
    """The Listlark of a data folder of its own, seen from outside."""

    def __init__(self, work):
        self.data = work / "The data of Zoë"        # a space and an accent, as many people's folders have
        self.data.mkdir()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        (self.data / "config.json").write_text(json.dumps({
            "server": {"port": self.port}, "sources": {"boards": {"enabled": False}}}), "utf-8")
        self.environment = {**os.environ, "LISTLARK_DATA_DIR": str(self.data), "LISTLARK_WINDOW": "none"}

    def ask(self, path, method="GET", body=None):
        """What it answers, or None if there is nobody."""
        address = f"http://127.0.0.1:{self.port}"
        request = urllib.request.Request(
            address + path, method=method, data=None if body is None else json.dumps(body).encode(),
            headers={"X-Listlark-Request": "1", "Content-Type": "application/json", "Origin": address})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=10) as answer:
                text = answer.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            sys.exit(f"Failed: {method} {path} answered {e.code}: {e.read()[:500]}")
        except OSError:
            return None
        return json.loads(text) if path.startswith("/api") else text

    def running(self):
        health = self.ask("/api/health")
        return health and health.get("version") == VERSION

    def quit(self):
        self.ask("/api/v1/service/quit", "POST", {})
        wait_for(lambda: self.ask("/api/health") is None, "it does not quit")

    def python(self):
        """The Python of its copy, which has to do without the program that was downloaded."""
        folder = self.data / "app" / "python"
        return folder / ("python.exe" if os.name == "nt" else "bin/python3")

    def run(self, *arguments, code=None):
        command = [self.python(), "-s", *(["-c", code] if code else ["-m", "listlark", *arguments])]
        # What it says is read here, and Windows would write it in the encoding of its language
        environment = {**self.environment, "PYTHONIOENCODING": "utf-8"}
        return subprocess.run(command, cwd=self.data / "app", env=environment, capture_output=True, text=True,
                              encoding="utf-8", timeout=120)

    def logs(self):
        for name in ("service.log", "listlark.log"):
            file = self.data / "logs" / name
            if file.is_file():
                print(f"--- {name}\n{file.read_text('utf-8', 'replace')}", file=sys.stderr)


# ---------- putting it where it runs from ----------

def unpack_macos(file, work, system):
    """The app out of its disk image, as when it is dragged to a folder."""
    disk = work / "disk"
    subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-readonly", "-mountpoint", disk, file], check=True)
    try:
        check((disk / "Applications").is_symlink(), "the disk image has no way to Applications")
        subprocess.run(["ditto", disk / "Listlark.app", work / "Listlark.app"], check=True)
    finally:
        subprocess.run(["hdiutil", "detach", "-quiet", disk], check=True)
    subprocess.run(["codesign", "--verify", "--strict", work / "Listlark.app"], check=True)
    return work / "Listlark.app", [work / "Listlark.app/Contents/MacOS/Listlark"], work / "Listlark.app"


def unpack_linux(file, work, system):
    with tarfile.open(file) as archive:
        archive.extractall(work, filter="data")
    return work / "Listlark", [work / "Listlark" / "listlark"], work / "Listlark"


def unpack_windows(file, work, system):
    check(system, "the installer changes this computer: say --with-the-system if that is fine")
    subprocess.run([file, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True, timeout=300)
    folder = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Listlark"
    menu = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Listlark.lnk"
    check(menu.is_file(), "it is not in the Start menu")
    return folder, [folder / "python/pythonw.exe", "-s", "-m", "listlark", "open"], folder / "app"


# ---------- the parts of the trial ----------

def first_time(listlark, command, cwd):
    started = time.monotonic()
    result = subprocess.run(command, env=listlark.environment, cwd=cwd, timeout=180)
    check(result.returncode == 0, f"opening it ended with {result.returncode}")
    check(listlark.running(), "it does not answer after opening it")
    say(f"opened for the first time in {time.monotonic() - started:.1f} s")
    check("<title>" in listlark.ask("/"), "the page is not there")
    check(listlark.ask("/api/v1/service")["can_quit"], "it does not run in the background")

    started = time.monotonic()
    log = listlark.data / "logs" / "listlark.log"
    before = log.read_text("utf-8").count("Started in the background")
    subprocess.run(command, env=listlark.environment, cwd=cwd, timeout=60, check=True)
    check(log.read_text("utf-8").count("Started in the background") == before == 1, "it was started twice")
    say(f"opened again in {time.monotonic() - started:.1f} s, with the same one running")


def what_it_brings(listlark):
    result = listlark.run(code="import ctypes, json, pypdf, sqlite3, ssl, sys, zoneinfo, pip; "
                              "zoneinfo.ZoneInfo('Europe/Madrid') if sys.platform != 'win32' else None; "
                              "print(sys.version.split()[0], sys.base_prefix)")
    check(result.returncode == 0, f"its Python lacks something: {result.stderr}")
    version, folder = result.stdout.strip().split(" ", 1)
    check(Path(folder).resolve() == (listlark.data / "app" / "python").resolve(), f"it runs with the Python of {folder}")
    result = listlark.run("check")
    check(result.returncode == 0 and "Secure connections can be made" in result.stdout, result.stdout + result.stderr)
    say(f"Python {version} of its own, with everything it needs")
    result = listlark.run(code="import urllib.request; from listlark import cli; cli._find_certificates(); "
                              "print(urllib.request.urlopen('https://pypi.org/simple/pypdf/', timeout=30).status)")
    check(result.stdout.strip() == "200", f"it cannot reach a site on the internet: {result.stderr[-800:]}")
    say("it reaches the internet, and checks who answers")


def by_itself(listlark):
    """Starting with the computer, for real: switched on in the page, and started by the system."""
    state = listlark.ask("/api/v1/service", "PUT", {"enabled": True})
    check(state == {"available": True, "enabled": True, "can_quit": True}, f"it cannot be switched on: {state}")
    listlark.quit()
    if sys.platform == "win32":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            subprocess.Popen(winreg.QueryValueEx(key, "Listlark")[0], cwd=os.environ["SYSTEMROOT"])
    elif sys.platform == "darwin":
        plist = Path.home() / "Library/LaunchAgents/local.listlark.plist"
        subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", plist], check=True)
    else:
        subprocess.run(["systemctl", "--user", "start", "listlark.service"], check=True)
    wait_for(listlark.running, "the system does not start it")
    check(listlark.ask("/api/v1/settings")["schedule"]["how"] == "service", "it does not know that the system starts it")
    say("the system starts it by itself")
    state = listlark.ask("/api/v1/service", "PUT", {"enabled": False})
    check(state["available"] and not state["enabled"], "it cannot be switched off")
    check(listlark.running(), "switching it off ended the one that was running")
    result = listlark.run("service", "status")
    check(re.search(r"installed\s+no", result.stdout), f"it is still there: {result.stdout}{result.stderr}")
    say("… and no longer, when it is switched off")


def main():
    parser = argparse.ArgumentParser(description="Try the program that people download")
    parser.add_argument("file", type=Path)
    parser.add_argument("--with-the-system", action="store_true", help="also what changes this computer")
    args = parser.parse_args()
    # Not in the temporary folder's own name on a Mac: it is a link, and paths would not compare
    work = Path(tempfile.mkdtemp(prefix="listlark try ")).resolve()
    listlark = Listlark(work)
    unpack = {"darwin": unpack_macos, "win32": unpack_windows}.get(sys.platform, unpack_linux)
    print(f"Trying {args.file.name}, version {VERSION}")
    try:
        program, command, cwd = unpack(args.file.resolve(), work, args.with_the_system)
        first_time(listlark, command, cwd)
        if sys.platform != "win32":
            shutil.rmtree(program)              # thrown away while it runs: the copy goes on
        what_it_brings(listlark)
        check(listlark.running(), "it does not go on without the program that was downloaded")
        if args.with_the_system:
            by_itself(listlark)
        if sys.platform == "win32":
            subprocess.run([program / "unins000.exe", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True,
                           env=listlark.environment, timeout=300)
            wait_for(lambda: listlark.ask("/api/health") is None, "it goes on after it was uninstalled")
            wait_for(lambda: not (program / "python").exists(), "uninstalling it leaves its files")
            check((listlark.data / "config.json").is_file(), "uninstalling it took the data")
            say("uninstalled, without touching the data")
        elif listlark.ask("/api/v1/service")["can_quit"]:
            listlark.quit()
            say("quit from its page")
        print("Everything works")
    except BaseException:
        listlark.logs()
        raise
    finally:
        if listlark.ask("/api/health") and listlark.ask("/api/v1/service")["can_quit"]:
            listlark.quit()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
