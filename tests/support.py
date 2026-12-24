"""Helpers shared by the tests."""

import json
import logging
import shutil
import tempfile
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from listlark import config, paths

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# A made-up location profile for the tests: someone who works from Portugal, on site only in Lisbon or Porto.
# The patterns are regular expressions matched against lower-case text without accents.
SAMPLE_LOCATION = {
    "home_code": "PT",
    "home_label": "Portugal",
    "home_token": "portugal",
    "target_cities": r"\b(?:lisbon|lisboa|porto)\b",
    "home": r"\b(?:portugal|lisbon|lisboa|porto|braga|coimbra|faro)\b",
    "home_name": r"(?:portugal)",
    "remote_in_home": r"\bremote (?:in|from) (?:portugal|braga|coimbra|faro)\b",
    "region": r"\b(?:europe|europa|european|eu|eea|emea|wet|west|schengen)\b",
    "region_partial": r"\b(?:eastern|central|northern)\W{1,3}europe\b|\bcee\b",
    "world": r"\b(?:world ?wide|global|globally|anywhere|everywhere|international)\b",
    "remote": r"\bremot\w*|\bhome ?office\b|\banywhere\b|\beverywhere\b",
    "filler": r"\b(?:remot\w*|hybrid\w*|on-?site|offices?|home|work|working|only|first|friendly|fully|full|time|based"
              r"|within|in|the|of|and|or|from|to|with|for|any|all|locations?|hq|flexible|countries|country|regions?)\b",
    "other_places_in_title": r"\b(?:latam|usa|united states|canada|uk|united kingdom|germany|france|india|apac|asia)\b",
    "region_countries": r"\b(?:germany|de|france|fr|spain|es|italy|it|netherlands|nl|ireland|ie)\b",
    "here": r"(?:portugal|lisbon|porto|europe|emea|the eu|european time ?zones?|wet)",
    "there": r"(?:the )?(?:u\.?s\.?a?\b|united states|uk\b|united kingdom|canada|latam|india|germany|france)",
    "utc_window": [-1, 1],
    "labels": {"home": "Portugal", "region": "Europa", "cities_neg": "Lisboa ni Oporto"},
}


class DataDirCase(unittest.TestCase):
    """Every test gets an empty data folder, and settings read from it. The place where the system keeps the user's
    background services is a throw-away one too (nothing is there unless a test puts it): whether Listlark is installed
    as a service on the computer running the tests must never change what they see."""

    def setUp(self):
        self.data_dir = Path(tempfile.mkdtemp(prefix="listlark-test-"))
        paths.set_data_dir(self.data_dir)
        config.reset_cache()
        self.addCleanup(self._clean_up)
        agents = self.data_dir / "LaunchAgents-of-the-test"
        for replaced in (mock.patch("listlark.service_macos.plist_file", return_value=agents / "local.listlark.plist"),
                         mock.patch("listlark.service_linux.unit_file", return_value=agents / "listlark.service"),
                         mock.patch("listlark.service_windows._entry", return_value=None)):
            replaced.start()
            self.addCleanup(replaced.stop)

    def _clean_up(self):
        paths.set_data_dir(None)
        config.reset_cache()
        shutil.rmtree(self.data_dir, ignore_errors=True)

    def configure(self, **changes):
        """Change settings for this test: self.configure(search={"max_age_hours": 24})."""
        config.update(changes)


def error(code, **params):
    """What the server answers when something goes wrong: a code and its details."""
    return {"error": {"code": code, "params": params}}


def quiet_log(testcase):
    """Keep the app's log out of the test output; the tests that look at the log use assertLogs."""
    root = logging.getLogger("listlark")
    testcase.addCleanup(root.setLevel, root.level)
    root.setLevel(logging.CRITICAL + 1)


def unreadable(testcase, name):
    """From now on, the file called `name` is there and cannot be read, as one that belongs to another account.
    Returns what makes it readable again (the end of the test does too)."""
    read_bytes = Path.read_bytes

    def refuse(path):
        if path.name == name and path.exists():
            raise PermissionError(13, "Permission denied")
        return read_bytes(path)

    patchers = mock.patch.object(Path, "read_bytes", refuse), mock.patch("listlark.jsonstore.PAUSES", (0,))
    for patcher in patchers:
        patcher.start()
        testcase.addCleanup(patcher.stop)
    return lambda: [patcher.stop() for patcher in patchers]


def symlink(testcase, target, link, **options):
    """Make `link` lead to `target`. Skips the test where the system does not let its user (Windows, as it comes)."""
    try:
        Path(link).symlink_to(target, **options)
    except (OSError, NotImplementedError):
        testcase.skipTest("this system cannot create links")


@contextmanager
def at_once(testcase, what=None, seconds=10):
    """What is done inside takes next to nothing, where a text made to be slow would need minutes. What counts is the
    work of this program, not the time that goes by: the computer may be busy with something else."""
    started = time.process_time()
    yield
    testcase.assertLess(time.process_time() - started, seconds, what)


def freeze_time(testcase, moment):
    """Make `listlark.timeutil.now()` return `moment` (a datetime with a time zone) for the rest of the test."""
    patcher = mock.patch("listlark.timeutil.now", return_value=moment)
    patcher.start()
    testcase.addCleanup(patcher.stop)
    return moment


def at(year, month, day, hour=12, minute=0, tz_hours=1):
    return datetime(year, month, day, hour, minute, tzinfo=timezone(timedelta(hours=tz_hours)))


def fixture_text(name):
    return (FIXTURES / name).read_text("utf-8")


def fixture_json(name):
    return json.loads(fixture_text(name))


def make_docx(*paragraphs, document_xml=None):
    """A tiny Word document with these paragraphs (each a text, or a list of runs: texts, "\\t" for a tab and "\\n"
    for a line break), as bytes. `document_xml` replaces its main part as it is."""
    import io
    import zipfile
    from xml.sax.saxutils import escape

    def run(piece):
        return {"\t": "<w:r><w:tab/></w:r>", "\n": "<w:r><w:br/></w:r>"}.get(
            piece, f"<w:r><w:t xml:space=\"preserve\">{escape(piece)}</w:t></w:r>")

    body = "".join("<w:p>" + "".join(run(piece) for piece in ([p] if isinstance(p, str) else p)) + "</w:p>"
                   for p in paragraphs)
    xml = document_xml if document_xml is not None else (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        archive.writestr("word/document.xml", xml)
    return out.getvalue()
