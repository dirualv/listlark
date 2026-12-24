"""The optional packages: where they are installed, with which Python, and that they are found there."""

import importlib
import os
import shlex
import sys
import unittest
from unittest import mock

from listlark import packages, paths

from .support import DataDirCase


class PackagesTest(DataDirCase):
    def setUp(self):
        super().setUp()
        before = list(sys.path)
        self.addCleanup(sys.path.__setitem__, slice(None), before)
        self.addCleanup(importlib.invalidate_caches)

    @unittest.skipIf(os.name == "nt", "how a command is written there is another matter")
    def test_the_command_uses_the_python_that_runs_listlark_and_a_folder_of_its_own(self):
        self.assertEqual(shlex.split(packages.install_command("pypdf")),
                         [sys.executable, "-m", "pip", "install", "--upgrade", "--target",
                          str(paths.data_dir() / "packages"), "pypdf"])

    def test_the_python_without_a_window_is_not_for_a_terminal(self):
        """The one that runs Listlark in the background on Windows: it would say nothing, not even that it failed."""
        for running, told in (("pythonw.exe", "python.exe"), ("PythonW.exe", "python.exe"), ("python3.14", "python3.14")):
            with mock.patch.object(sys, "executable", str(self.data_dir / running)):
                self.assertIn(f"{self.data_dir / told} -m pip install", packages.install_command("pypdf"))

    def test_one_installed_while_listlark_runs_is_found_at_once(self):
        packages.use_folder()
        packages.use_folder()
        self.assertEqual(sys.path.count(str(packages.folder())), 1)
        self.assertEqual(sys.path[-1], str(packages.folder()), "what this Python has comes first")
        self.assertFalse(packages.installed("listlark_made_up_package"))
        packages.folder().mkdir()
        (packages.folder() / "listlark_made_up_package.py").write_text("found = True\n", "utf-8")
        self.assertTrue(packages.installed("listlark_made_up_package"))
        self.addCleanup(sys.modules.pop, "listlark_made_up_package", None)
        self.assertTrue(importlib.import_module("listlark_made_up_package").found)

    def test_a_name_that_makes_no_sense_is_not_installed(self):
        self.assertFalse(packages.installed("no.such.package"))
