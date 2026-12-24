import hashlib
import os
import stat
import unittest
from datetime import timedelta
from unittest import mock

from listlark import jsonstore, paths, store
from listlark.errors import ListlarkError

from .support import DataDirCase, at, freeze_time, unreadable

KEY = "tracking-aplicaciones-v1"
START = at(2031, 3, 4, 12, 0)           # 11:00 UTC


def version(text):
    """The version a saved text must have: the first 16 hex digits of the SHA-256 of its bytes."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class StoreCase(DataDirCase):
    def setUp(self):
        super().setUp()
        self.clock = START
        self.set_clock(START)

    def set_clock(self, moment):
        self.clock = freeze_time(self, moment)

    def wait(self, **how_long):
        self.set_clock(self.clock + timedelta(**how_long))

    def copies(self, key=KEY):
        folder = paths.backups_dir() / "store" / key
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []

    def copy_text(self, name, key=KEY):
        return (paths.backups_dir() / "store" / key / name).read_bytes().decode("utf-8")


class SavingTest(StoreCase):
    def test_nothing_saved_yet(self):
        self.assertEqual(store.snapshot()[0], {})

    def test_put_and_read_back(self):
        self.assertEqual(store.put(KEY, '[{"empresa": "Acme"}]'), version('[{"empresa": "Acme"}]'))
        self.assertEqual(store.put("tracking-roles-objetivo-v1", '["Nurse"]'), version('["Nurse"]'))
        self.assertEqual(store.snapshot()[0], {KEY: '[{"empresa": "Acme"}]', "tracking-roles-objetivo-v1": '["Nurse"]'})

    def test_one_file_per_key_in_the_store_folder(self):
        store.put(KEY, "x")
        self.assertEqual([p.name for p in paths.store_dir().iterdir()], [KEY + ".txt"])

    def test_the_text_comes_back_exactly_as_it_was(self):
        texts = ("", " ", "line 1\r\nline 2\n\rend\n", "ÑANDÚ – 95–135k € \U0001f600\u2028\u2029\x00\t",
                 '{"a": "\\u00e1"}')
        for text in texts:
            store.put(KEY, text)
            self.assertEqual(store.snapshot()[0][KEY], text)

    def test_the_same_value_again_changes_nothing(self):
        store.put(KEY, "one")
        file = paths.store_dir() / (KEY + ".txt")
        before = file.stat().st_mtime_ns
        self.wait(hours=1)
        with mock.patch.object(jsonstore, "write_bytes") as write:
            self.assertEqual(store.put(KEY, "one"), version("one"))
        write.assert_not_called()
        self.assertEqual(file.stat().st_mtime_ns, before)
        self.assertEqual(self.copies(), [])

    def test_delete(self):
        store.put(KEY, "one")
        store.put("tracking-frases-v1", "two")
        self.assertIs(store.delete(KEY), True)
        self.assertEqual(store.snapshot()[0], {"tracking-frases-v1": "two"})
        self.assertIs(store.delete(KEY), False)
        self.assertIs(store.delete("tracking-never-saved"), False)

    @unittest.skipIf(os.name == "nt", "file modes are not enforced on Windows")
    def test_only_the_user_can_read_what_is_saved(self):
        store.put(KEY, "one")
        self.wait(minutes=1)
        store.put(KEY, "two")
        saved = paths.store_dir() / (KEY + ".txt")
        copy = paths.backups_dir() / "store" / KEY / self.copies()[0]
        for path in (saved, copy):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path.name)
        for folder in (paths.store_dir(), copy.parent, paths.backups_dir()):
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700, folder.name)

    def test_no_temporary_files_are_left(self):
        store.put(KEY, "one")
        self.wait(minutes=1)
        store.put(KEY, "two")
        store.delete(KEY)
        self.assertEqual(list(paths.store_dir().iterdir()), [])

    def test_the_file_is_put_in_place_the_way_every_file_of_the_app_is(self):
        """`jsonstore.replace` knows what to do when the file is open elsewhere (Windows)."""
        store.put(KEY, "one")
        with mock.patch.object(jsonstore, "replace", wraps=jsonstore.replace) as replace:
            store.put(KEY, "two")
        (tmp, target), _ = replace.call_args
        self.assertEqual(str(target), str(paths.store_dir() / (KEY + ".txt")))
        self.assertTrue(str(tmp).endswith(".tmp"))
        self.assertEqual(store.snapshot()[0], {KEY: "two"})

    def test_a_write_that_fails_changes_nothing_and_leaves_nothing_behind(self):
        store.put(KEY, "one")
        with mock.patch.object(jsonstore, "replace", side_effect=PermissionError("in use")) as replace:
            with self.assertRaises(PermissionError):
                store.put(KEY, "two")
        tmp = replace.call_args.args[0]
        os.unlink(tmp)          # `jsonstore.replace` itself removes it when it gives up; this stand-in does not
        self.assertEqual(store.get(KEY), ("one", version("one")))
        with mock.patch("os.open", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                store.put(KEY, "three")
        self.assertEqual([p.name for p in paths.store_dir().iterdir()], [KEY + ".txt"])
        self.assertEqual(store.get(KEY), ("one", version("one")))

    def test_half_a_character_is_saved_as_the_replacement_character(self):
        store.put(KEY, "cut \ud83d here")
        self.assertEqual(store.snapshot()[0][KEY], "cut \ufffd here")
        store.put(KEY, "whole \ud83d\ude00 one")       # the two halves, as some decoders leave them
        self.assertEqual(store.snapshot()[0][KEY], "whole \U0001f600 one")
        store.snapshot()[0][KEY].encode("utf-8")

    def test_other_files_in_the_folder_are_not_values(self):
        store.put(KEY, "one")
        folder = paths.store_dir()
        (folder / "notes.txt").write_text("x", "utf-8")
        (folder / "tracking-UPPER.txt").write_text("x", "utf-8")
        (folder / (KEY + ".txt.123.456.tmp")).write_text("x", "utf-8")
        (folder / "tracking-other.json").write_text("x", "utf-8")
        (folder / "tracking-folder.txt").mkdir()
        self.assertEqual(store.snapshot()[0], {KEY: "one"})


class VersionsTest(StoreCase):
    """Every saved value has a version, and a change says which version it was made on."""

    def conflict(self, key, text, base):
        with self.assertRaises(store.Conflict) as raised:
            store.put(key, text, base)
        return raised.exception

    def test_version_of(self):
        self.assertEqual(store.version_of(None), "")
        self.assertEqual(store.version_of(b""), "e3b0c44298fc1c14")
        self.assertEqual(store.version_of(b"abc"), "ba7816bf8f01cfea")
        self.assertEqual(store.version_of("ñ".encode("utf-8")), version("ñ"))
        self.assertRegex(store.version_of(b"x" * 100000), r"^[0-9a-f]{16}$")

    def test_versions_of_what_is_saved(self):
        self.assertEqual(store.versions(), {})
        store.put(KEY, "one")
        store.put("tracking-frases-v1", "")
        self.assertEqual(store.versions(), {KEY: version("one"), "tracking-frases-v1": version("")})
        store.put(KEY, "two")
        store.delete("tracking-frases-v1")
        self.assertEqual(store.versions(), {KEY: version("two")})

    def test_get(self):
        self.assertEqual(store.get(KEY), (None, ""))
        store.put(KEY, "señal")
        self.assertEqual(store.get(KEY), ("señal", version("señal")))
        store.put(KEY, "")
        self.assertEqual(store.get(KEY), ("", version("")))
        store.delete(KEY)
        self.assertEqual(store.get(KEY), (None, ""))
        for key in ("", "other", "tracking-A", "../tracking-a", None, 7):
            with self.assertRaises(ListlarkError) as raised:
                store.get(key)
            self.assertEqual(raised.exception.code, "bad_request", key)

    def test_snapshot_gives_texts_and_versions_of_the_same_moment(self):
        store.put(KEY, "one")
        store.put("tracking-frases-v1", "two")
        saved, versions, unread = store.snapshot()
        self.assertEqual((saved, unread), ({KEY: "one", "tracking-frases-v1": "two"}, []))
        self.assertEqual(versions, store.versions())
        self.assertEqual({key: version(text) for key, text in saved.items()}, versions)

    def test_what_cannot_be_read_is_never_written_over(self):
        store.put(KEY, "years of applications")
        store.put("tracking-frases-v1", "two")
        readable_again = unreadable(self, KEY + ".txt")
        saved, versions, unread = store.snapshot()
        self.assertEqual((saved, list(versions)), ({"tracking-frases-v1": "two"}, ["tracking-frases-v1"]))
        self.assertEqual([e.as_dict() for e in unread],
                         [{"code": "file_unreadable", "params": {"file": KEY + ".txt"}}])
        for action in (store.versions, lambda: store.get(KEY), lambda: store.put(KEY, "[]"),
                       lambda: store.put(KEY, "[]", ""), lambda: store.delete(KEY)):
            with self.assertRaises(ListlarkError) as raised:
                action()
            self.assertEqual(raised.exception.code, "file_unreadable")
        readable_again()
        self.assertEqual(store.get(KEY)[0], "years of applications")

    def test_a_change_made_on_what_is_saved_goes_in(self):
        first = store.put(KEY, "one", "")                   # "": the page knew there was nothing
        self.assertEqual(first, version("one"))
        second = store.put(KEY, "two", first)
        self.assertEqual((second, store.get(KEY)), (version("two"), ("two", version("two"))))

    def test_a_change_made_on_something_else_is_refused(self):
        """Another window saved in between: its value stays, and the answer says what it is."""
        seen = store.put(KEY, '["Acme"]')
        store.put(KEY, '["Acme", "Globex"]', seen)          # the other window
        self.wait(minutes=30)
        copies = self.copies()
        error = self.conflict(KEY, '["Acme: interview"]', seen)
        self.assertIsInstance(error, ListlarkError)
        self.assertEqual((error.code, error.params), ("store_conflict", {}))
        self.assertEqual((error.value, error.version), ('["Acme", "Globex"]', version('["Acme", "Globex"]')))
        self.assertEqual(store.get(KEY)[0], '["Acme", "Globex"]')
        self.assertEqual(self.copies(), copies, "nothing was replaced, so nothing was copied")

    def test_a_base_of_nothing_when_there_is_something_and_the_other_way_round(self):
        store.put(KEY, "one")
        error = self.conflict(KEY, "mine", "")
        self.assertEqual((error.value, error.version), ("one", version("one")))
        error = self.conflict("tracking-frases-v1", "mine", version("gone"))      # deleted meanwhile
        self.assertEqual((error.value, error.version), (None, ""))
        self.assertEqual(store.snapshot()[0], {KEY: "one"})

    def test_saving_what_is_already_there_is_fine_whatever_the_base(self):
        """Two tabs that saved the same thing, or an answer that got lost: nothing to refuse, nothing to write."""
        current = store.put(KEY, "one")
        for base in (None, current, "", "0123456789abcdef", version("other")):
            with mock.patch.object(jsonstore, "write_bytes") as write:
                self.assertEqual(store.put(KEY, "one", base), current, base)
            write.assert_not_called()
        self.assertEqual(self.copies(), [])

    def test_without_a_base_the_value_is_saved_whatever_is_there(self):
        store.put(KEY, "one")
        self.assertEqual(store.put(KEY, "two"), version("two"))
        self.assertEqual(store.put(KEY, "three", None), version("three"))
        self.assertEqual(store.get(KEY)[0], "three")

    def test_the_version_is_of_what_is_written(self):
        """Half a character is written as the replacement character: the version is the one of that text."""
        got = store.put(KEY, "cut \ud83d here")
        self.assertEqual(got, version("cut \ufffd here"))
        self.assertEqual(store.get(KEY), ("cut \ufffd here", got))
        self.assertEqual(store.put(KEY, "cut \ud83d here", "stale"), got, "the same value again, as the page holds it")

    def test_a_file_that_is_not_text_still_has_a_version_and_can_be_replaced(self):
        file = paths.ensure_private_dir(paths.store_dir()) / (KEY + ".txt")
        file.write_bytes(b"caf\xe9 \xff")
        text, current = store.get(KEY)
        self.assertEqual((text, current), ("caf\ufffd \ufffd", store.version_of(b"caf\xe9 \xff")))
        self.assertEqual(store.versions(), {KEY: current})
        self.assertEqual(store.put(KEY, "café", current), version("café"))

    def test_a_base_has_to_be_a_version(self):
        for base in (7, True, ["x"], {"v": 1}, b"abc"):
            with self.assertRaises(ListlarkError) as raised:
                store.put(KEY, "one", base)
            self.assertEqual(raised.exception.code, "bad_request", base)
            self.assertNotIsInstance(raised.exception, store.Conflict)
        self.assertEqual(store.snapshot()[0], {})

    def test_deleting_takes_no_base(self):
        store.put(KEY, "one")
        self.assertIs(store.delete(KEY), True)
        self.assertEqual(store.versions(), {})


class LimitsTest(StoreCase):
    def refused(self, call, *args):
        with self.assertRaises(ListlarkError) as raised:
            call(*args)
        self.assertEqual(raised.exception.code, "bad_request")

    def test_keys(self):
        for key in ("tracking-a", "tracking-0", "tracking-" + "a" * 80, "tracking-aplicaciones-v1", "tracking---"):
            store.put(key, "x")
        bad = ["", "tracking-", "tracking", "other-key", "tracking-A", "tracking-a_b", "tracking-a.b", "tracking-a/b",
               "tracking-../x", "../tracking-a", "tracking-a\n", " tracking-a", "tracking-" + "a" * 81, "tracking-ñ",
               "Tracking-a", None, 7, b"tracking-a", ["tracking-a"]]
        for key in bad:
            self.refused(store.put, key, "x")
            self.refused(store.delete, key)
        self.assertEqual(len(store.snapshot()[0]), 5)
        self.assertEqual(len(list(paths.store_dir().iterdir())), 5)

    def test_only_text(self):
        for value in (None, 7, b"bytes", ["a"], {"a": 1}):
            self.refused(store.put, KEY, value)
        self.assertEqual(store.snapshot()[0], {})

    def test_size(self):
        self.assertEqual(store.MAX_BYTES, 5 * 1024 * 1024)
        store.put(KEY, "a" * store.MAX_BYTES)
        self.refused(store.put, KEY, "a" * (store.MAX_BYTES + 1))
        self.refused(store.put, KEY, "ñ" * (store.MAX_BYTES // 2 + 1))     # counted as it is written: two bytes each
        self.assertEqual(len(store.snapshot()[0][KEY]), store.MAX_BYTES)


class CopiesTest(StoreCase):
    def test_the_first_value_has_nothing_to_copy(self):
        store.put(KEY, "one")
        self.assertEqual(self.copies(), [])

    def test_the_old_value_is_copied_before_it_is_replaced(self):
        store.put(KEY, "first value")
        self.wait(minutes=3)
        store.put(KEY, "second value")
        self.assertEqual(self.copies(), ["20310304T110300Z.txt"])
        self.assertEqual(self.copy_text("20310304T110300Z.txt"), "first value")
        self.assertEqual(store.snapshot()[0][KEY], "second value")

    def test_at_most_one_copy_every_ten_minutes(self):
        store.put(KEY, "value 0")
        for minute in range(1, 10):                 # 11:01 … 11:09: the first change is copied, the others are not
            self.wait(minutes=1)
            store.put(KEY, f"value {minute}")
        self.assertEqual(self.copies(), ["20310304T110100Z.txt"])
        self.assertEqual(self.copy_text("20310304T110100Z.txt"), "value 0")
        self.wait(minutes=1, seconds=59)            # 11:10:59, not yet ten minutes after the copy
        store.put(KEY, "value a")
        self.assertEqual(len(self.copies()), 1)
        self.wait(seconds=1)                        # 11:11:00
        store.put(KEY, "value b")
        self.assertEqual(self.copies(), ["20310304T110100Z.txt", "20310304T111100Z.txt"])
        self.assertEqual(self.copy_text("20310304T111100Z.txt"), "value a")

    def test_a_value_that_shrinks_to_under_half_is_always_copied(self):
        store.put(KEY, "a" * 100)
        self.wait(seconds=5)
        store.put(KEY, "b" * 100)                   # copied: the first change
        self.wait(seconds=5)
        store.put(KEY, "c" * 50)                    # exactly half: not a loss, and too soon
        self.assertEqual(self.copies(), ["20310304T110005Z.txt"])
        self.wait(seconds=5)
        store.put(KEY, "d" * 24)                    # under half of 50
        self.assertEqual(self.copies(), ["20310304T110005Z.txt", "20310304T110015Z.txt"])
        self.assertEqual(self.copy_text("20310304T110015Z.txt"), "c" * 50)
        self.wait(seconds=5)
        store.put(KEY, "")                          # emptied
        self.assertEqual(self.copy_text("20310304T110020Z.txt"), "d" * 24)
        self.wait(seconds=5)
        store.put(KEY, "back")                      # an empty value is not worth a copy
        self.assertEqual(len(self.copies()), 3)

    def test_size_is_counted_as_it_is_written(self):
        store.put(KEY, "x" * 30)
        self.wait(seconds=1)
        store.put(KEY, "y" * 30)                    # copied: the first change
        self.wait(seconds=1)
        store.put(KEY, "ñ" * 8)                     # 16 bytes: under half the letters, but not under half the size
        self.assertEqual(len(self.copies()), 1)
        self.wait(seconds=1)
        store.put(KEY, "ñ" * 15)                    # 30 bytes
        self.wait(seconds=1)
        store.put(KEY, "x" * 14)                    # 14 bytes: under half the size, though nearly as many letters
        self.assertEqual(len(self.copies()), 2)

    def test_two_losses_in_the_same_second_keep_the_older_value(self):
        store.put(KEY, "a" * 100)
        store.put(KEY, "b" * 40)
        store.put(KEY, "c" * 10)
        self.assertEqual(self.copies(), ["20310304T110000Z.txt"])
        self.assertEqual(self.copy_text("20310304T110000Z.txt"), "a" * 100)

    def test_deleting_copies_the_value_first(self):
        store.put(KEY, "first")
        self.wait(seconds=30)
        store.put(KEY, "second")
        self.wait(seconds=30)
        store.delete(KEY)
        self.assertEqual(self.copies(), ["20310304T110030Z.txt", "20310304T110100Z.txt"])
        self.assertEqual(self.copy_text("20310304T110100Z.txt"), "second")

    def test_what_can_be_asked_for_again_is_never_copied(self):
        for key in ("tracking-cache-anything-v2", "tracking-cache-"):
            store.put(key, "a" * 1000)
            self.wait(hours=1)
            store.put(key, "b")
            self.wait(hours=1)
            store.delete(key)
            self.assertEqual(self.copies(key), [])
        self.assertFalse((paths.backups_dir() / "store").exists())
        store.put("tracking-ofertas-visitadas-v1", "a" * 1000)      # not a cache: only the prefix counts
        self.wait(hours=1)
        store.put("tracking-ofertas-visitadas-v1", "b")
        self.assertEqual(len(self.copies("tracking-ofertas-visitadas-v1")), 1)

    def test_each_key_has_its_own_copies(self):
        store.put(KEY, "one")
        store.put("tracking-frases-v1", "uno")
        self.wait(minutes=1)
        store.put(KEY, "two")
        store.put("tracking-frases-v1", "dos")
        self.assertEqual(self.copy_text(self.copies()[0]), "one")
        self.assertEqual(self.copy_text(self.copies("tracking-frases-v1")[0], "tracking-frases-v1"), "uno")

    def test_only_the_newest_sixty_are_kept(self):
        store.put(KEY, "value 0")
        for n in range(1, 66):
            self.wait(minutes=10)
            store.put(KEY, f"value {n}")
        copies = self.copies()
        self.assertEqual(len(copies), 60)
        self.assertEqual(self.copy_text(copies[0]), "value 5")
        self.assertEqual(self.copy_text(copies[-1]), "value 64")
        self.assertEqual(copies, sorted(copies))

    def test_other_files_among_the_copies_are_left_alone(self):
        store.put(KEY, "one")
        self.wait(minutes=1)
        store.put(KEY, "two")
        folder = paths.backups_dir() / "store" / KEY
        (folder / "keep-me.txt").write_text("mine", "utf-8")
        self.wait(minutes=30)
        store.put(KEY, "three")
        self.assertEqual(len(self.copies()), 3)
        self.assertEqual((folder / "keep-me.txt").read_text("utf-8"), "mine")

    def test_a_clock_that_went_back_does_not_stop_the_copies(self):
        store.put(KEY, "one")
        self.wait(minutes=1)
        store.put(KEY, "two")
        self.set_clock(START - timedelta(days=2))
        store.put(KEY, "three")
        self.assertEqual(len(self.copies()), 2)

    def test_the_time_of_a_copy_is_utc_whatever_the_local_zone(self):
        store.put(KEY, "one")
        self.set_clock(at(2031, 3, 5, 0, 30, tz_hours=9))       # 15:30 UTC of the day before
        store.put(KEY, "two")
        self.assertEqual(self.copies(), ["20310304T153000Z.txt"])
