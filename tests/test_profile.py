"""The CV, the profile the AI writes from it, and the searches it proposes. The AI engine is a stand-in that answers
what each test scripted; the PDF library, when a test needs it, is a fake module. Every person here is invented.
"""

import json
import logging
import os
import stat
import sys
import types
import zipfile
from unittest import mock

from listlark import config, paths, store
from listlark.ai import cost, engine
from listlark.errors import AIError, ListlarkError
from listlark.profile import curriculum, profile, searches

from .support import DataDirCase, at, freeze_time, make_docx

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PROFILE = {"headline": "Paediatric nurse", "summary": "Eight years on hospital wards.",
           "experience": [{"role": "Staff nurse", "organisation": "Example Hospital", "period": "2017–2025",
                           "summary": "Paediatric ward"}],
           "skills": ["Triage", "Neonatal care"], "sectors": ["Health care"],
           "languages": [{"language": "Portuguese", "level": "native"}], "seniority": "senior", "years_experience": 8,
           "wants": ["Coordinating a team"], "avoids": ["Night shifts"], "locations": ["Lisbon"]}


class FakeAI(engine.Engine):
    """An engine that answers what the test queued, and notes every question."""
    kind = "claude_code"
    MODELS = ("opus",)

    def __init__(self, *answers, reads_pdf=False, billing=engine.SUBSCRIPTION):
        super().__init__()
        self.answers, self.questions = list(answers), []
        self._caps = engine.Capabilities(web_search=True, reads_pdf=reads_pdf, billing=billing)

    def capabilities(self):
        return self._caps

    def ask(self, question):
        self.questions.append(question)
        found = self.answers.pop(0)
        if isinstance(found, BaseException):
            raise found
        return engine.Answer(data=engine.checked(found, question, self.kind),
                             usage=engine.Usage(input_tokens=500, output_tokens=200, requests=1, reported=True),
                             model="opus")


class ProfileCase(DataDirCase):
    def setUp(self):
        super().setUp()
        freeze_time(self, at(2026, 12, 20, 10))
        logger = logging.getLogger("listlark")
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.CRITICAL + 1)

    def fake_pypdf(self, pages=("Ana Example", "Registered nurse"), encrypted=False, fails=False):
        module = types.ModuleType("pypdf")

        class Reader:
            def __init__(self, stream):
                if fails:
                    raise ValueError("damaged")
                self.is_encrypted = encrypted
                self.pages = [types.SimpleNamespace(extract_text=lambda text=text: text) for text in pages]

            def decrypt(self, password):
                return 0

        module.PdfReader = Reader
        patcher = mock.patch.dict(sys.modules, {"pypdf": module})
        patcher.start()
        self.addCleanup(patcher.stop)


class CurriculumTest(ProfileCase):
    def test_the_text_of_a_word_document(self):
        data = make_docx("Ana Example", ["Nurse", "\t", "Lisbon"], ["Line one", "\n", "Line two"], "",
                         "Skills:   triage,  neonatal care")
        self.assertEqual(curriculum.docx_text(data),
                         "Ana Example\nNurse Lisbon\nLine one\nLine two\n\nSkills: triage, neonatal care")

    def test_nested_paragraphs_are_read_once(self):
        xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
               '<w:p><w:r><w:t>Outer</w:t></w:r><w:r><w:txbxContent><w:p><w:r><w:t>Inner</w:t></w:r></w:p>'
               '</w:txbxContent></w:r></w:p></w:body></w:document>')
        self.assertEqual(curriculum.docx_text(make_docx(document_xml=xml)), "OuterInner")

    def test_word_documents_that_are_not_read(self):
        entities = ('<?xml version="1.0"?><!DOCTYPE w [<!ENTITY a "aaaaaaaaaa">]>'
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">&a;</w:document>')
        for data in (b"PK\x03\x04 not really a zip", make_docx(document_xml=entities), make_docx(document_xml="<w:")):
            with self.assertRaises(ListlarkError) as raised:
                curriculum.docx_text(data)
            self.assertEqual(raised.exception.as_dict(), {"code": "cv_unreadable", "params": {"kind": "docx"}})
        empty = self.data_dir / "empty.zip"
        with zipfile.ZipFile(empty, "w") as archive:
            archive.writestr("other.xml", "<x/>")
        with self.assertRaises(ListlarkError):
            curriculum.docx_text(empty.read_bytes())
        with mock.patch("listlark.profile.curriculum.MAX_XML", 10), self.assertRaises(ListlarkError):
            curriculum.docx_text(make_docx("A text longer than ten bytes once uncompressed"))

    def test_a_pdf_without_the_library_has_no_text_here(self):
        with mock.patch.dict(sys.modules, {"pypdf": None}):
            self.assertIsNone(curriculum.pdf_text(b"%PDF-1.4"))
            described = curriculum.save(b"%PDF-1.4 invented", "application/pdf", "Ana CV.pdf")
        self.assertEqual((described["kind"], described["text"], described["reading"]),
                         ("pdf", {"available": False, "chars": 0, "method": None}, "paste"))
        self.assertEqual(curriculum.describe(reads_pdf=True)["reading"], "engine")
        self.assertEqual(curriculum.document(), {"data": b"%PDF-1.4 invented", "media_type": "application/pdf",
                                                 "filename": "cv.pdf"})

    def test_a_pdf_with_the_library(self):
        self.fake_pypdf()
        described = curriculum.save(b"%PDF-1.4 invented", "application/pdf", "Ana CV.pdf")
        self.assertEqual((described["text"], described["reading"]),
                         ({"available": True, "chars": 28, "method": "pypdf"}, "text"))
        self.assertEqual(curriculum.text(), "Ana Example\nRegistered nurse")

    def test_a_pdf_the_library_cannot_read(self):
        for how in ({"encrypted": True}, {"fails": True}):
            self.fake_pypdf(**how)
            with self.assertRaises(ListlarkError) as raised:
                curriculum.save(b"%PDF-1.4 invented", "application/pdf")
            self.assertEqual(raised.exception.as_dict(), {"code": "cv_unreadable", "params": {"kind": "pdf"}})
        self.fake_pypdf(pages=("", "  "))
        self.assertEqual(curriculum.save(b"%PDF-1.4 scan", "application/pdf")["reading"], "paste",
                         "a scan: no text to take out")

    def test_plain_text_in_utf8_or_windows_encoding(self):
        self.assertEqual(curriculum.plain_text("\ufeffJosé Example".encode("utf-8")), "José Example")
        self.assertEqual(curriculum.plain_text("José Example".encode("cp1252")), "José Example")

    def test_what_is_sent_must_be_what_it_says(self):
        for kind, data in (("application/pdf", b"not a pdf"), (DOCX, b"%PDF-1.4"), ("image/png", b"\x89PNG"),
                           ("text/plain", b"\x00\x01binary"), ("", b"text")):
            with self.assertRaises(ListlarkError) as raised:
                curriculum.save(data, kind)
            self.assertEqual(raised.exception.code, "cv_type_unsupported", kind)
        self.assertEqual(curriculum.kind_of("application/pdf; charset=binary", b"%PDF-1.7"), "pdf")
        with self.assertRaises(ListlarkError) as raised:
            curriculum.save(b"", "text/plain")
        self.assertEqual(raised.exception.code, "cv_empty")
        with self.assertRaises(ListlarkError) as raised:
            curriculum.save(b"   \n ", "text/plain")
        self.assertEqual(raised.exception.code, "cv_empty")
        with mock.patch("listlark.profile.curriculum.MAX_BYTES", 10), self.assertRaises(ListlarkError) as raised:
            curriculum.save(b"x" * 11, "text/plain")
        self.assertEqual(raised.exception.as_dict(), {"code": "file_too_large", "params": {"max_bytes": 10}})
        self.assertIsNone(curriculum.describe())

    def test_a_new_cv_takes_the_place_of_the_old_one(self):
        curriculum.save(make_docx("Ana Example, nurse"), DOCX, "Ana/CV.docx")
        self.assertEqual(config.get("profile.cv")["file"], "cv.docx")
        with mock.patch.dict(sys.modules, {"pypdf": None}):
            curriculum.save(b"%PDF-1.4 invented", "application/pdf", "Ana CV.pdf")
        self.assertEqual(sorted(p.name for p in paths.files_dir().iterdir()), ["cv.pdf"])
        cv = config.get("profile.cv")
        self.assertEqual({k: cv[k] for k in ("file", "name", "kind", "size", "uploaded_at", "text_method")},
                         {"file": "cv.pdf", "name": "Ana CV.pdf", "kind": "pdf", "size": 17,
                          "uploaded_at": "2026-12-20T10:00:00+01:00", "text_method": None})
        self.assertEqual(len(cv["sha256"]), 64)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE((paths.files_dir() / "cv.pdf").stat().st_mode), 0o600)
        curriculum.save(make_docx("Ana Example, nurse"), DOCX, "Ana/CV.docx")
        self.assertEqual(config.get("profile.cv")["name"], "Ana_CV.docx", "no folders in a name")

    def test_a_new_cv_that_cannot_be_written_leaves_the_old_one(self):
        curriculum.save(make_docx("Ana Example, nurse"), DOCX, "Ana.docx")
        before = (curriculum.describe(), curriculum.text())
        with mock.patch.dict(sys.modules, {"pypdf": None}), \
                mock.patch("listlark.jsonstore.write_bytes", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                curriculum.save(b"%PDF-1.4 invented", "application/pdf", "Ana CV.pdf")
        self.assertEqual((curriculum.describe(), curriculum.text()), before)

    def test_pasting_the_text(self):
        with mock.patch.dict(sys.modules, {"pypdf": None}):
            curriculum.save(b"%PDF-1.4 invented", "application/pdf", "Ana CV.pdf")
        described = curriculum.save_text("Ana Example\n\n\n\nRegistered nurse")
        self.assertEqual((described["kind"], described["text"]["method"], described["reading"]),
                         ("pdf", "pasted", "text"))
        self.assertEqual(curriculum.text(), "Ana Example\n\nRegistered nurse")
        first = curriculum.fingerprint()
        curriculum.save_text("Ana Example\n\nHead nurse")
        self.assertNotEqual(curriculum.fingerprint(), first, "another text is another CV: the profile is out of date")
        curriculum.save_text("Ana Example\n\nRegistered nurse")
        self.assertEqual(curriculum.fingerprint(), first)
        curriculum.delete()
        self.assertEqual((curriculum.describe(), config.get("profile.cv")), (None, None))
        self.assertEqual(list(paths.files_dir().iterdir()), [])
        described = curriculum.save_text("Only pasted text, no file")
        self.assertEqual((described["kind"], described["name"]), ("txt", "CV.txt"))
        for bad, code in (("", "cv_empty"), (None, "cv_empty"), ("x" * (curriculum.MAX_TEXT + 1), "cv_text_too_long")):
            with self.assertRaises(ListlarkError) as raised:
                curriculum.save_text(bad)
            self.assertEqual(raised.exception.code, code)

    def test_a_cv_named_in_the_settings_but_not_there_is_none(self):
        self.configure(profile={"cv": {"file": "../secrets.json", "name": "x"}})
        self.assertIsNone(curriculum.describe())
        self.assertEqual(curriculum.text(), "")


class ProfileTest(ProfileCase):
    def test_writing_the_profile_from_the_cv(self):
        curriculum.save(make_docx("Ana Example", "Registered nurse"), DOCX, "Ana CV.docx")
        store.put("tracking-settings-v1", json.dumps({"language": "es"}))
        ai = FakeAI(PROFILE)
        described, used = profile.generate(ai=ai)
        (asked,) = ai.questions
        self.assertIn("Write every text in Spanish", asked.system)
        self.assertIn("<cv>\nAna Example\nRegistered nurse\n</cv>", asked.message)
        self.assertTrue(asked.message.endswith("Write the profile in Spanish."))
        self.assertIsNone(asked.document)
        self.assertEqual(described["profile"], {**PROFILE, "notes": ""})
        self.assertEqual((described["language"], described["engine"], described["model"], described["cv_name"],
                          described["out_of_date"], described["generated_at"], described["edited_at"]),
                         ("es", "claude_code", "opus", "Ana CV.docx", False, "2026-12-20T10:00:00+01:00", None))
        self.assertEqual(used, {"input_tokens": 500, "output_tokens": 200, "cache_read_tokens": 0,
                                "cache_write_tokens": 0, "searches": 0, "requests": 1, "cost": None})
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(paths.state_file(paths.PROFILE).stat().st_mode), 0o600)
        # A new CV makes it out of date; nothing is written again by itself
        curriculum.save(make_docx("Ana Example", "Nurse coordinator"), DOCX, "Ana CV 2.docx")
        self.assertTrue(profile.describe()["out_of_date"])
        self.assertEqual(profile.content()["headline"], "Paediatric nurse")

    def test_a_cv_replaced_while_the_profile_is_written_leaves_it_out_of_date(self):
        class Slow(FakeAI):
            def ask(self, question):
                curriculum.save(make_docx("Ana Example", "Nurse coordinator"), DOCX, "Ana CV 2.docx")
                return super().ask(question)

        curriculum.save(make_docx("Ana Example", "Registered nurse"), DOCX, "Ana CV.docx")
        described, _ = profile.generate(ai=Slow(PROFILE))
        self.assertEqual((described["cv_name"], described["out_of_date"]), ("Ana CV.docx", True))

    def test_a_pdf_goes_to_an_engine_that_reads_pdfs_and_otherwise_its_text_is_asked_for(self):
        with mock.patch.dict(sys.modules, {"pypdf": None}):
            curriculum.save(b"%PDF-1.4 invented", "application/pdf", "Ana CV.pdf")
        with self.assertRaises(ListlarkError) as raised:
            profile.generate(ai=FakeAI(PROFILE))
        self.assertEqual(raised.exception.code, "cv_text_needed")
        ai = FakeAI(PROFILE, reads_pdf=True)
        profile.generate(ai=ai)
        self.assertEqual(ai.questions[0].document["media_type"], "application/pdf")
        self.assertIn("attached document", ai.questions[0].message)

    def test_without_a_cv(self):
        with self.assertRaises(ListlarkError) as raised:
            profile.generate(ai=FakeAI(PROFILE))
        self.assertEqual(raised.exception.code, "cv_missing")

    def test_what_the_ai_writes_is_trimmed_and_the_users_notes_are_kept(self):
        curriculum.save(make_docx("Ana Example"), DOCX)
        profile.save({**PROFILE, "notes": "I also speak sign language.\nAsk me about it."})
        sloppy = {**PROFILE, "headline": "x" * 500,
                  "skills": ["Triage", "", "triage"] + [f"Skill {n}" for n in range(50)],
                  "seniority": "", "years_experience": None, "languages": [{"language": "", "level": ""}]}
        described, _ = profile.generate(ai=FakeAI(sloppy))
        written = described["profile"]
        self.assertEqual(len(written["headline"]), 200)
        self.assertEqual(written["skills"][:2], ["Triage", "Skill 0"], "once each, whatever the case")
        self.assertEqual(len(written["skills"]), 40)
        self.assertEqual((written["seniority"], written["years_experience"], written["languages"]), ("", None, []))
        self.assertEqual(written["notes"], "I also speak sign language.\nAsk me about it.")

    def test_editing_it(self):
        described = profile.save({**PROFILE, "notes": "More about me"})
        self.assertEqual(described["edited_at"], "2026-12-20T10:00:00+01:00")
        self.assertEqual(described["fingerprint"], profile.fingerprint({**PROFILE, "notes": "More about me"}))
        for bad, field in (({**PROFILE, "headline": 5}, "headline"), ({**PROFILE, "seniority": "guru"}, "seniority"),
                           ({**PROFILE, "skills": ["x"] * 41}, "skills"), ({**PROFILE, "skills": [7]}, "skills[0]"),
                           ({**PROFILE, "experience": ["a text"]}, "experience[0]"),
                           ({**PROFILE, "experience": [{"role": "r" * 121}]}, "experience[0].role"),
                           ({**PROFILE, "years_experience": 120}, "years_experience"), ("text", "profile")):
            with self.assertRaises(ListlarkError) as raised:
                profile.save(bad)
            self.assertEqual(raised.exception.as_dict(), {"code": "invalid_value", "params": {"field": field}}, field)
        profile.delete()
        self.assertIsNone(profile.describe()["profile"])

    def test_the_profile_as_the_ai_reads_it_is_always_the_same_text(self):
        text = profile.as_text({**profile.clean(PROFILE), "notes": "Notes"})
        self.assertEqual(text, profile.as_text({**profile.clean(PROFILE), "notes": "Notes"}))
        self.assertIn("Experience:\n- Staff nurse — Example Hospital — 2017–2025: Paediatric ward", text)
        self.assertIn("Languages: Portuguese (native)", text)
        self.assertTrue(text.endswith("Notes from the person:\nNotes"))

    def test_a_file_left_in_any_state(self):
        paths.state_file(paths.PROFILE).parent.mkdir(parents=True, exist_ok=True)
        for odd in ("[]", '{"profile": 5}', "not json"):
            paths.state_file(paths.PROFILE).write_text(odd, "utf-8")
            self.assertIsNone(profile.describe()["profile"])
        paths.state_file(paths.PROFILE).write_text(json.dumps({"profile": {"headline": 5, "skills": "x"}}), "utf-8")
        self.assertEqual(profile.content()["headline"], "")


class SearchesTest(ProfileCase):
    def test_proposing_searches(self):
        profile.save(PROFILE)
        ai = FakeAI({"roles": [
            {"name": "Nurse Coordinator", "other_names": ["Nursing Coordinator", "nurse coordinator", "", "Charge Nurse"],
             "why": "Eight years   on wards."},
            {"name": "nurse coordinator", "other_names": [], "why": "Repeated"},
            {"name": "1234", "other_names": [], "why": "No letters"},
            {"name": "N" * 61, "other_names": [], "why": "A sync does not search for it, and cut it finds nothing"},
            {"name": "Clinical Nurse Specialist", "other_names": ["CNS", "N" * 61], "why": "Specialised"}]})
        proposed = searches.propose(["Staff Nurse"], "de", ai=ai)
        self.assertEqual(proposed["roles"], [
            {"name": "Nurse Coordinator", "other_names": ["Nursing Coordinator", "Charge Nurse"],
             "why": "Eight years on wards."},
            {"name": "Clinical Nurse Specialist", "other_names": ["CNS"], "why": "Specialised"}])
        self.assertEqual(proposed["language"], "de")
        asked = ai.questions[0]
        self.assertIn("Roles they already search for: Staff Nurse", asked.message)
        self.assertIn("Headline: Paediatric nurse", asked.message)
        self.assertTrue(asked.message.endswith('Write "why" in German.'))

    def test_without_a_profile(self):
        with self.assertRaises(ListlarkError) as raised:
            searches.propose(ai=FakeAI({"roles": []}))
        self.assertEqual(raised.exception.code, "profile_missing")

    def test_accepting_merges_the_other_names(self):
        self.configure(search={"role_synonyms": {"nurse coordinator": ["Charge Nurse"]}})
        table = searches.accept([{"name": "Nurse Coordinator", "other_names": ["charge nurse", "Ward Coordinator"]},
                                 {"name": "Midwife", "other_names": ["Midwife", "Birth Attendant"]}])
        self.assertEqual(table, {"nurse coordinator": ["Charge Nurse", "Ward Coordinator"],
                                 "midwife": ["Birth Attendant"]})
        self.assertEqual(config.get("search.role_synonyms"), table)
        for bad, field in (([], "roles"), ("x", "roles"), ([{"name": "", "other_names": []}], "roles[0]"),
                           ([{"name": "Nurse", "other_names": "x"}], "roles[0]")):
            with self.assertRaises(ListlarkError) as raised:
                searches.accept(bad)
            self.assertEqual(raised.exception.as_dict(), {"code": "invalid_value", "params": {"field": field}})


class EngineFailuresTest(ProfileCase):
    def test_an_engine_that_does_not_answer_leaves_nothing_written(self):
        curriculum.save(make_docx("Ana Example"), DOCX)
        with self.assertRaises(AIError):
            profile.generate(ai=FakeAI(AIError("login", "ai_key_invalid", engine="anthropic")))
        self.assertIsNone(profile.describe()["profile"])
        self.assertEqual(cost.summary()["months"], {})

    def test_an_answer_that_cannot_be_taken_is_noted_down_with_what_was_used(self):
        cut = AIError("other", "ai_answer_cut", engine="claude_code")
        cut.usage = engine.Usage(input_tokens=500, output_tokens=16000, requests=1, reported=True)
        curriculum.save(make_docx("Ana Example"), DOCX)
        with self.assertRaises(AIError):
            profile.generate(ai=FakeAI(cut))
        profile.save(PROFILE)
        with self.assertRaises(AIError):
            searches.propose(ai=FakeAI(cut))
        used = cost.summary()["months"]["2026-12"]["claude_code:opus"]
        self.assertEqual((used["requests"], used["output_tokens"]), (2, 32000))
