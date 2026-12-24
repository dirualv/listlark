"""Open Listlark on this computer the way a person does, and see that it works: with the launcher of the system, from a
folder and with a data folder whose names have spaces, brackets and an accent, and on a free port. No browser is
opened, and the user's own data is not touched. It is not one of the unit tests, which do not run it.

    python3 tests/trial.py [--with-the-system]

`--with-the-system` also installs it so that it starts by itself, has the system start it, updates it and removes it.
That changes the computer, and is meant for one that is thrown away afterwards (.github/workflows/tests.yml). If a
Listlark already starts by itself there, the trial ends before touching anything: there is only room for one.
"""

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WINDOWS, MAC = sys.platform == "win32", sys.platform == "darwin"
LAUNCHER = "Listlark.bat" if WINDOWS else "Listlark.command" if MAC else "listlark.sh"


def say(text):
    print(f"  {text}", flush=True)


def check(right, reason):
    if not right:
        sys.exit(f"Failed: {reason}")


def wait_for(happens, reason, seconds=30):
    until = time.monotonic() + seconds
    while not happens():
        check(time.monotonic() < until, reason)
        time.sleep(0.1)


class Listlark:
    """A copy of the app with a data folder of its own, seen from outside."""

    def __init__(self, work):
        self.work = work
        self.app = work / "Downloads of Zoë" / "listlark-main (1)"
        self.data = work / "Data of Zoë" / "Listlark"
        skip = shutil.ignore_patterns("__pycache__")
        for folder in ("listlark", "web"):
            shutil.copytree(ROOT / folder, self.app / folder, ignore=skip)
        shutil.copy2(ROOT / LAUNCHER, self.app)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.data.mkdir(parents=True)
        (self.data / "config.json").write_text(json.dumps({"server": {"port": self.port}}), "utf-8")
        self.environment = {**os.environ, "LISTLARK_DATA_DIR": str(self.data)}
        self.environment.pop("LISTLARK_PYTHON", None)
        self.version = self.must("--version").split()[-1]
        self.opened = None              # the launcher, while it runs

    # ---------- its page ----------

    def ask(self, path):
        """(type, text) of what it answers, or None if there is nobody."""
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))       # straight to this computer
        try:
            with opener.open(f"http://127.0.0.1:{self.port}{path}", timeout=10) as answer:
                return answer.headers.get_content_type(), answer.read().decode("utf-8")
        except OSError:
            return None

    def running(self):
        health = self.ask("/api/health")
        said = json.loads(health[1]) if health else {}
        return (said.get("app"), said.get("version")) == ("listlark", self.version)

    def gone(self):
        return self.ask("/api/health") is None

    # ---------- its commands ----------

    def run(self, *arguments):
        return subprocess.run([sys.executable, *(arguments if arguments[0] == "-c" else ("-m", "listlark", *arguments))],
                              cwd=self.app, env=self.environment, stdin=subprocess.DEVNULL, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=120)

    def must(self, *arguments):
        result = self.run(*arguments)
        check(result.returncode == 0, f"{' '.join(arguments)} ended with {result.returncode}:\n{result.stdout}"
                                      f"{result.stderr}")
        return result.stdout

    # ---------- its launcher ----------

    def open(self, **environment):
        """What a double-click does, from another folder."""
        own_group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
        with open(self.work / "launcher.log", "ab") as output:
            return subprocess.Popen([str(self.app / LAUNCHER), "--no-browser"], cwd=self.work,
                                    env={**self.environment, **environment}, stdin=subprocess.DEVNULL, stdout=output,
                                    stderr=subprocess.STDOUT, **own_group)

    def close(self):
        """What Ctrl+C or closing the window does. Returns the exit status of the launcher."""
        launcher, self.opened = self.opened, None
        if launcher.poll() is not None:
            return launcher.returncode
        if WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(launcher.pid)], capture_output=True)
        else:
            os.killpg(launcher.pid, signal.SIGINT)
        try:
            return launcher.wait(30)
        except subprocess.TimeoutExpired:
            if not WINDOWS:
                os.killpg(launcher.pid, signal.SIGKILL)
            sys.exit("Failed: it does not end when it is closed")

    def show_logs(self):
        for file in (self.work / "launcher.log", self.data / "logs/service.log", self.data / "logs/listlark.log"):
            if file.is_file():
                print(f"--- {file.name}\n{file.read_text('utf-8', 'replace')}", file=sys.stderr)


# ---------- the parts of the trial ----------

def with_the_launcher(listlark):
    say(listlark.must("check").splitlines()[0])
    for how, environment in (("the Python it finds", {}), ("the Python it is told", {"LISTLARK_PYTHON": sys.executable})):
        started = time.monotonic()
        listlark.opened = listlark.open(**environment)
        wait_for(lambda: listlark.running() or listlark.opened.poll() is not None, "the launcher starts nothing")
        check(listlark.opened.poll() is None, f"the launcher ended with {listlark.opened.returncode}")
        say(f"{LAUNCHER} opens it in {time.monotonic() - started:.1f} s, with {how}")

        kind, page = listlark.ask("/") or ("", "")
        check(kind == "text/html" and "<title>" in page, "the page is not there")
        script = re.search(r'<script type="module" src="([^"]+)"', page)
        check(script, "the page has no code")
        kind, code = listlark.ask("/" + script[1].lstrip("/")) or ("", "")
        check(kind == "text/javascript" and code, f"the code of the page comes as {kind or 'nothing'}")

        check(listlark.open(**environment).wait(60) == 0, "opening it twice is an error")
        check(listlark.running(), "opening it twice ends the first one")
        status = listlark.close()
        check(WINDOWS or status in (0, 130), f"Ctrl+C ends it with {status}")
        wait_for(listlark.gone, "it goes on without its launcher")
    say("its page is there, it can be opened twice, and it ends when it is closed")


def installed(listlark):
    """What `service status` says: whether it starts by itself. (It ends with 1 when it does not.)"""
    result = listlark.run("service", "status")
    found = re.search(r"^installed +(yes|no)\b", result.stdout, re.MULTILINE)
    check(found, f"it cannot start by itself here:\n{result.stdout}{result.stderr}")
    return found[1] == "yes"


def as_the_system_does():
    """Start what is installed with what the system was told, and with nothing else."""
    if WINDOWS:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            subprocess.Popen(winreg.QueryValueEx(key, "Listlark")[0], cwd=os.environ["SYSTEMROOT"])
    elif MAC:
        service = Path.home() / "Library/LaunchAgents/local.listlark.plist"
        subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", service], check=True)
    else:
        subprocess.run(["systemctl", "--user", "is-enabled", "listlark.service"], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["systemctl", "--user", "start", "listlark.service"], check=True)


def by_itself(listlark):
    listlark.must("service", "install")
    check(listlark.running() and installed(listlark), "it was installed and does not run")
    say("installed, it runs without a window")

    listlark.must("-c", "from listlark import service; service.here().stop()")
    wait_for(listlark.gone, "it does not stop")
    as_the_system_does()
    wait_for(listlark.running, "the system does not start it")
    say("the system starts it")

    listlark.must("service", "install")
    check(listlark.running(), "it does not run after it was updated")
    say("installed again, as after an update, it goes on")

    listlark.must("service", "uninstall")
    wait_for(listlark.gone, "it goes on after it was removed")
    check(not installed(listlark), "it is still installed after it was removed")
    check(not (listlark.data / "app").exists(), "removing it leaves its copy of the code")
    check((listlark.data / "config.json").is_file(), "removing it takes the data")
    say("removed, it leaves the data and nothing else")


def main():
    parser = argparse.ArgumentParser(description="Open Listlark the way a person does, and see that it works")
    parser.add_argument("--with-the-system", action="store_true",
                        help="also have it start by itself, which changes this computer")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")
    # A shell that runs this in the background has it ignore Ctrl+C, and so would everything that is started here
    signal.signal(signal.SIGINT, signal.default_int_handler)
    work = Path(tempfile.mkdtemp(prefix="listlark-trial-")).resolve()
    listlark, changed = None, False
    try:
        listlark = Listlark(work)
        print(f"Trying Listlark {listlark.version} on {sys.platform}, with Python {sys.version.split()[0]}", flush=True)
        if args.with_the_system:
            check(not installed(listlark), "a Listlark already starts by itself on this computer: nothing was touched")
        with_the_launcher(listlark)
        if args.with_the_system:
            changed = True
            by_itself(listlark)
            changed = False
        print("Everything works")
    except BaseException:
        if listlark:
            listlark.show_logs()
        raise
    finally:
        if listlark and listlark.opened:
            listlark.close()
        if changed:
            listlark.run("service", "uninstall")
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
