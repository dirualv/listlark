import ast
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import listlark
from listlark import config, jobposting, jsonstore, log, paths, salary, sources, text, timeutil, urls
from listlark.errors import AIError, ApifyError, OfferClosed, ReadError, ListlarkError
from listlark.schedule import notice

from .support import DataDirCase, at, at_once, freeze_time, symlink

POSIX = os.name != "nt"


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class PathsTest(DataDirCase):
    def test_data_dir_is_the_one_set(self):
        self.assertEqual(paths.data_dir(), self.data_dir.resolve())
        self.assertEqual(paths.config_file().parent, self.data_dir.resolve())
        self.assertEqual(paths.state_file(paths.OFFERS).name, "offers.json")

    def test_data_never_lives_inside_the_package(self):
        self.assertNotIn(paths.package_dir(), paths.data_dir().parents)
        self.assertNotEqual(paths.package_dir(), paths.data_dir())

    def test_work_dir_is_created_empty(self):
        folder = paths.work_dir("engine")
        self.assertTrue(folder.is_dir())
        self.assertEqual(list(folder.iterdir()), [])

    @unittest.skipUnless(POSIX, "folder permissions are a POSIX thing")
    def test_a_private_folder_is_private_at_every_level_it_creates(self):
        os.chmod(self.data_dir, 0o755)
        old_mask = os.umask(0o022)
        self.addCleanup(os.umask, old_mask)
        deep = paths.ensure_private_dir(self.data_dir / "a" / "b" / "c")
        self.assertTrue(deep.is_dir())
        for level in (deep, deep.parent, deep.parent.parent):
            self.assertEqual(mode(level), 0o700, level)
        self.assertEqual(mode(self.data_dir), 0o755)            # what was already there above it is left alone
        # A folder that exists is made private too, and asking twice changes nothing
        os.chmod(deep, 0o755)
        self.assertEqual(mode(paths.ensure_private_dir(deep)), 0o700)

    @unittest.skipUnless(POSIX, "folder permissions are a POSIX thing")
    def test_the_work_folder_and_the_folder_above_it_are_private(self):
        old_mask = os.umask(0o022)
        self.addCleanup(os.umask, old_mask)
        folder = paths.work_dir("engine")
        self.assertEqual((mode(folder), mode(folder.parent)), (0o700, 0o700))


class ConfigTest(DataDirCase):
    def test_defaults_apply_without_a_file(self):
        self.assertFalse(paths.config_file().exists())
        self.assertEqual(config.get("server.port"), 8765)
        self.assertIsNone(config.get("search.location"))
        self.assertEqual(config.get("profile.fields"), [])
        self.assertEqual(config.get("no.such.setting", "fallback"), "fallback")

    def test_paid_or_sensitive_services_are_off_by_default(self):
        self.assertTrue(config.get("sources.boards.enabled"))
        for name in ("google_apify", "linkedin_apify", "email_alerts"):
            self.assertFalse(config.get(f"sources.{name}.enabled"), name)
        self.assertFalse(config.get("scoring.enabled"))
        self.assertFalse(config.get("reader.auto_logo_recovery"))
        self.assertEqual(config.get("extensions"), [])

    def test_update_merges_and_keeps_other_settings(self):
        config.update({"search": {"max_age_hours": 24}})
        config.update({"search": {"excluded_companies": [{"name": "Acme", "reason": "test"}]}})
        self.assertEqual(config.get("search.max_age_hours"), 24)
        self.assertEqual(config.get("search.excluded_companies")[0]["name"], "Acme")
        self.assertEqual(config.get("search.max_roles"), 15)
        # only what the user chose is written
        self.assertEqual(sorted(jsonstore.read(paths.config_file())), ["search"])

    def test_lists_are_replaced_not_merged(self):
        config.set("sources.google_apify.sites", ["jobs.example.com"])
        self.assertEqual(config.get("sources.google_apify.sites"), ["jobs.example.com"])

    def test_returned_values_are_copies(self):
        config.get("search.role_synonyms")["x"] = ["y"]
        self.assertEqual(config.get("search.role_synonyms"), {})

    def test_changes_on_disk_are_noticed(self):
        self.assertEqual(config.get("server.port"), 8765)
        jsonstore.write(paths.config_file(), {"server": {"port": 9000}})
        self.assertEqual(config.get("server.port"), 9000)

    def test_secrets_are_kept_apart_and_private(self):
        config.set_secret("apify_token", "apify_api_test")
        config.set_secret("email", {"account": "alerts@example.com", "password": "abcdabcdabcdabcd"})
        self.assertEqual(config.secret("apify_token"), "apify_api_test")
        self.assertEqual(config.secret("email.account"), "alerts@example.com")
        self.assertNotIn("apify", paths.config_file().read_text("utf-8") if paths.config_file().exists() else "")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(paths.secrets_file().stat().st_mode), 0o600)
        config.delete_secret("email")
        self.assertIsNone(config.secret("email"))
        self.assertEqual(config.secret("apify_token"), "apify_api_test")


class ConfigCareTest(DataDirCase):
    """The settings files are written by hand: typos, odd types, files saved in odd ways."""

    def write(self, path, content):
        path.write_text(content if isinstance(content, str) else json.dumps(content), "utf-8")
        config.reset_cache()

    def test_a_file_with_a_typo_is_reported_and_never_written_over(self):
        # One comma too many
        broken = '{"sources": {"boards": {"enabled": false}}, "search": {"max_age_hours": 24},}'
        self.write(paths.config_file(), broken)
        with self.assertLogs("listlark.config", logging.ERROR) as logged:
            self.assertEqual(config.get("search.max_age_hours"), 168)       # the defaults, meanwhile
            config.get("server.port")                                       # asking again does not say it again
            self.assertEqual(config.problem(), {"file": "config.json"})
            config.set_secret("email", {"account": "alerts@example.com", "password": "abcdabcdabcdabcd"})
            self.assertEqual(config.problem(), {"file": "config.json"})     # nor after the other file is saved
        self.assertEqual(len(logged.records), 1)
        self.assertIn("config.json", logged.output[0])
        self.assertNotIn(str(self.data_dir), logged.output[0])              # by its name alone
        for change in (lambda: config.update({"extensions": ["x"]}), lambda: config.set("server.port", 9000)):
            with self.assertRaises(ListlarkError) as raised:
                change()
            self.assertEqual(raised.exception.as_dict(),
                             {"code": "config_unreadable", "params": {"file": "config.json"}})
        self.assertEqual(paths.config_file().read_text("utf-8"), broken)    # what the user wrote is still there
        # The secrets are another file, and that one is fine
        config.set_secret("apify_token", "apify_api_Invented0001")
        self.assertEqual(config.secret("apify_token"), "apify_api_Invented0001")
        # Once corrected, everything works again
        self.write(paths.config_file(), broken.replace(",}", "}"))
        self.assertIsNone(config.problem())
        self.assertEqual(config.get("search.max_age_hours"), 24)
        config.set("server.port", 9000)
        self.assertEqual((config.get("server.port"), config.get("sources.boards.enabled")), (9000, False))

    def test_unreadable_secrets_are_not_written_over_either(self):
        config.set_secret("email", {"account": "alerts@example.com", "password": "abcdabcdabcdabcd"})
        broken = paths.secrets_file().read_text("utf-8") + "}"
        self.write(paths.secrets_file(), broken)
        with self.assertLogs("listlark.config", logging.ERROR):
            self.assertEqual(config.problem(), {"file": "secrets.json"})
            self.assertIsNone(config.secret("email"))
        for change in (lambda: config.set_secret("apify_token", "apify_api_Invented0001"),
                       lambda: config.delete_secret("email")):
            with self.assertRaises(ListlarkError) as raised:
                change()
            self.assertEqual((raised.exception.code, raised.exception.params),
                             ("config_unreadable", {"file": "secrets.json"}))
        self.assertEqual(paths.secrets_file().read_text("utf-8"), broken)
        config.set("server.port", 9000)             # the settings are another file
        self.assertEqual(config.get("server.port"), 9000)

    def test_a_file_that_is_not_an_object_is_unreadable_and_a_missing_one_is_not(self):
        self.assertIsNone(config.problem())
        # (each one of another length: where files are only dated to the second, that is what tells them apart)
        for content in ("[1, 2]", "null", '"some text"', "", "not json at all", b"\xff\xfe{ }"):
            if isinstance(content, bytes):          # not even text
                paths.config_file().write_bytes(content)
                config.reset_cache()
            else:
                self.write(paths.config_file(), content)
            with self.assertLogs("listlark.config", logging.ERROR):
                self.assertEqual(config.problem(), {"file": "config.json"}, content)
            self.assertEqual(config.get("server.port"), 8765)
        paths.config_file().unlink()
        config.reset_cache()
        self.assertIsNone(config.problem())

    def test_a_file_saved_with_a_byte_order_mark_is_as_good_as_any(self):
        mark = b"\xef\xbb\xbf"
        paths.config_file().write_bytes(mark + json.dumps({"search": {"max_age_hours": 48}}).encode())
        paths.secrets_file().write_bytes(mark + json.dumps({"apify_token": "apify_api_Invented0001"}).encode())
        config.reset_cache()
        self.assertIsNone(config.problem())
        self.assertEqual(config.get("search.max_age_hours"), 48)
        self.assertEqual(config.secret("apify_token"), "apify_api_Invented0001")
        config.set_secret("email", {"account": "alerts@example.com", "password": "abcdabcdabcdabcd"})
        self.assertEqual(config.secret("apify_token"), "apify_api_Invented0001")        # nothing was lost

    def test_flags_are_on_only_when_they_say_true(self):
        for value, on in ((True, True), (False, False), ("false", False), ("true", False), (1, False), (None, False),
                          ([True], False)):
            self.write(paths.config_file(), {"scoring": {"enabled": value}, "sources": {"boards": {"enabled": value}}})
            self.assertIs(config.flag("scoring.enabled"), on, value)
            self.assertIs(sources.enabled("boards"), on, value)
        self.assertIs(config.flag("no.such.setting"), False)

    def test_lists_of_texts_and_objects_of_the_wrong_kind_count_as_empty(self):
        self.write(paths.config_file(), {"sources": {"google_apify": {"sites": "jobs.lever.co"}},
                                         "search": {"role_synonyms": "x", "excluded_companies": 5}})
        self.assertEqual(config.strings("sources.google_apify.sites"), [])      # not letter by letter
        self.assertEqual(config.table("search.role_synonyms"), {})
        self.assertEqual(config.strings("search.excluded_companies"), [])
        sites = ["a.example", "", 7, None, " ", "b.example"]
        self.write(paths.config_file(), {"sources": {"google_apify": {"sites": sites}},
                                         "search": {"role_synonyms": {"nurse": ["Ward Nurse"]}}})
        self.assertEqual(config.strings("sources.google_apify.sites"), ["a.example", "b.example"])
        self.assertEqual(config.table("search.role_synonyms"), {"nurse": ["Ward Nurse"]})
        self.assertEqual(config.strings("no.such.setting"), [])
        self.assertEqual(config.table("no.such.setting"), {})

    def test_what_is_returned_can_be_changed_without_changing_the_settings(self):
        self.configure(search={"role_synonyms": {"nurse": ["Ward Nurse"]}})
        config.table("search.role_synonyms")["nurse"].append("x")
        config.strings("sources.google_apify.sites").clear()
        config.get("search")["role_synonyms"]["nurse"].clear()
        self.assertEqual(config.get("search.role_synonyms"), {"nurse": ["Ward Nurse"]})
        self.assertEqual(config.get("sources.google_apify.sites"), config.GOOGLE_SITES)
        self.assertEqual(config.DEFAULTS["search"]["role_synonyms"], {})

    def test_asking_for_a_setting_does_not_merge_everything_again(self):
        self.configure(search={"excluded_companies": [{"name": f"Company {n}"} for n in range(300)]})
        config.get("server.port")
        with mock.patch.object(config, "_merge", side_effect=AssertionError("merged again")):
            for _ in range(100):
                self.assertEqual(config.get("server.port"), 8765)
                self.assertIs(config.flag("sources.boards.enabled"), True)
        # ...until the file changes
        self.configure(server={"port": 9000})
        self.assertEqual(config.get("server.port"), 9000)

    def test_a_section_that_is_not_an_object_does_not_break_anything(self):
        self.write(paths.config_file(), {"search": None, "sources": [], "scoring": "yes"})
        self.assertIsNone(config.get("search.max_age_hours"))
        self.assertEqual(config.get("search.max_roles", 15), 15)
        self.assertEqual(sources.active(), [])
        self.assertIs(config.flag("scoring.enabled"), False)
        self.assertEqual(timeutil.max_age_hours(), 168)

    def test_the_new_settings_have_safe_defaults(self):
        self.assertIs(config.get("ui.english_only_default"), False)
        self.assertIsNone(config.get("scoring.locale"))

    def test_the_example_file_shows_every_setting_and_nothing_else(self):
        example = json.loads((paths.package_dir().parent / "config.example.json").read_text("utf-8"))

        def keys(tree, prefix=""):
            found = set()
            for key, value in tree.items():
                # What the user fills in freely is not compared further down
                free = prefix + key in ("search.role_synonyms", "search.role_spellings", "ui.place_labels",
                                        "profile.cv", "search.location", "ai.models", "ai.prices",
                                        "search.location_choices")
                found |= keys(value, f"{prefix}{key}.") if isinstance(value, dict) and not free else {prefix + key}
            return found

        self.assertEqual(keys(example), keys(config.DEFAULTS))
        self.assertIs(example["ui"]["english_only_default"], False)
        self.assertIsNone(example["scoring"]["locale"])
        # Nothing is sent to an AI engine until the user chooses one and switches the meters on
        self.assertIsNone(example["ai"]["engine"])
        self.assertIs(example["scoring"]["enabled"], False)
        self.assertTrue(all(c["enabled"] is False for c in example["scoring"]["criteria"]))

    @unittest.skipUnless(POSIX, "file permissions are a POSIX thing")
    def test_secrets_written_by_hand_become_private_when_they_are_read(self):
        paths.secrets_file().write_text(json.dumps({"apify_token": "apify_api_Invented0001"}), "utf-8")
        os.chmod(paths.secrets_file(), 0o644)
        config.reset_cache()
        self.assertEqual(config.secret("apify_token"), "apify_api_Invented0001")
        self.assertEqual(mode(paths.secrets_file()), 0o600)
        # Also when someone opens it up later without changing what it says
        os.chmod(paths.secrets_file(), 0o640)
        self.assertEqual(config.secret("apify_token"), "apify_api_Invented0001")
        self.assertEqual(mode(paths.secrets_file()), 0o600)

    @unittest.skipUnless(POSIX, "file permissions are a POSIX thing")
    def test_settings_written_by_hand_become_private_when_they_are_read(self):
        """They hold the profile, the target roles and the excluded companies: for the user alone as well."""
        paths.config_file().write_text(json.dumps({"search": {"max_age_hours": 48}}), "utf-8")
        for open_mode in (0o644, 0o664, 0o604):
            os.chmod(paths.config_file(), open_mode)
            config.reset_cache()
            self.assertEqual(config.get("search.max_age_hours"), 48)
            self.assertEqual(mode(paths.config_file()), 0o600, oct(open_mode))
        os.chmod(paths.config_file(), 0o640)                # opened up later, without changing what it says
        self.assertEqual(config.get("search.max_age_hours"), 48)
        self.assertEqual(mode(paths.config_file()), 0o600)

    @unittest.skipUnless(POSIX, "file permissions are a POSIX thing")
    def test_closing_a_settings_file_takes_nothing_from_the_user_and_does_not_follow_links(self):
        paths.config_file().write_text(json.dumps({"search": {"max_age_hours": 48}}), "utf-8")
        os.chmod(paths.config_file(), 0o444)                 # the user made it read-only: it stays so
        config.reset_cache()
        self.assertEqual(config.get("search.max_age_hours"), 48)
        self.assertEqual(mode(paths.config_file()), 0o400)
        elsewhere = self.data_dir.parent / f"{self.data_dir.name}-shared.json"
        self.addCleanup(lambda: elsewhere.unlink(missing_ok=True))
        elsewhere.write_text(json.dumps({"apify_token": "apify_api_Invented0001"}), "utf-8")
        os.chmod(elsewhere, 0o644)
        symlink(self, elsewhere, paths.secrets_file())
        config.reset_cache()
        self.assertEqual(config.secret("apify_token"), "apify_api_Invented0001")
        self.assertEqual(mode(elsewhere), 0o644, "a file kept somewhere else is the user's business")

    def test_secrets_of_the_wrong_kind_are_no_credentials(self):
        self.write(paths.secrets_file(), {"apify_token": ["x"], "email": {"account": 5, "password": "abcd"}})
        self.configure(sources={"google_apify": {"enabled": True}, "email_alerts": {"enabled": True}})
        self.assertEqual(sources.apify_token(), "")
        self.assertIsNone(sources.mail_account())
        self.assertEqual((sources.missing("google_apify"), sources.missing("email_alerts")),
                         ("apify_token", "mail_account"))


class SourcesTest(DataDirCase):
    def test_only_boards_work_out_of_the_box(self):
        self.assertEqual(sources.active(), ["boards"])

    def test_a_source_needs_both_the_switch_and_its_credentials(self):
        self.configure(sources={"google_apify": {"enabled": True}, "email_alerts": {"enabled": True}})
        self.assertEqual(sources.missing("google_apify"), "apify_token")
        self.assertEqual(sources.missing("email_alerts"), "mail_account")
        self.assertEqual(sources.active(), ["boards"])
        config.set_secret("apify_token", "apify_api_test")
        config.set_secret("email", {"account": "alerts@example.com", "password": "abcdabcdabcdabcd"})
        self.assertEqual(sources.active(), ["boards", "google_apify", "email_alerts"])

    def test_nothing_is_required(self):
        self.configure(sources={"boards": {"enabled": False}})
        self.assertEqual(sources.active(), [])
        self.assertFalse(sources.overview()["boards"]["available"])


class JsonStoreTest(DataDirCase):
    def test_missing_or_broken_files_give_the_default(self):
        path = self.data_dir / "x.json"
        self.assertEqual(jsonstore.read(path, {"a": 1}), {"a": 1})
        path.write_text("{not json", "utf-8")
        self.assertEqual(jsonstore.read(path, []), [])

    def test_write_is_private_and_leaves_no_temporary_files(self):
        path = self.data_dir / "sub" / "x.json"
        jsonstore.write(path, {"ñ": "é"})
        self.assertEqual(jsonstore.read(path), {"ñ": "é"})
        self.assertEqual([p.name for p in path.parent.iterdir()], ["x.json"])
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    @unittest.skipUnless(POSIX, "folder permissions are a POSIX thing")
    def test_the_folders_it_creates_are_private_and_the_ones_there_are_left_alone(self):
        os.chmod(self.data_dir, 0o755)
        old_mask = os.umask(0o022)
        self.addCleanup(os.umask, old_mask)
        jsonstore.write(self.data_dir / "data" / "deep" / "x.json", {})
        self.assertEqual((mode(self.data_dir / "data"), mode(self.data_dir / "data" / "deep")), (0o700, 0o700))
        jsonstore.write(self.data_dir / "y.json", {})
        self.assertEqual(mode(self.data_dir), 0o755)

    def test_half_a_character_is_written_as_the_replacement_character(self):
        path = self.data_dir / "x.json"
        jsonstore.write(path, {"title": "Night Nurse \ud83d", "whole": "Night Nurse \U0001f319"})
        self.assertEqual(jsonstore.read(path), {"title": "Night Nurse \ufffd", "whole": "Night Nurse \U0001f319"})
        jsonstore.write_text(path, "\udc00 alone")
        self.assertEqual(path.read_text("utf-8"), "\ufffd alone")
        self.assertEqual([p.name for p in self.data_dir.iterdir()], ["x.json"])

    def test_text_is_written_exactly_as_it_is(self):
        path = self.data_dir / "x.txt"
        for content in ("", "plain", "line\nbreaks\r\nof both kinds\n", "ñ — 日本 \U0001f319"):
            jsonstore.write_text(path, content)
            self.assertEqual(path.read_bytes(), content.encode("utf-8"))

    def test_the_content_reaches_the_disk_before_it_takes_the_place_of_the_file(self):
        path, steps = self.data_dir / "x.json", []
        real_fsync, real_replace = os.fsync, os.replace
        with mock.patch("os.fsync", side_effect=lambda fd: (steps.append("fsync"), real_fsync(fd))[1]), \
                mock.patch("os.replace", side_effect=lambda a, b: (steps.append("replace"), real_replace(a, b))[1]):
            jsonstore.write(path, {"a": 1})
        self.assertEqual(steps, ["fsync", "replace"])
        self.assertEqual(jsonstore.read(path), {"a": 1})

    def test_a_write_that_fails_leaves_no_temporary_file_and_the_old_content(self):
        path = self.data_dir / "x.json"
        jsonstore.write(path, {"old": True})
        # Looked at after each failure: the second one would otherwise clear away what the first left behind
        for step, error in (("os.fsync", OSError(28, "No space left on device")),
                            ("os.replace", OSError(18, "Invalid cross-device link"))):
            with mock.patch(step, side_effect=error):
                with self.assertRaises(OSError):
                    jsonstore.write(path, {"new": True})
            self.assertEqual(jsonstore.read(path), {"old": True}, step)
            self.assertEqual([p.name for p in self.data_dir.iterdir()], ["x.json"], step)

        with mock.patch("listlark.jsonstore.encode", return_value=object()):      # fails while writing, before the rest
            with self.assertRaises(TypeError):
                jsonstore.write(path, {"new": True})
        self.assertEqual(jsonstore.read(path), {"old": True})
        self.assertEqual([p.name for p in self.data_dir.iterdir()], ["x.json"])

    def test_replacing_a_file_that_is_open_elsewhere_is_tried_again(self):
        path, tmp = self.data_dir / "x.json", self.data_dir / "x.json.tmp"
        real_replace, failures, pauses = os.replace, [PermissionError(13, "in use"), PermissionError(13, "in use")], []

        def replace(a, b):
            if failures:
                raise failures.pop()
            real_replace(a, b)

        tmp.write_text("new", "utf-8")
        with mock.patch("os.replace", side_effect=replace), mock.patch("time.sleep", side_effect=pauses.append):
            jsonstore.replace(tmp, path)
        self.assertEqual((path.read_text("utf-8"), tmp.exists(), len(pauses)), ("new", False, 2))
        # The same through a whole write
        failures.extend([PermissionError(13, "in use")])
        with mock.patch("os.replace", side_effect=replace), mock.patch("time.sleep"):
            jsonstore.write(path, {"a": 1})
        self.assertEqual(jsonstore.read(path), {"a": 1})

    def test_a_file_that_stays_in_use_gives_up_and_cleans_up(self):
        path, tmp, pauses = self.data_dir / "x.json", self.data_dir / "x.json.tmp", []
        path.write_text("old", "utf-8")
        tmp.write_text("new", "utf-8")
        with mock.patch("os.replace", side_effect=PermissionError(13, "in use")), \
                mock.patch("time.sleep", side_effect=pauses.append):
            with self.assertRaises(PermissionError):
                jsonstore.replace(tmp, path)
        self.assertEqual((path.read_text("utf-8"), tmp.exists()), ("old", False))
        self.assertEqual(len(pauses), len(jsonstore.PAUSES))
        self.assertLess(sum(pauses), 1)             # briefly: this happens inside a request

    def test_a_file_that_cannot_be_read_is_not_one_that_is_not_there(self):
        path = self.data_dir / "x.json"
        self.assertEqual(jsonstore.read(path, {"nothing": True}), {"nothing": True})
        jsonstore.write(path, {"a": 1})
        real, failures, pauses = Path.read_bytes, [PermissionError(13, "in use"), PermissionError(13, "in use")], []

        def in_use_for_a_moment(file):
            if failures:
                raise failures.pop()
            return real(file)

        with mock.patch.object(Path, "read_bytes", in_use_for_a_moment), mock.patch("time.sleep", pauses.append):
            self.assertEqual(jsonstore.read(path), {"a": 1})
        self.assertEqual(len(pauses), 2)
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "no")), mock.patch("time.sleep"):
            for change in (lambda: jsonstore.read(path, {}), lambda: jsonstore.update(path, {}, lambda d: d.update(b=2))):
                with self.assertRaises(ListlarkError) as raised:
                    change()
                self.assertEqual(raised.exception.as_dict(), {"code": "file_unreadable", "params": {"file": "x.json"}})
        self.assertEqual(jsonstore.read(path), {"a": 1}, "nothing was written over it")

    def test_concurrent_updates_do_not_lose_changes(self):
        path = self.data_dir / "count.json"

        def add():
            for _ in range(50):
                jsonstore.update(path, {"n": 0}, lambda d: d.update(n=d["n"] + 1))

        threads = [threading.Thread(target=add) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(jsonstore.read(path)["n"], 400)


class TimeTest(DataDirCase):
    def setUp(self):
        super().setUp()
        self.configure(search={"max_age_hours": 24})
        freeze_time(self, at(2026, 12, 14, 12, 0))

    def test_cutoff_and_first_day(self):
        self.assertEqual(timeutil.cutoff(), at(2026, 12, 13, 12, 0))
        self.assertEqual(timeutil.first_day(), "2026-12-13")

    def test_exact_moment_wins_over_the_day(self):
        self.assertTrue(timeutil.is_recent("2026-12-13", "2026-12-13T12:00:00+01:00"))
        self.assertFalse(timeutil.is_recent("2026-12-13", "2026-12-13T11:59:59+01:00"))

    def test_day_only_and_no_date(self):
        self.assertTrue(timeutil.is_recent("2026-12-13"))
        self.assertFalse(timeutil.is_recent("2026-12-12"))
        self.assertTrue(timeutil.is_recent(""))
        self.assertTrue(timeutil.is_recent("2026-12-13", "not a date"))
        self.assertTrue(timeutil.is_recent("2026-12-13", "2026-12-13T10:00:00"))     # no zone: the day decides

    def test_the_limit_is_a_setting(self):
        self.configure(search={"max_age_hours": 72})
        self.assertEqual(timeutil.first_day(), "2026-12-11")

    def test_a_limit_that_makes_no_sense_is_the_default(self):
        for value in ("24", None, [24], {"hours": 24}, True, False, 0, -5, float("inf"), float("-inf"), float("nan")):
            self.configure(search={"max_age_hours": None})
            paths.config_file().write_text(json.dumps({"search": {"max_age_hours": value}}), "utf-8")
            config.reset_cache()
            self.assertEqual(timeutil.max_age_hours(), 168, value)
            self.assertEqual(timeutil.first_day(), "2026-12-07", value)
        for value in (0.5, 24, 72.5):
            self.configure(search={"max_age_hours": value})
            self.assertEqual(timeutil.max_age_hours(), value)

    def test_a_limit_too_long_for_the_calendar_means_everything(self):
        # Also a whole number with more digits than a float can hold (it would fail in a check made for floats)
        for value in (1e9, 10 ** 9, 10 ** 400):
            self.configure(search={"max_age_hours": None})
            paths.config_file().write_text(json.dumps({"search": {"max_age_hours": value}}), "utf-8")
            config.reset_cache()
            self.assertEqual(timeutil.max_age_hours(), timeutil.MAX_AGE_LIMIT)
            self.assertEqual(timeutil.first_day(), "2016-12-06")             # ten years of 366 days back
            self.assertTrue(timeutil.is_recent("2020-01-01"))
        paths.config_file().write_text(json.dumps({"search": {"max_age_hours": -(10 ** 400)}}), "utf-8")
        config.reset_cache()
        self.assertEqual(timeutil.max_age_hours(), 168)

    def test_parse_moment_at_the_ends_of_the_calendar(self):
        # Placeholders some sites publish. Whether such a moment can be written as local time depends on the time
        # zone of the computer; what holds everywhere is that nothing fails and the day is the one the site wrote
        for text in ("9999-12-31T23:59:59+00:00", "0001-01-01T00:00:01+00:00", "0001-01-01T00:00:01",
                     "9999-12-31 23:59:59 UTC"):
            day, moment = timeutil.parse_moment(text)
            self.assertEqual(day, text[:10], text)
            self.assertIn(moment[:10], ("", text[:10]), text)
        # These are outside the calendar in every time zone there is: the day, and no moment
        self.assertEqual(timeutil.parse_moment("9999-12-31T23:59:59-23:59"), ("9999-12-31", ""))
        self.assertEqual(timeutil.parse_moment("0001-01-01T00:00:01+23:59"), ("0001-01-01", ""))

    def test_parse_moment_takes_no_time_with_a_date_that_never_ends(self):
        with at_once(self):
            self.assertEqual(timeutil.parse_moment("2031-03-04" + " " * 100_000 + "x"), ("2031-03-04", ""))

    def test_parse_moment_when_the_moment_does_not_fit_in_the_calendar(self):
        class Moment(datetime):
            def astimezone(self, tz=None):
                raise OverflowError("date value out of range")

        with mock.patch("listlark.timeutil.datetime", Moment):
            self.assertEqual(timeutil.parse_moment("9999-12-31T23:59:59+00:00"), ("9999-12-31", ""))

    def test_parse_moment_when_the_system_cannot_place_the_moment(self):
        class Moment(datetime):
            def astimezone(self, tz=None):
                raise OSError(22, "Invalid argument")         # Windows, for moments before 1970

        with mock.patch("listlark.timeutil.datetime", Moment):
            self.assertEqual(timeutil.parse_moment("1969-12-31T12:00:00"), ("1969-12-31", ""))

    def test_parse_moment(self):
        self.assertEqual(timeutil.parse_moment("2026-12-14"), ("2026-12-14", ""))
        self.assertEqual(timeutil.parse_moment("2026-12-14T00:00:00+00:00"), ("2026-12-14", ""))
        self.assertEqual(timeutil.parse_moment(""), ("", ""))
        self.assertEqual(timeutil.parse_moment(None), ("", ""))
        self.assertEqual(timeutil.parse_moment("2026-12-14 whatever"), ("2026-12-14", ""))
        self.assertEqual(timeutil.parse_moment("yesterday"), ("", ""))

    def test_parse_moment_gives_local_time(self):
        # Whatever the time zone of the computer: the same instant, written as the local day and time
        instant = datetime(2026, 12, 14, 9, 30, tzinfo=timezone.utc)
        here = instant.astimezone()
        day, moment = timeutil.parse_moment("2026-12-14 09:30:00 UTC")
        self.assertEqual(datetime.fromisoformat(moment), instant)
        self.assertEqual((day, moment), (here.date().isoformat(), here.isoformat(timespec="seconds")))

    def test_parse_moment_with_z(self):
        instant = datetime(2026, 12, 14, 9, 30, tzinfo=timezone.utc)
        day, moment = timeutil.parse_moment("2026-12-14T09:30:00.123Z")
        self.assertEqual(datetime.fromisoformat(moment), instant)
        self.assertEqual(day, instant.astimezone().date().isoformat())


class LogTest(DataDirCase):
    def setUp(self):
        super().setUp()
        root = logging.getLogger("listlark")
        before = (list(root.handlers), root.level, root.propagate, log._ready)
        self.addCleanup(self.restore, *before)

    def restore(self, handlers, level, propagate, ready):
        root = logging.getLogger("listlark")
        for handler in list(root.handlers):
            root.removeHandler(handler)
            if handler not in handlers:
                handler.close()
        for handler in handlers:
            root.addHandler(handler)
        root.setLevel(level)
        root.propagate, log._ready = propagate, ready

    @unittest.skipUnless(POSIX, "file permissions are a POSIX thing")
    def test_the_log_and_its_folders_are_private(self):
        os.chmod(self.data_dir, 0o755)
        old_mask = os.umask(0o022)
        self.addCleanup(os.umask, old_mask)
        with mock.patch("sys.stderr"):
            log.setup(to_file=True)
        log.get("test").info("a line")
        file = paths.logs_dir() / "listlark.log"
        self.assertEqual((mode(self.data_dir), mode(paths.logs_dir()), mode(file)), (0o700, 0o700, 0o600))

    @unittest.skipUnless(POSIX, "file permissions are a POSIX thing")
    def test_the_log_that_is_started_when_the_last_one_is_full_is_private_too(self):
        old_mask = os.umask(0o022)
        self.addCleanup(os.umask, old_mask)
        with mock.patch("sys.stderr"):
            log.setup(to_file=True)
        (handler,) = [h for h in logging.getLogger("listlark").handlers if isinstance(h, logging.FileHandler)]
        handler.maxBytes = 200
        for n in range(20):
            log.get("test").info("line %d %s", n, "x" * 50)
        files = sorted(p.name for p in paths.logs_dir().iterdir())
        self.assertEqual(files, ["listlark.log", "listlark.log.1", "listlark.log.2", "listlark.log.3"])
        for name in files:
            self.assertEqual(mode(paths.logs_dir() / name), 0o600, name)

    def test_the_home_folder_stays_out_however_it_is_written(self):
        with mock.patch.object(Path, "home", return_value=Path("/home/ana.example")):
            self.assertEqual(log.private("Cannot read /home/ana.example/.local/share/listlark/x.json"),
                             "Cannot read ~/.local/share/listlark/x.json")
            self.assertEqual(log.private("nothing to hide in /usr/lib"), "nothing to hide in /usr/lib")
        for home in ("/", ""):
            with mock.patch.object(Path, "home", return_value=Path(home) if home else Path()):
                self.assertEqual(log.private("/usr/lib/x and /home/x"), "/usr/lib/x and /home/x")
        with mock.patch.object(Path, "home", side_effect=RuntimeError("no home")):
            self.assertEqual(log.private("as it is"), "as it is")

    def test_the_home_folder_behind_a_link_stays_out_too(self):
        real = self.data_dir.resolve() / "disk" / "ana.example"
        real.mkdir(parents=True)
        link = self.data_dir / "home-link"
        symlink(self, real, link, target_is_directory=True)
        with mock.patch.object(Path, "home", return_value=link):
            self.assertEqual(log.private(f"Wrote {real}/Listlark/data/offers.json"),
                             "Wrote ~/Listlark/data/offers.json")
            self.assertEqual(log.private(f"Wrote {link}/Listlark/data/offers.json"),
                             "Wrote ~/Listlark/data/offers.json")

    def test_windows_spellings_of_the_home_folder(self):
        home = "C:\\Users\\Ana Example"

        def private(text, folder=home, ignore_case=True):
            pattern, words = log._private_pattern(((folder, "", "~"),), ignore_case)
            return pattern.sub(lambda m: words[m[0].lower() if ignore_case else m[0]], text)

        file = home + "\\AppData\\Roaming\\Listlark\\offers.json"
        as_error = str(FileNotFoundError(2, "No such file or directory", file))
        self.assertIn("C:\\\\Users\\\\Ana Example", as_error)                 # doubled, as error messages write them
        self.assertEqual(private(as_error),
                         "[Errno 2] No such file or directory: '~\\\\AppData\\\\Roaming\\\\Listlark\\\\offers.json'")
        self.assertEqual(private("c:\\users\\ana example\\x"), "~\\x")              # another letter case
        self.assertEqual(private("C:/Users/Ana Example/x"), "~/x")                 # forward slashes
        self.assertEqual(private(home + "\\x"), "~\\x")
        # Where upper and lower case are different folders, they are not mixed up
        self.assertEqual(private("/HOME/ANA/x /home/ana/x", "/home/ana", False), "/HOME/ANA/x ~/x")
        # A home that is the root of a disk is nothing to look for
        self.assertIsNone(log._private_pattern((("C:\\", "", "~"),), True))
        self.assertIsNone(log._private_pattern((("/", "/", "~"),), False))

    def test_a_logged_line_goes_through_it(self):
        formatter = log._Formatter("%(message)s")
        file = str(Path.home() / "f.json")
        record = logging.LogRecord("listlark.x", logging.INFO, __file__, 1, "Reading %s", (file,), None)
        self.assertEqual(formatter.format(record), "Reading ~" + os.sep + "f.json")

    def test_the_folder_the_app_runs_from_and_the_data_folder_stay_out_too(self):
        """Their names and places say what the user does and where it is kept, also when the home folder is hidden
        (~/Desktop/<what I am doing>/listlark/…)."""
        app, data = paths.package_dir().parent, paths.data_dir()
        self.assertEqual(log.private(f'File "{app / "listlark" / "sync.py"}", line 7'),
                         'File "<app>' + os.sep + "listlark" + os.sep + 'sync.py", line 7')
        self.assertEqual(log.private(f"Cannot write {data / 'data' / 'offers.json'}"),
                         "Cannot write <data>" + os.sep + "data" + os.sep + "offers.json")
        self.assertEqual(log.private(f"{data} and {app} and {Path.home() / 'x'}"),
                         "<data> and <app> and ~" + os.sep + "x")
        self.assertEqual(log.private(OSError(2, "No such file or directory", str(data / "x.json"))),
                         f"[Errno 2] No such file or directory: '<data>{os.sep}x.json'".replace("\\", "\\\\"))
        self.assertEqual(log.private("nothing to hide in /usr/lib"), "nothing to hide in /usr/lib")
        self.assertEqual(log.private(""), "")
        self.assertEqual(log.private(None), "None")

    def test_a_folder_is_only_hidden_where_it_is_a_folder(self):
        """A short folder is the beginning of ordinary words and part of web addresses: those are left alone."""
        with mock.patch.object(Path, "home", return_value=Path("/home/ana")), \
                mock.patch("listlark.paths.data_dir", return_value=Path("/data")), \
                mock.patch("listlark.paths.package_dir", return_value=Path("/srv/app/listlark")):
            for text in ("/database/x", "see https://example.com/data/x", "/home/anabel/x", "/srv/application",
                         "metadata/data", "/srv/app.py"):
                self.assertEqual(log.private(text), text)
            self.assertEqual(log.private("Cannot read /data/offers.json: [Errno 13] in '/srv/app/listlark/sync.py'"),
                             "Cannot read <data>/offers.json: [Errno 13] in '<app>/listlark/sync.py'")
            self.assertEqual(log.private('open("/home/ana") failed; /data, /srv/app. file:///home/ana/x'),
                             'open("~") failed; <data>, <app>. file://~/x')

    def test_the_longest_folder_wins_when_one_is_inside_another(self):
        # The service runs from a copy of the code inside the data folder; a data folder may sit inside the home
        home, data = Path("/home/ana.example"), Path("/home/ana.example/.local/share/listlark")
        with mock.patch.object(Path, "home", return_value=home), \
                mock.patch("listlark.paths.data_dir", return_value=data), \
                mock.patch("listlark.paths.package_dir", return_value=data / "app" / "listlark"):
            self.assertEqual(log.private("/home/ana.example/.local/share/listlark/app/listlark/cli.py"),
                             "<app>/listlark/cli.py")
            self.assertEqual(log.private("/home/ana.example/.local/share/listlark/data/x.json"), "<data>/data/x.json")
            self.assertEqual(log.private("/home/ana.example/Documents/cv.pdf"), "~/Documents/cv.pdf")
            self.assertEqual(log.private("/home/ana.example"), "~")

    def test_a_traceback_in_the_log_names_no_folder_of_the_user(self):
        with mock.patch("sys.stderr"):
            log.setup(to_file=True)
        try:
            (paths.data_dir() / "missing" / "x.json").read_text("utf-8")
        except OSError:
            log.get("test").exception("Reading failed")
        logged = (paths.logs_dir() / "listlark.log").read_text("utf-8")
        self.assertIn("Traceback", logged)
        self.assertIn("<data>", logged)
        self.assertIn('File "<app>', logged)                # this very file, in the checkout the tests run from
        for folder in (paths.data_dir(), paths.package_dir().parent, Path.home()):
            self.assertNotIn(str(folder), logged)
        self.assertNotIn(paths.package_dir().parent.name + os.sep, logged)


class TextTest(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(text.clean("  <b>Head&nbsp;of</b>\n Sales &amp; Ops "), "Head of Sales & Ops")
        self.assertEqual(text.clean(None), "")
        self.assertEqual(text.clean("abcdef", 3), "abc")

    def test_norm(self):
        self.assertEqual(text.norm("Évora ÑU Zürich"), "evora nu zurich")

    def test_meta_and_attribute(self):
        page = '<meta content="Nurse &amp; Midwife" property="og:title"><meta name="x" content="y">'
        self.assertEqual(text.meta(page, "og:title"), "Nurse & Midwife")
        self.assertEqual(text.meta(page, "missing"), "")
        self.assertEqual(text.attribute('<img alt="Acme logo" src="/a.png">', "src"), "/a.png")

    def test_name_of_and_join_unique(self):
        self.assertEqual(text.name_of({"name": " Acme "}), "Acme")
        self.assertEqual(text.name_of([{"name": "First"}, "Second"]), "First")
        self.assertEqual(text.join_unique(["Berlin", "berlín", "", "Germany"]), "Berlin, Germany")

    def test_short_list(self):
        self.assertEqual(text.short_list(["A", "B", "A", "C", "D"]), "A / B / C / …")

    def test_html_to_text_drops_scripts(self):
        self.assertEqual(text.html_to_text("<p>Hi</p><script>evil()</script><style>p{}</style> there"), "Hi there")

    def test_work_mode_from_text(self):
        self.assertEqual(text.work_mode_from_text("Hybrid / Remote"), "hybrid")
        self.assertEqual(text.work_mode_from_text("Teletrabajo"), "remote")
        self.assertEqual(text.work_mode_from_text("On-site, Vienna"), "onsite")
        self.assertEqual(text.work_mode_from_text("Vienna"), "")

    def test_the_work_mode_is_read_in_the_languages_of_the_sites(self):
        for mode, texts in {
            "remote": ("Paris, France (À distance)", "France (Télétravail)", "Travail à distance", "Homeoffice",
                       "Amsterdam, Nederland (Op afstand)", "Thuiswerk", "Warszawa, Polska (Zdalnie)", "Praca zdalna",
                       "Stockholm, Sverige (Distans)", "Lisboa (Teletrabalho)", "Trabalho à distância", "Telelavoro",
                       "Milano (Da remoto)", "Oslo (Fjernarbeid)", "Helsinki (Etätyö)", "Praha (Na dálku)",
                       "Budapest (Távmunka)", "București (La distanță)", "Telearbeit", "Working from home"),
            "hybrid": ("Paris (Hybride)", "Lisboa (Híbrido)", "Milano (Ibrido)", "Warszawa (Hybrydowo)",
                       "Madrid (Semipresencial)", "Madrid (Semi presencial)"),
            "onsite": ("Berlin (Vor Ort)", "Paris (Sur site)", "Utrecht (Op locatie)", "Milano (In sede)",
                       "Stockholm (På plats)", "Warszawa (Stacjonarnie)", "Madrid (Presencial)", "Dublin (On-site)",
                       "Staff Nurse (not remote)", "Lisbon, no remote", "Non-remote role"),
        }.items():
            for written in texts:
                self.assertEqual(text.work_mode_from_text(written), mode, written)

    def test_what_a_job_is_about_is_not_its_work_mode(self):
        for title in ("Remote Sensing Analyst", "Nurse, Remote Patient Monitoring", "Remote-Control Technician",
                      "Hybrid Cloud Architect", "Hybrid Vehicle Mechanic", "Distance Learning Tutor",
                      "Conseiller clientèle à distance", "Commission Site Clerk"):
            self.assertEqual(text.work_mode_from_text(title), "", title)
        self.assertEqual(text.work_mode_from_text("Remote Controller"), "remote")
        self.assertEqual(text.work_mode_from_text("Hybrid Cloud Architect (Remote)"), "remote")


class OnePassTest(unittest.TestCase):
    """The scanning of whole pages gives what the patterns it replaces gave, and never starts again from every "<"."""

    PIECES = ["<", ">", "<>", "</", "a", " ", "\n", "<script", "</script>", "<SCRIPT>", "</Script>", "<style",
              "</style>", "<title", "</title>", "</TITLE>", "<meta", "<META ", "<img", "<link",
              'type="application/ld+json"', "type = 'application/ld+json'", '"', "'", "<scripts", "<metas", "<titlebar",
              "é", "İ", "=", "/"]
    LD_JSON = r"""<script[^>]*type\s*=\s*["']application/ld\+json["'][^>]*>(.*?)</script>"""

    def test_same_results_as_the_patterns(self):
        import random
        import re
        rnd = random.Random(2031)
        for _ in range(20_000):
            page = "".join(rnd.choice(self.PIECES) for _ in range(rnd.randint(0, 12)))
            title = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
            expected = {
                "strip_tags": re.sub(r"<[^>]+>", " ", page),
                "without_code": re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S | re.I),
                "title_of": title.group(1) if title else "",
                "ld_json_blocks": re.findall(self.LD_JSON, page, re.S | re.I),
                "tags": [re.findall(rf"<{name}\b[^>]*>", page, re.I) for name in ("meta", "img", "link")],
            }
            found = {
                "strip_tags": text.strip_tags(page), "without_code": text.without_code(page),
                "title_of": text.title_of(page), "ld_json_blocks": jobposting.ld_json_blocks(page),
                "tags": [text.tags(page, name) for name in ("meta", "img", "link")],
            }
            self.assertEqual(found, expected, repr(page))

    def test_hostile_pages_take_no_time(self):
        for page in ("<" * 300_000, "<script " * 40_000, "<meta" * 60_000, "<title" * 60_000,
                     '<script type="application/ld+json">' * 20_000, "<img " * 60_000 + ">", "<script " * 60_000 + ">"):
            with at_once(self, page[:20]):
                text.clean(page, 30_000)
                text.html_to_text(page)
                text.meta(page, "og:title")
                text.title_of(page)
                text.tags(page, "link")
                jobposting.find_node(page)

    def test_bytes_in_the_encoding_they_say(self):
        for charset, data, expected in (("utf-8", "é".encode(), "é"), ("ISO-8859-1", b"\xe9", "é"), (None, "é".encode(), "é"),
                                        ("windows-1252", b"\x80", "€"), ("no-such-thing", "é".encode(), "é"),
                                        ("zlib", "é".encode(), "é"), ("idna", "é".encode(), "é"),
                                        ("undefined", "é".encode(), "é"), ("a\0b", "é".encode(), "é"),
                                        ("utf-8", b"\xff", "\ufffd")):
            self.assertEqual(text.decode(data, charset), expected, charset)
        with at_once(self):
            self.assertEqual(len(text.decode(b"9" * 1_000_000, "Punycode")), 1_000_000)

    def test_the_words_that_name_a_company(self):
        for name, expected in (("Acme Spain S.L.", ["acme", "spain"]), ("Beta GmbH", ["beta"]),
                               ("Société Générale S.A.", ["societe", "generale"]), ("ING", ["ing"]),
                               ("GmbH", ["gmbh"]), ("Hello Fresh SE", ["hello", "fresh"]), ("", []),
                               ("Globex S.L.U.", ["globex"]), ("Globex S.r.l.", ["globex"]),
                               ("Globex GmbH & Co. KG", ["globex"]), ("Globex Sp. z o.o.", ["globex"]),
                               ("Globex e.K.", ["globex"]), ("Globex LP", ["globex"]), ("Globex A/S", ["globex"]),
                               ("Globex Bank, N.A.", ["globex", "bank"]), ("Globex S.A. de C.V.", ["globex"]),
                               ("Plan A+", ["plan", "a"])):
            self.assertEqual(text.company_words(name), expected, name)

    def test_a_long_run_of_accents_takes_no_time(self):
        accents = "\u0316\u0301" * 200_000                   # in an order that has to be put right
        with at_once(self):
            self.assertEqual(text.norm(f"Caf{accents}é"), "cafe")
            self.assertEqual(text.words(f"Caf{accents}é ﬁn"), ["cafe", "fin"])
            self.assertEqual(notice.normalize(f"Caf{accents}é"), "cafe")

    def test_a_tag_that_is_too_long_is_not_markup(self):
        self.assertEqual(text.tags("<img " + "x" * text.MAX_TAG + "><img src='a.png'>", "img"), ["<img src='a.png'>"])


class UrlsTest(unittest.TestCase):
    def test_the_domain_of_a_host(self):
        for host, domain in {
                "www.jobs.example.co.uk": "example.co.uk", "jobs.example.ac.uk": "example.ac.uk",
                "careers.example.edu.au": "example.edu.au", "jobs.trust.example.nhs.uk": "example.nhs.uk",
                "www.example.or.jp": "example.or.jp", "jobs.example.net.au": "example.net.au",
                "jobs.example.govt.nz": "example.govt.nz", "karriere.example.gv.at": "example.gv.at",
                "careers.example.on.ca": "example.on.ca", "empleo.example.gob.mx": "example.gob.mx",
                "www.oakwood.kent.sch.uk": "oakwood.kent.sch.uk", "jobs.example.scot.nhs.uk": "example.scot.nhs.uk",
                "www.example.nhs.wales": "example.nhs.wales", "careers.example.gov.scot": "example.gov.scot",
                "jobs.example.k12.ca.us": "example.k12.ca.us", "www.example.school.nz": "example.school.nz",
                "emploi.example.asso.fr": "example.asso.fr",
                "boards.greenhouse.io": "greenhouse.io", "jobs.acme.de": "acme.de", "go.acme.com": "acme.com",
                "acme.de": "acme.de", "www.nhs.uk": "nhs.uk", "": "", None: ""}.items():
            self.assertEqual(urls.domain_of(host), domain, host)

    def test_the_source_of_an_address(self):
        for url, source in {
                "https://de.linkedin.com/jobs/view/1": "LinkedIn", "https://lnkd.in/dAbc123": "LinkedIn",
                "https://uk.indeed.com/viewjob?jk=1": "Indeed",
                "https://www.glassdoor.de/job-listing/1": "Glassdoor", "https://glassdoor.co.uk/job/1": "Glassdoor",
                "https://www.stepstone.at/stellenangebote--1": "StepStone", "https://www.xing.com/jobs/1": "XING",
                "https://www.arbeitsagentur.de/jobsuche/jobdetail/1": "Arbeitsagentur",
                "https://www.reed.co.uk/jobs/nurse/1": "Reed", "https://www.jobs.nhs.uk/candidate/1": "NHS Jobs",
                "https://www.jobs.ac.uk/job/1": "jobs.ac.uk", "https://www.infojobs.net/1": "InfoJobs",
                "https://candidat.francetravail.fr/offres/1": "France Travail",
                "https://www.ziprecruiter.com/c/1": "ZipRecruiter", "https://www.jobbank.gc.ca/1": "Job Bank",
                "https://mx.computrabajo.com/1": "Computrabajo", "https://www.seek.com.au/job/1": "SEEK",
                "https://www.naukri.com/1": "Naukri"}.items():
            self.assertEqual(urls.source_of_url(url), source, url)
            self.assertEqual(urls.company_slug(url), "", url)
        for of_a_company in ("https://careers.acme.example/job/1", "https://jobs.reed.example/1",
                             "https://www.monsterbakery.example/jobs", "https://notxing.com/1",
                             "https://jobs.example.ac.uk/1", "https://jobs.trust.nhs.uk/1"):
            self.assertEqual(urls.source_of_url(of_a_company), urls.COMPANY_SITE, of_a_company)
        for not_an_address in ("https://[acme].com/careers", "http://[", ""):
            self.assertEqual(urls.source_of_url(not_an_address), urls.COMPANY_SITE)

    def test_company_slug(self):
        self.assertEqual(urls.company_slug("https://jobs.ashbyhq.com/acme-labs/123"), "acme-labs")
        self.assertEqual(urls.company_slug("https://acme.recruitee.com/o/nurse"), "acme")
        self.assertEqual(urls.company_slug("https://www.linkedin.com/jobs/view/1"), "")
        self.assertEqual(urls.company_slug("https://careers.acme.example/x"), "acme")
        self.assertEqual(urls.company_from_slug("acme-labs_gmbh"), "Acme labs gmbh")

    def test_clean_company_name(self):
        for english in ("Careers at Acme", "Your career at Acme", "Jobs and careers at Acme", "Acme Jobs"):
            self.assertEqual(urls.clean_company_name(english), "Acme", english)
        for german in ("Karriere bei Acme", "Jobs bei Acme", "Arbeiten bei der Acme", "Stellenangebote beim Acme",
                       "Deine Karriere bei Acme", "Acme Karriere", "Acme – Stellenangebote"):
            self.assertEqual(urls.clean_company_name(german), "Acme", german)
        self.assertEqual(urls.clean_company_name("Careers at Den Haag"), "Den Haag")

    def test_logo_url_and_web_url(self):
        self.assertEqual(urls.logo_url("/logo.png", "https://acme.example/jobs/1"), "https://acme.example/logo.png")
        self.assertEqual(urls.logo_url("data:image/png;base64,xx", "https://acme.example/"), "")
        self.assertEqual(urls.logo_url(None, "https://acme.example/"), "")
        self.assertTrue(urls.is_web_url("https://acme.example/job"))
        self.assertFalse(urls.is_web_url("javascript:alert(1)"))
        self.assertFalse(urls.is_web_url("file:///etc/passwd"))
        self.assertFalse(urls.is_web_url(None))

    def test_a_logo_never_points_at_this_computer_or_the_local_network(self):
        base = "https://careers.acme.example/o/nurse"
        for src in ("http://192.168.1.1/cgi-bin/luci?reboot=1", "http://127.0.0.1:631/admin?op=x",
                    "//10.0.0.5:8080/x.png", "http://localhost/x.png", "http://LOCALHOST:8765/x.png",
                    "http://printer/x.png", "http://nas.local/x.png", "http://router.lan/x.png",
                    "http://build.internal/x.png", "http://x.home.arpa/x.png", "http://app.localhost/x.png",
                    "http://nas.local./x.png", "http://[::1]/x.png", "http://[fe80::1]/x.png",
                    "http://[::ffff:127.0.0.1]/x.png", "http://169.254.169.254/latest", "http://0.0.0.0/x.png",
                    "http://2130706433/x.png", "http://127.1/x.png", "http://0x7f.0.0.1/x.png", "http://[::1",
                    "http:///x.png"):
            self.assertEqual(urls.logo_url(src, base), "", src)
        self.assertEqual(urls.logo_url("/icon.png", "http://192.168.1.1/jobs/1"), "")   # nor through the page itself
        # Sites of the internet, by name or by address, may have the logo
        for src in ("https://cdn.example.com/a.png", "http://8.8.8.8/a.png", "https://[2606:4700:4700::1111]/a.png",
                    "https://d1a2b3.cloudfront.net/accounts/1/logo", "https://example.com./a.png",
                    "https://internal.example.com/a.png", "https://local.example/a.png"):
            self.assertEqual(urls.logo_url(src, base), src)
        self.assertEqual(urls.logo_url("//cdn.example.com/a.png", base), "https://cdn.example.com/a.png")

    def test_slug_key(self):
        self.assertEqual(urls.slug_key("Example.work"), "examplework")


class SalaryTest(unittest.TestCase):
    def test_make(self):
        self.assertEqual(salary.make(95000, 135000, "eur", "year"),
                         {"min": 95000.0, "max": 135000.0, "currency": "EUR", "period": "YEAR"})
        self.assertEqual(salary.make(None, "50,000", "USD")["min"], 50000.0)
        self.assertEqual(salary.make(60, 40, "EUR", "HOUR")["min"], 40.0)
        self.assertIsNone(salary.make(None, 0))
        self.assertIsNone(salary.make("soon", None))

    def test_make_understands_the_names_sites_give_to_the_periods(self):
        for said, period in (("per-hour-wage", "HOUR"), ("Hourly", "HOUR"), ("per-day-wage", "DAY"), ("DAY", "DAY"),
                             ("per-week-salary", "WEEK"), ("per-month-salary", "MONTH"), ("monthly", "MONTH"),
                             ("per-year-salary", "YEAR"), ("yearly", "YEAR"), ("Jahr", "YEAR"), ("mes", "MONTH")):
            self.assertEqual(salary.make(2000, 3000, "EUR", said),
                             {"min": 2000.0, "max": 3000.0, "currency": "EUR", "period": period}, said)

    def test_figures_that_a_site_gives_as_a_text(self):
        for low, high, period, found in (("45.000", "55.000", "YEAR", (45000, 55000)),
                                         ("45,000.00", "55,000.00", "YEAR", (45000, 55000)),
                                         ("38,50", "52", "HOUR", (38.5, 52)),
                                         ("45000,00", None, "YEAR", (45000, 45000)),
                                         ("38.461", "45.673", "HOUR", (38.461, 45.673)),
                                         ("1,500", "1,800", "HOUR", (1500, 1800)),
                                         (" 38.461538 ", 45.125, "HOUR", (38.461538, 45.125))):
            s = salary.make(low, high, "EUR", period)
            self.assertEqual((s["min"], s["max"]), found, low)

    def test_figures_that_nobody_could_compare_are_a_text(self):
        # Two of the names have a period inside, and are not it: half a month's pay is not a month's
        for said in ("semi-month-salary", "bi-weekly", "one-time", "per project"):
            self.assertEqual(salary.make(2500, 3000, "usd", said), {"text": f"2500–3000 USD, {said}"})
        self.assertEqual(salary.make(45, 55, "EUR", "YEAR"), {"text": "45–55 EUR, year"})
        self.assertEqual(salary.make(6000, 9000, "USD", "YEAR")["max"], 9000.0)

    def test_without_a_period_only_what_cannot_be_a_month_s_pay_is_a_year_s(self):
        self.assertEqual(salary.make(38.5, 52.0, "USD"), {"text": "38.5–52 USD"})
        self.assertEqual(salary.make(2500, None, "EUR"), {"text": "2500 EUR"})
        for month, year, currency in ((9500, 30000, "EUR"), (15000, 45000, "USD"), (11000, 95000, "CHF"),
                                      (15000, 150000, "PLN"), (60000, 600000, "SEK"), (70000, 720000, "CZK"),
                                      (400000, 5000000, "JPY"), (90000, 1200000, "INR"), (45000, 480000, "MXN"),
                                      (38000, 400000, "ILS")):
            self.assertEqual(salary.make(month, None, currency), {"text": f"{month} {currency}"})
            self.assertEqual(salary.make(year, None, currency),
                             {"min": float(year), "max": float(year), "currency": currency, "period": ""})
        self.assertEqual(salary.make(150000, None, "LKR"), {"text": "150000 LKR"}, "a currency nothing is known of")

    def read(self, text):
        s = salary.from_text(text)
        return s.get("text") or (s["min"], s["max"], s["currency"], s["period"])

    def test_from_text(self):
        for text, found in {
                "Base salary range 123.000,00 €/year - 210.000,00 €/year": (123000, 210000, "EUR", "YEAR"),
                "€41,000.00/yr - €57,000.00/yr": (41000, 57000, "EUR", "YEAR"),
                "$45-60 per hour": (45, 60, "USD", "HOUR"), "$45 - $60 an hour": (45, 60, "USD", "HOUR"),
                "$30.00/hour - $40.00/hour": (30, 40, "USD", "HOUR"), "20 €/Std.": (20, 20, "EUR", "HOUR"),
                "15,50 € brutto pro Stunde": (15.5, 15.5, "EUR", "HOUR"),
                "£12.21/hr - £13.75/hr": (12.21, 13.75, "GBP", "HOUR"),
                "£450.00/day - £500.00/day": (450, 500, "GBP", "DAY"), "450 € am Tag": (450, 450, "EUR", "DAY"),
                "$1,500.00/week - $1,800.00/week": (1500, 1800, "USD", "WEEK"),
                "3.200 €/Monat - 3.800 €/Monat": (3200, 3800, "EUR", "MONTH"),
                "3.500 € al mes": (3500, 3500, "EUR", "MONTH"), "€2,500/mo": (2500, 2500, "EUR", "MONTH"),
                "45.000 € - 55.000 € brutos al año": (45000, 55000, "EUR", "YEAR"),
                "45 000 €/an": (45000, 45000, "EUR", "YEAR"), "€60,000 p.a.": (60000, 60000, "EUR", "YEAR"),
                "62k GBP": (62000, 62000, "GBP", ""), "50.000-60.000 euros": (50000, 60000, "EUR", ""),
                "$85K/yr - $110K/yr · Medical, +1 benefit": (85000, 110000, "USD", "YEAR"),
                "€60k – €80k • 0.05% – 0.15%": (60000, 80000, "EUR", ""),
                "50000-60000": (50000, 60000, "", "")}.items():
            self.assertEqual(self.read(text), found, text)
        self.assertEqual(salary.from_text("Competitive"), {"text": "Competitive"})
        self.assertIsNone(salary.from_text(""))
        self.assertIsNone(salary.from_text(None))

    def test_thousands_however_they_are_written(self):
        for text, found in {
                "€60–100k": (60000, 100000, "EUR", ""), "$90-$120k": (90000, 120000, "USD", ""),
                "90–120k €": (90000, 120000, "EUR", ""), "€2.5k-3k/month": (2500, 3000, "EUR", "MONTH"),
                "$900 - $1.2k a week": (900, 1200, "USD", "WEEK"), "45-50 Tsd. €": (45000, 50000, "EUR", ""),
                "CHF 100'000 - 120'000": (100000, 120000, "CHF", ""), "CHF 95’000/yr": (95000, 95000, "CHF", "YEAR"),
                "₹12,00,000/yr - ₹18,00,000/yr": (1200000, 1800000, "INR", "YEAR"),
                "₹1,200,000.00/yr": (1200000, 1200000, "INR", "YEAR"),
                "PLN 15 000 - 20 000 / month": (15000, 20000, "PLN", "MONTH")}.items():
            self.assertEqual(self.read(text), found, text)

    def test_every_currency_by_its_own_name(self):
        for written, code in {
                "$": "USD", "US$": "USD", "CA$": "CAD", "C$": "CAD", "A$": "AUD", "AU$": "AUD", "NZ$": "NZD",
                "HK$": "HKD", "S$": "SGD", "MX$": "MXN", "R$": "BRL", "NT$": "TWD", "€": "EUR", "£": "GBP",
                "¥": "JPY", "CN¥": "CNY", "₹": "INR", "₪": "ILS", "₩": "KRW", "CHF": "CHF", "PLN ": "PLN",
                "SEK": "SEK", "NOK ": "NOK", "DKK": "DKK", "CZK": "CZK", "AED": "AED", "ZAR": "ZAR",
                "CLP": "CLP"}.items():
            self.assertEqual(self.read(f"{written}90,000.00/yr - {written}120,000.00/yr"),
                             (90000, 120000, code, "YEAR"), written)
        self.assertEqual(self.read("15 000 zł/mies. - 20 000 zł/mies."), (15000, 20000, "PLN", "MONTH"))
        self.assertEqual(self.read("720 000 Kč"), (720000, 720000, "CZK", ""))

    def test_a_text_that_is_not_clear_stays_a_text(self):
        for text in ("$45 - $60", "€3,500", "€60–80/yr", "60 000 Kč",           # paid by what?
                     "$500/project", "$2,500 semi-monthly", "$1,200 bi-weekly", "2.000 €/mes netos",
                     "₹12-18 LPA", "$1.2M", "$1.5 million", "1.2 crore INR",    # in units nobody explained
                     "From $50,000/yr", "Up to £60,000 a year", "Ab 50.000 €", "$120,000+", "OTE $120,000",
                     "$50/hr - $90,000/yr", "$100,000 - €90,000", "$90,000 CAD", "$120,000 - $90,000",
                     "45-50.000 €", "$90 - $120,000 a year", "KWD 950.000/month",
                     "€2.500 x 14", "2.000 €/mes en 14 pagas", "$80,000 • $20,000 bonus",
                     "45 000 kr/month", "Rs 50,000/month", "COL$ 5.000.000/mes", "R45,000/month"):
            self.assertEqual(salary.from_text(text), {"text": text})

    def test_whether_a_line_names_an_amount_of_money(self):
        for line in ("€60,000 - €80,000 / year", "USD 100K", "45 EUR/hour", "CHF 95’000 / Jahr", "SEK 45,000/month",
                     "₹12,00,000/yr", "8 000 zł", "R$ 8.000/mês", "60k€", "€60–100k"):
            self.assertTrue(salary.has_money(line), line)
        for line in ("2 connections work here", "60K–80K", "Actively recruiting", "Try 1 month", "Top 10 employer", ""):
            self.assertFalse(salary.has_money(line), line)

    def test_the_period_that_some_words_name(self):
        for words, period in (("Hourly pay range", "HOUR"), ("Salary per year (gross)", "YEAR"), ("pro Monat", "MONTH"),
                              ("Hourly, 40 hours per week", "HOUR"), ("Pay range, 20 hrs per week", ""),
                              ("Pay range (40 hours weekly)", ""), ("Pay for 5 days per week", ""),
                              ("Pay range (40h per week)", ""), ("Hourly, 3 shifts per week", "HOUR"),
                              ("Semi monthly pay", ""), ("Hourly rate, paid weekly", "HOUR"),
                              ("Night/Day shift pay", ""), ("Weekly or monthly pay", ""), ("Bi-weekly pay", ""),
                              ("", "")):
            self.assertEqual(salary.period_named(words), period, words)


class JobPostingTest(unittest.TestCase):
    PAGE = """<html><script type="application/ld+json">
    {"@graph": [{"@type": "Organization"}, {"@type": "JobPosting", "title": "Staff Nurse",
      "hiringOrganization": {"name": "Acme Clinic", "logo": {"url": "https://acme.example/logo.png"}},
      "jobLocation": [{"address": {"addressLocality": "Porto", "addressCountry": "PT"}}],
      "jobLocationType": "TELECOMMUTE",
      "baseSalary": {"currency": "EUR", "value": {"minValue": 30000, "maxValue": 36000, "unitText": "YEAR"}}}]}
    </script></html>"""

    def test_find_node_and_basic_data(self):
        node = jobposting.find_node(self.PAGE)
        self.assertEqual(node["title"], "Staff Nurse")
        data = jobposting.basic_data(node)
        self.assertEqual(data["title"], "Staff Nurse")
        self.assertEqual(data["company"], "Acme Clinic")
        self.assertEqual(data["logo"], "https://acme.example/logo.png")
        self.assertEqual(data["location"], "Porto, PT")
        self.assertEqual(data["work_mode"], "remote")
        self.assertEqual(data["salary"], {"min": 30000.0, "max": 36000.0, "currency": "EUR", "period": "YEAR"})

    def test_pages_without_a_posting(self):
        self.assertEqual(jobposting.find_node("<html><script type='application/ld+json'>{bad</script></html>"), {})
        self.assertEqual(jobposting.from_page("<html></html>"), {})


LAUNCHERS = ("Listlark.command", "Listlark.bat", "listlark.sh")      # at the top: double-clicked to start it


class RepositoryTest(DataDirCase):
    """What a checkout must never pick up by mistake, and what it must never leave out."""

    ROOT = paths.package_dir().parent
    STATE_FILES = [value for name, value in vars(paths).items() if name.isupper() and "." in str(value)]

    def ignored(self, names):
        """The names the ignore rules of the repository leave out, asked to git itself in an empty repository."""
        folder = Path(tempfile.mkdtemp(prefix="listlark-repo-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        shutil.copy(self.ROOT / ".gitignore", folder / ".gitignore")
        # Nothing of this computer's own git settings (its own list of ignored names) takes part
        environment = {**os.environ, "HOME": str(folder), "XDG_CONFIG_HOME": str(folder / "none"),
                       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        subprocess.run(["git", "init", "-q", str(folder)], check=True, capture_output=True, env=environment)
        # As bytes, and with no line endings: Windows would change them on the way
        answer = subprocess.run(["git", "-C", str(folder), "check-ignore", "-z", "--stdin"],
                                input="\0".join(names).encode("utf-8"), capture_output=True, env=environment)
        self.assertIn(answer.returncode, (0, 1), answer.stderr)
        return answer.stdout.decode("utf-8").split("\0")[:-1]

    def package_files(self):
        files = [p.relative_to(self.ROOT).as_posix() for top in ("listlark", "web", "site", "tests", "packaging", ".github")
                 for p in (self.ROOT / top).rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        return [name for name in files if not name.endswith(".DS_Store")] + [
            "config.example.json", "secrets.example.json", ".gitignore", ".gitattributes", *LAUNCHERS]

    def test_every_package_says_what_each_of_its_modules_is(self):
        for file in (self.ROOT / "listlark").glob("*/__init__.py"):
            said = ast.get_docstring(ast.parse(file.read_text("utf-8"))).lower()
            modules = sorted(module.stem for module in file.parent.glob("*.py") if module != file)
            self.assertEqual([name for name in modules if not re.search(rf"\b{name}\b", said)], [], file.parent.name)

    def test_no_test_takes_the_name_of_another(self):
        """Python keeps the last one, and the others are never run."""
        for file in (self.ROOT / "tests").glob("*.py"):
            for part in ast.walk(ast.parse(file.read_text("utf-8"))):
                if isinstance(part, (ast.Module, ast.ClassDef)):
                    names = [each.name for each in part.body if isinstance(each, (ast.ClassDef, ast.FunctionDef))]
                    self.assertEqual([name for name in set(names) if names.count(name) > 1], [], file.name)

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_nothing_of_the_app_is_ignored(self):
        files = self.package_files()
        self.assertGreater(len(files), 80)
        for name in LAUNCHERS:
            self.assertTrue((self.ROOT / name).is_file(), name)
        self.assertEqual(self.ignored(files), [])

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_what_a_data_folder_holds_is_ignored_wherever_it_is_put(self):
        inside = ["config.json", "config.json.bak", "secrets.json", "secrets.json.bak", "secrets copy.json",
                  *(f"data/{name}" for name in self.STATE_FILES), "data/store/tracking-applications.txt",
                  "backups/store/tracking-notes/20310304T100000Z.txt", "work/claude/system-abc.md",
                  "work/codex/codex-123-abc.answer.json", "prompts/offer_system.md", "files/cv.extracted.txt",
                  "extensions/private_one/settings.json", "extensions/private_one/extension.py",
                  "extensions/private_one/web/main.js", "extensions/private_one/web/style.css",
                  "logs/listlark.log", "logs/listlark.log.1", "logs/service.log",
                  "files/cv.pdf", "files/cv.docx", "files/cv.odt", "files/cv.rtf", "files/cv.txt", "files/cv.pages",
                  "files/cv", "files/photo.jpg", "files/cover letter.md"]
        # At the top of the checkout, copied into a folder of any name, and merged into the package by a disk that
        # does not tell upper case from lower case (the data folder is called like it)
        user_files = [prefix + name for prefix in ("", "mydata/", "Listlark/", "listlark/") for name in inside]
        user_files += ["profile.md", ".env", "alert.eml", "app/listlark/cli.py"]
        self.assertGreater(len(self.STATE_FILES), 12)
        user_files += [f"tests/fixtures/offers/{name}" for name in self.STATE_FILES]       # where JSON files are let in
        user_files += ["tests/fixtures/mydata/data/anything.json", "tests/fixtures/resume.html"]
        self.assertEqual(sorted(set(user_files) - set(self.ignored(user_files))), [])

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_the_readme_shows_only_what_is_in_the_repository(self):
        readme = (self.ROOT / "README.md").read_text("utf-8")
        named = set(re.findall(r'(?:src|srcset|href)="([^"#:]+)"|\]\(([^)#:]+)\)', readme))
        named = sorted(a or b for a, b in named)
        self.assertIn("docs/images/summary-dark.webp", named)
        self.assertEqual([name for name in named if not (self.ROOT / name).is_file()], [])
        self.assertEqual(self.ignored(named), [])
        pictures = sorted(p.relative_to(self.ROOT).as_posix() for p in (self.ROOT / "docs/images").iterdir()
                          if p.name != ".DS_Store")
        self.assertEqual([name for name in pictures if name not in named], [])      # none is left over

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_nothing_else_at_the_top_of_a_checkout_is_taken(self):
        """Whatever a person leaves next to the app (notes, exports, a CV, an archive of their data, private tools,
        the files of another program) stays out without anybody having thought of its name."""
        left_around = ["index.html", "server.py", "notes.txt", "TODO.md", "export.json", "applications.csv", "cv.rtf",
                       "letter.pages", "my data.zip", "backup.tar.gz", "data.sqlite", "screenshot.png",
                       "page.webarchive", "private/tool.py", "tools/migrate.py", "old/listlark/config.py", "CLAUDE.md",
                       ".mcp.json", ".netrc", "id_rsa", "key.pem", "token.txt", "nohup.out", "Makefile", "setup.cfg",
                       "README.txt", "LICENSE.md", "docs/notes.md", "listlark.py", "web.html", "tests.py",
                       "Listlark.app/Contents/Info.plist", "Listlark.command.bak", "Listlark copy.command", "run.sh",
                       "start.bat", "Listlark.ps1"]
        self.assertEqual(sorted(set(left_around) - set(self.ignored(left_around))), [])
        # What the repository is meant to hold besides the app is not caught by that
        expected = ["README.md", "README.de.md", "README.es.md", "LICENSE", "CONTRIBUTING.md", "SECURITY.md",
                    "AGENTS.md", "pyproject.toml", ".github/workflows/tests.yml", ".github/release.yml",
                    ".github/pull_request_template.md", "docs/images/summary-light.webp",
                    "docs/images/keyboard-dark.gif", "docs/images/logo.svg"]
        self.assertEqual(self.ignored(expected), [])
        # … and nothing else gets in under their names or in their folder
        near = ["README-private.md", "README_notes.md", "README.md.bak", ".github/private-notes.md",
                "AGENTS.local.md", "CONTRIBUTING.txt", ".github/other.json5",
                ".github/workflows/notes.txt", ".github/secrets.json", "docs/summary-light.webp",
                "docs/images/notes.md", "docs/images/screenshot.png", "docs/images/photo.jpg", "docs/images/cv.webp",
                "docs/images/mine/summary.webp", "docs/images/tracking-applications.svg"]
        self.assertEqual(sorted(set(near) - set(self.ignored(near))), [])

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_inside_the_app_only_its_kinds_of_file_are_taken(self):
        other_kinds = ["listlark/notes.txt", "listlark/data.json", "listlark/offers/dump.sqlite",
                       "listlark/offers/cv.pdf", "web/page.pdf", "web/saved.png", "web/data.json",
                       "web/saved.html", "web/js/page.html", "web/icons/photo.png", "web/icons/photo.svg",
                       "web/favicon.ico", "web/other.webmanifest",
                       "web/old/page.webarchive", "web/js/notes.txt", "web/js/i18n/es.json", "web/js/app.js.map",
                       "tests/output.txt", "tests/dump.sqlite",
                       "tests/fixtures/offers/real.txt", "tests/fixtures/photo.jpg", "tests/fixtures/alert.eml",
                       "tests/notes.md", "listlark/server/key.pem", "packaging/key.p12", "packaging/certificate.pfx",
                       "packaging/sign.py", "site/notes.html", "site/data.json", "site/photo.png",
                       "site/img/desktop.webp", "site/img/photo.png", "site/js/page.js", "packaging/dist/Listlark-macOS.dmg", "dist/Listlark-Windows.exe",
                       "build/downloads/python.tar.gz"]
        self.assertEqual(sorted(set(other_kinds) - set(self.ignored(other_kinds))), [])
        # The tests of the page's own code are JavaScript: taken in their folder, and nowhere else under tests/
        self.assertEqual(self.ignored(["tests/js/index.js", "tests/js/stats.test.js", "tests/js/more/deep.test.js",
                                       "web/js/main.js", "web/js/i18n/es.js", "web/js/views/summary.js",
                                       "web/app.webmanifest", "web/icons/icon-512.png",
                                       "web/icons/apple-touch-icon.png", "web/icons/favicon.svg",
                                       "web/icons/favicon.ico"]), [])
        near_them = ["tests/helper.js", "tests/fixtures/offers/script.js", "tests/js/notes.txt", "tests/js/data.json",
                     "tests/js/package.json", "tests/js/node_modules/x/index.mjs", "tests/js/output.log",
                     "tests/js/stats.test.js.bak", "tests/js/tracking-aplicaciones-v1.js", "listlark/tool.js"]
        self.assertEqual(sorted(set(near_them) - set(self.ignored(near_them))), [])
        # Copies made by hand, where their kind of file is let in but with the name of something of the user
        copies = [f"tests/fixtures/offers/{name}" for name in (
            "config copy.json", "config (1).json", "config.bak.json", "settings.json", "secrets (1).json",
            "my_secrets.json", "Secrets.json", "client_secret.json", "credentials.json", "passwords.json",
            "token.json", "apify_token.json", "offers (1).json", "offers copy.json", "replies copy.json",
            "tracking-applications-v1.json", "profile.json", "profile copy.json", "assessments_v2.json",
            "ai_usage (1).json", "export.json", "data-export-2031-03-04.json", "backup.json", "cv.html",
            "CV_Ana.html", "ana-cv.html", "page.html.bak", "page.html~", "._page.html", ".#page.html", "secrets.example.json",
            "config.example.json", "Ana Example CV.html", "cv 2031.html", "config.example.json 2")]
        copies += [f"tests/fixtures/offers/{Path(name).stem} copy.json" for name in self.STATE_FILES]
        copies += ["listlark/sync.py.orig", "listlark/sync.py.rej", "listlark/config.py.bak", "listlark/.#sync.py",
                   "listlark/sync 2.py", "web/js/main copy.js",
                   "secrets.example.json.bak", "web/config.example.json", "config.example.json.old"]
        self.assertEqual(sorted(set(copies) - set(self.ignored(copies))), [])

    def test_the_version_is_the_same_everywhere(self):
        """It is changed by hand in three files, and one is easily forgotten."""
        said = {name: re.search(pattern, (self.ROOT / name).read_text("utf-8")) for name, pattern in (
            ("config.example.json", r'"Listlark/([^ ]+) '), ("README.md", r"This is version (\d+\.\d+\.\d+)"))}
        self.assertEqual({name: found and found[1] for name, found in said.items()},
                         dict.fromkeys(said, listlark.__version__))

    def test_the_example_files_hold_invented_values_only(self):
        """They are in the repository on purpose, next to where the real ones would be put by mistake: whoever
        fills in a real token, name or address there instead of in the data folder is stopped by this test."""
        secrets = json.loads((self.ROOT / "secrets.example.json").read_text("utf-8"))
        self.assertEqual(secrets, {"apify_token": "apify_api_REPLACE_WITH_YOUR_TOKEN",
                                   "email": {"account": "your-alerts-mailbox@example.com",
                                             "password": "REPLACE_WITH_AN_APP_PASSWORD"}})
        example = json.loads((self.ROOT / "config.example.json").read_text("utf-8"))
        self.assertEqual(example["profile"], {
            "fields": [{"label": "Full name", "value": "Alex Example"},
                       {"label": "E-mail", "value": "alex@example.com"},
                       {"label": "Phone", "value": "+00 000 000 000"},
                       {"label": "Website", "value": "https://example.com/", "display": "example.com"}],
            "cv": {"file": "cv.pdf", "name": "Alex_Example_CV.pdf"}})
        self.assertEqual(example["search"]["excluded_companies"],
                         [{"name": "Example Aggregator", "reason": "Reposts jobs from other companies"}])
        self.assertEqual(example["search"]["role_synonyms"],
                         {"marketing manager": ["Head of Marketing", "Marketing Lead"]})
        self.assertEqual(example["ui"]["default_roles"], [])
        self.assertEqual(example["ui"]["default_phrases"], [])
        self.assertEqual(example["ui"]["default_job_sites"],
                         [{"name": "Example Jobs", "url": "https://jobs.example.com/"}])
        self.assertEqual(example["extensions"], [])
        # Only the page builds the place from the choices: some of them here would be told, and not used
        self.assertEqual([example["search"][name] for name in ("location", "location_choices", "location_custom_backup")],
                         [None, None, None])
        self.assertEqual((example["ui"]["location_summary"], example["ui"]["location_no_fit"]), ("", ""))
        self.assertEqual(example["setup"], {"completed_at": None, "autostart_offered": False})
        # The automatic sync is never switched on by copying the example, and pays nothing to Apify if it is
        self.assertEqual(example["schedule"], config.DEFAULTS["schedule"])
        self.assertIs(example["schedule"]["enabled"], False)
        self.assertEqual(example["schedule"]["sources"], "free")
        # Whatever else is changed in them has to be changed here as well, by someone who has looked at every value (all
        # but the version of Listlark, which has a test of its own and changes with every release)
        for name, known in (("config.example.json", "72a4533d6784084d602ca9d2288a667311f3fb1c8942f66456c662950d5f2a5b"),
                            ("secrets.example.json",
                             "125216e69a03f0a49935c166deb303b29baff755245b400554d6c6e8c119c9fd")):
            written = (self.ROOT / name).read_text("utf-8")
            content = json.loads(written.replace(f"Listlark/{listlark.__version__} ", "Listlark/VERSION "))
            canonical = json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")
            self.assertEqual(hashlib.sha256(canonical).hexdigest(), known, f"{name} has changed: check that every "
                             "value in it is an invented one, and then put its new fingerprint in this test")
        # Every address in them is an invented one
        text = json.dumps([secrets, example])
        self.assertEqual(sorted(set(re.findall(r"[\w.+-]+@[\w.-]+", text))),
                         ["alex@example.com", "your-alerts-mailbox@example.com"])

    def test_what_the_package_says_about_itself_is_true(self):
        said = " ".join(listlark.__doc__.split())
        self.assertNotIn("unless you switch on a job source", said)       # one is on from the start
        self.assertIn("nothing is sent anywhere until you ask for it", said)
        self.assertIn("The public job boards of companies are the only source switched on from the start", said)
        on = [name for name in sources.NAMES if config.DEFAULTS["sources"][name]["enabled"]]
        self.assertEqual(on, ["boards"])
        self.assertEqual(sources.active(), ["boards"])
        self.assertIs(config.DEFAULTS["scoring"]["enabled"], False)
        self.assertIs(config.DEFAULTS["reader"]["auto_logo_recovery"], False)


class ErrorsTest(unittest.TestCase):
    def test_errors_carry_codes_not_sentences(self):
        e = ReadError("blocked", status=403)
        self.assertEqual((e.code, e.params), ("blocked", {"status": 403}))
        self.assertEqual(e.as_dict(), {"code": "blocked", "params": {"status": 403}})
        self.assertIsInstance(OfferClosed(), ReadError)
        self.assertEqual(OfferClosed().code, "offer_closed")
        self.assertIsInstance(e, ListlarkError)

    def test_apify_and_ai_errors_say_when_to_stop(self):
        self.assertTrue(ApifyError("apify_token_invalid").key_problem)
        self.assertTrue(ApifyError("apify_no_credit", detail="x").stops_everything)
        self.assertFalse(ApifyError("apify_unreachable").stops_everything)
        self.assertTrue(AIError("limit", "ai_limit", detail="x").stops_batch)
        self.assertFalse(AIError("other", "ai_timeout").stops_batch)


if __name__ == "__main__":
    unittest.main()
