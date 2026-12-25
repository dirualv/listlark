"""What makes the programs that people download (packaging/): the names that have to be the same in several places, and
what must never go into them. Nothing is downloaded or made here: .github/workflows/downloads.yml does that."""

import contextlib
import fnmatch
import importlib.util
import io
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from listlark import bundle, paths

ROOT = paths.package_dir().parent
FILES = {"Listlark-macOS.dmg", "Listlark-Windows.exe", "Listlark-Linux.tar.gz"}


def load(name):
    spec = importlib.util.spec_from_file_location(f"packaging_{name}", ROOT / "packaging" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def text(name):
    return (ROOT / name).read_text("utf-8")


class NamesTest(unittest.TestCase):
    def test_the_buttons_of_the_readme_lead_to_what_is_made(self):
        at = "https://github.com/dirualv/listlark/releases/latest/download/"
        self.assertEqual(set(re.findall(re.escape(at) + r"([\w.-]+)", text("README.md"))), FILES)
        workflow = text(".github/workflows/downloads.yml")
        self.assertEqual(set(re.findall(r"file: ([\w.-]+)", workflow)), FILES)
        made = text("packaging/build.py") + text("packaging/listlark_windows.iss").replace(
            "OutputBaseFilename=Listlark-Windows", "Listlark-Windows.exe")
        for name in FILES:
            self.assertGreaterEqual(made.count(name), 2, name)

    def test_every_way_in_opens_it_in_the_same_way(self):
        self.assertIn('"-s", "-m", "listlark", "open"', text("packaging/launcher_macos.c"))
        self.assertIn("-s -m listlark open", text("packaging/listlark_linux.sh"))
        self.assertEqual(text("packaging/listlark_windows.iss").count('"-s -m listlark open"'), 3)
        self.assertEqual(text("packaging/listlark_windows.iss").count('"-s -m listlark service uninstall"'), 1)


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.build = load("build")
        self.folder = Path(tempfile.mkdtemp(prefix="listlark-build-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def test_only_the_files_of_the_app_go_in(self):
        self.build.code(self.folder / "app")
        app = self.folder / "app"
        inside = {p.relative_to(app).as_posix() for p in app.rglob("*") if p.is_file()}
        self.assertLessEqual({"listlark/cli.py", "web/index.html", "web/icons/icon-512.png", "LICENSE.txt",
                              "THIRD-PARTY.txt"}, inside)
        self.assertEqual([name for name in inside if "__pycache__" in name or name.startswith("tests")], [])
        for odd in ("listlark/config.json", "web/notes.txt"):
            root = self.folder / "checkout"
            shutil.rmtree(root, ignore_errors=True)
            (root / "listlark").mkdir(parents=True)
            (root / "web").mkdir()
            (root / odd).write_text("private", "utf-8")
            with mock.patch.object(self.build, "ROOT", root), self.assertRaises(SystemExit) as raised:
                self.build.code(self.folder / Path(odd).stem)
            self.assertIn(odd.split("/")[1], str(raised.exception))

    def test_a_download_that_is_not_the_one_expected_is_refused(self):
        file = self.folder / "python+1.tar.gz"
        file.write_bytes(b"another thing")
        with mock.patch.object(self.build.urllib.request, "urlopen") as asked, self.assertRaises(SystemExit):
            self.build.fetch("https://example.com/python%2B1.tar.gz", "0" * 64, self.folder)
        asked.assert_not_called()
        self.assertFalse(file.exists(), "the next time it is downloaded again")

    def test_what_is_taken_out_of_python(self):
        import tarfile
        import zipfile
        python = self.folder / "source" / "python"
        library = python / "lib" / "python3.14"
        keep = ["bin/python3.14", "lib/python3.14/os.py", "lib/python3.14/ssl.py", "lib/python3.14/LICENSE.txt",
                "lib/python3.14/site-packages/pip/__init__.py", "lib/python3.14/lib-dynload/_ssl.so"]
        drop = ["include/python3.14/Python.h", "share/man/man1/python3.1", "bin/idle3", "lib/libpython3.14.dylib",
                "lib/python3.14/tkinter/ttk.py", "lib/python3.14/test/support.py", "lib/python3.14/lib-dynload/_testcapi.so"]
        for name in keep + drop:
            (python / name).parent.mkdir(parents=True, exist_ok=True)
            (python / name).write_text("", "utf-8")
        with tarfile.open(self.folder / "python.tar.gz", "w:gz") as archive:
            archive.add(python, "python")
        with zipfile.ZipFile(self.folder / "pypdf.whl", "w") as wheel:
            wheel.writestr("pypdf/__init__.py", "")
        with mock.patch.object(self.build, "fetch", lambda url, sha256, cache: self.folder / (
                "pypdf.whl" if "pypdf" in url else "python.tar.gz")):
            made = self.build.runtime("aarch64-apple-darwin", self.folder / "python-arm64", self.folder)
        self.assertEqual(sorted(p.relative_to(made).as_posix() for p in made.rglob("*") if p.is_file()), sorted(
            [*keep, bundle.MARK, "lib/python3.14/site-packages/pypdf/__init__.py"]))
        self.assertTrue(library.is_dir())

    def test_nothing_of_the_library_is_taken_out_by_its_name_on_windows(self):
        """There, "lib/thread*" is also Lib\\threading.py."""
        for name in (p.name for p in Path(os.__file__).parent.iterdir()):
            if not any(fnmatch.fnmatch(name, pattern) for pattern in self.build.UNUSED_LIBRARY):
                self.assertEqual([p for p in self.build.UNUSED if fnmatch.fnmatch(f"lib/{name}".lower(), p.lower())], [])


@unittest.skipIf(os.name == "nt", "it is a program for Linux")
class LinuxLauncherTest(unittest.TestCase):
    """packaging/listlark_linux.sh, with a made-up interpreter that says how it was called."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="listlark-home-")).resolve()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)

    def launch(self, folder):
        (folder / "app").mkdir(parents=True)
        (folder / "python" / "bin").mkdir(parents=True)
        python = folder / "python" / "bin" / "python3"
        python.write_text('#!/bin/sh\necho "$PWD|$*|$PYTHONHOME|$PYTHONDONTWRITEBYTECODE"\n', "utf-8")
        shutil.copy(ROOT / "packaging" / "listlark_linux.sh", folder / "listlark")
        for program in (python, folder / "listlark"):
            program.chmod(0o755)
        environment = {"PATH": os.environ["PATH"], "HOME": str(self.home), "PYTHONHOME": "/odd"}
        result = subprocess.run([folder / "listlark"], env=environment, capture_output=True, text=True, cwd="/")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout.strip(), f"{folder}/app|-s -m listlark open||1")

    def test_it_opens_and_goes_to_the_menu(self):
        folder = self.home / "My programs" / "Listlark"
        self.launch(folder)
        entry = (self.home / ".local/share/applications/listlark.desktop").read_text("utf-8").splitlines()
        self.assertIn(f'Exec="{folder}/listlark"', entry)
        self.assertIn(f"Icon={folder}/app/web/icons/icon-512.png", entry)

    def test_a_folder_the_menu_would_read_in_another_way(self):
        self.launch(self.home / "50% $HOME" / "Listlark")
        self.assertFalse((self.home / ".local").exists())


class TryItTest(unittest.TestCase):
    def test_it_reads_the_version_of_the_code_and_explains_itself(self):
        from listlark import __version__
        module = load("try_it")
        self.assertEqual(module.VERSION, __version__)
        with mock.patch("sys.argv", ["try_it.py", "--help"]), contextlib.redirect_stdout(io.StringIO()) as said, \
                self.assertRaises(SystemExit):
            module.main()
        self.assertIn("--with-the-system", said.getvalue())


if __name__ == "__main__":
    unittest.main()
