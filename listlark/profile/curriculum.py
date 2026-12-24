"""The user's CV: the file as it was uploaded, and its text.

    files/cv.pdf | cv.docx | cv.txt     the CV itself, readable by the user only (one at a time)
    files/cv.extracted.txt              its text, as it is handed to the AI engine
    profile.cv (settings)               {"file", "name", "kind", "size", "sha256", "uploaded_at", "text_method"}

The text is taken out on this computer whenever possible:

    docx    the document's XML, read with the standard library (`zipfile` and `xml.etree`)
    pdf     with the optional `pypdf` package, if it is installed
    txt     as it is (UTF-8, or Windows' Western encoding if it is not UTF-8)

A PDF whose text cannot be taken out here (no `pypdf`, or a scanned document) is read by the engine itself if it can
read PDFs; otherwise the user is asked to paste its text (`cv_text_needed`). `reading` says which of the three it is:
"text" (there is a text), "engine" or "paste".
"""

import hashlib
import io
import re
import zipfile
from xml.etree import ElementTree

from .. import config, jsonstore, log, packages, paths, timeutil
from ..errors import ListlarkError

MAX_BYTES = 10 * 1024 * 1024        # of an uploaded CV
MAX_TEXT = 60_000                   # characters of its text that are kept and handed over
MAX_XML = 30 * 1024 * 1024          # of the main part of a Word document, once uncompressed
MAX_PAGES = 30                      # of a PDF
TEXT_FILE = "cv.extracted.txt"
KINDS = {                           # the types the page may send → the kind of file
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "text/plain": "txt",
    "text/markdown": "txt",
}
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

logger = log.get("profile.curriculum")


# ---------- taking the text out ----------

def _tidy(text):
    """One space where there were several, no more than one empty line in a row, no control characters."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = "\n".join(re.sub(r"[ \t\xa0]+", " ", line).strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_TEXT]


def docx_text(data):
    """The text of a Word document. Raises ListlarkError `cv_unreadable` (kind "docx")."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            part = archive.getinfo("word/document.xml")
            if part.file_size > MAX_XML:
                raise ListlarkError("cv_unreadable", kind="docx")
            xml = archive.read(part)
    except (zipfile.BadZipFile, KeyError, OSError, RuntimeError, ValueError, NotImplementedError):
        raise ListlarkError("cv_unreadable", kind="docx") from None
    # A Word document never declares entities: one that does is not read at all
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise ListlarkError("cv_unreadable", kind="docx")
    try:
        root = ElementTree.fromstring(xml)
    except (ElementTree.ParseError, ValueError):
        raise ListlarkError("cv_unreadable", kind="docx") from None
    pieces = []

    def walk(node):
        if node.tag == _W + "t":
            pieces.append(node.text or "")
        elif node.tag == _W + "tab":
            pieces.append("\t")
        elif node.tag in (_W + "br", _W + "cr"):
            pieces.append("\n")
        for child in node:
            walk(child)
        if node.tag == _W + "p":
            pieces.append("\n")

    walk(root)
    return _tidy("".join(pieces))


PDF_PACKAGE = "pypdf"


def pdf_library():
    """Whether the optional PDF package is installed, and how to install it: {"installed", "package", "command"}."""
    return {"installed": packages.installed(PDF_PACKAGE), "package": PDF_PACKAGE,
            "command": packages.install_command(PDF_PACKAGE)}


def pdf_text(data):
    """The text of a PDF with the optional `pypdf` package; None without it. "" for a PDF without text (a scan).
    Raises ListlarkError `cv_unreadable` (kind "pdf") for one it cannot open."""
    try:
        import pypdf
    except ImportError:
        return None
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if getattr(reader, "is_encrypted", False) and not reader.decrypt(""):
            raise ListlarkError("cv_unreadable", kind="pdf")
        return _tidy("\n".join(page.extract_text() or "" for page in list(reader.pages)[:MAX_PAGES]))
    except ListlarkError:
        raise
    except Exception:  # noqa: BLE001 — a damaged PDF can make the library fail in many ways
        logger.warning("A PDF could not be read")
        raise ListlarkError("cv_unreadable", kind="pdf") from None


def plain_text(data):
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return _tidy(data.decode(encoding))
        except UnicodeDecodeError:
            continue
    raise ListlarkError("cv_unreadable", kind="text")


def kind_of(content_type, data):
    """The kind of file ("pdf", "docx", "txt") the page sent, from its type and checked against its first bytes.
    Raises ListlarkError `cv_type_unsupported`."""
    declared = str(content_type or "").split(";")[0].strip().lower()
    kind = KINDS.get(declared)
    looks = {"pdf": data[:5] == b"%PDF-", "docx": data[:4] == b"PK\x03\x04", "txt": b"\x00" not in data[:4096]}
    if not kind or not looks[kind]:
        raise ListlarkError("cv_type_unsupported", content_type=declared[:80])
    return kind


def extract(kind, data):
    """(the text, how it was taken out: "docx", "pypdf" or "text"), or ("", None) when it cannot be done here."""
    if kind == "docx":
        return docx_text(data), "docx"
    if kind == "pdf":
        text = pdf_text(data)
        return (text, "pypdf") if text else ("", None)
    return plain_text(data), "text"


# ---------- what is kept ----------

def _setting():
    cv = config.get("profile.cv")
    return cv if isinstance(cv, dict) and isinstance(cv.get("file"), str) else None


def _file():
    cv = _setting()
    if not cv or not re.fullmatch(r"cv\.(pdf|docx|txt)", cv["file"]):
        return None
    file = paths.files_dir() / cv["file"]
    return file if file.is_file() else None


def _remove_all(but=()):
    """Remove the files of the CV there is, except those of these names."""
    folder = paths.files_dir()
    for name in ("cv.pdf", "cv.docx", "cv.txt", TEXT_FILE):
        if name not in but:
            try:
                (folder / name).unlink()
            except OSError:
                pass


def _clean_name(name, kind):
    name = re.sub(r"[\x00-\x1f\x7f/\\]", "_", str(name or "")).strip()[:120]
    return name or f"CV.{kind}"


def save(data, content_type, name=""):
    """Keep an uploaded CV in place of the one there was, and take out its text. Returns `describe()`.

    Raises ListlarkError: `cv_empty`, `file_too_large` (max_bytes), `cv_type_unsupported` (content_type) or
    `cv_unreadable` (kind) — nothing is kept then.
    """
    if not data:
        raise ListlarkError("cv_empty")
    if len(data) > MAX_BYTES:
        raise ListlarkError("file_too_large", max_bytes=MAX_BYTES)
    kind = kind_of(content_type, data)
    text, method = extract(kind, data)
    if kind != "pdf" and not text:
        raise ListlarkError("cv_empty")
    folder = paths.ensure_private_dir(paths.files_dir())
    jsonstore.write_bytes(folder / f"cv.{kind}", data)
    if text:
        jsonstore.write_text(folder / TEXT_FILE, text)
    _remove_all(but=(f"cv.{kind}", TEXT_FILE if text else ""))      # not before: with a full disk, both would be lost
    config.set("profile.cv", {"file": f"cv.{kind}", "name": _clean_name(name, kind), "kind": kind, "size": len(data),
                              "sha256": hashlib.sha256(data).hexdigest(), "uploaded_at": timeutil.now_iso(),
                              "text_method": method})
    logger.info("CV kept (%s, %d bytes, text %s)", kind, len(data), method or "not taken out")
    return describe()


def save_text(text):
    """Keep the text the user pasted: as the text of the CV there is (a PDF that could not be read here), or as the
    CV itself if there is none. Raises ListlarkError `cv_empty` or `cv_text_too_long` (max_chars)."""
    if not isinstance(text, str) or not text.strip():
        raise ListlarkError("cv_empty")
    if len(text) > MAX_TEXT:
        raise ListlarkError("cv_text_too_long", max_chars=MAX_TEXT)
    text = _tidy(text)
    folder = paths.ensure_private_dir(paths.files_dir())
    if _file() is None:
        return save(text.encode("utf-8"), "text/plain", "CV.txt")
    jsonstore.write_text(folder / TEXT_FILE, text)
    config.set("profile.cv", {**_setting(), "text_method": "pasted",
                              "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()})
    return describe()


def delete():
    """Forget the CV and its text (the profile written from it stays, as the user left it)."""
    _remove_all()
    if config.get("profile.cv") is not None:
        config.set("profile.cv", None)


def text():
    """The text of the CV, or "" if there is none."""
    if _file() is None:
        return ""
    try:
        return (paths.files_dir() / TEXT_FILE).read_text("utf-8")
    except OSError:
        return ""


def name():
    """The name the CV was uploaded with, or None."""
    cv = _setting()
    return cv.get("name") if cv and isinstance(cv.get("name"), str) else None


def fingerprint():
    """What tells this CV from any other (the SHA-256 of its file, or of the text pasted for it), or None without a
    CV."""
    cv = _setting()
    return cv.get("sha256") if cv and _file() is not None and isinstance(cv.get("sha256"), str) else None


def document():
    """The PDF itself, for an engine that reads PDFs: {"data", "media_type", "filename"}; None if the CV is not one."""
    file = _file()
    if file is None or file.suffix != ".pdf":
        return None
    return {"data": file.read_bytes(), "media_type": "application/pdf", "filename": "cv.pdf"}


def describe(reads_pdf=False):
    """The CV as the page shows it, or None: {"name", "kind", "size", "uploaded_at", "text": {"available", "chars",
    "method"}, "reading": "text" | "engine" | "paste"}. `reads_pdf`: the engine chosen can read a PDF itself."""
    cv, file = _setting(), _file()
    if not cv or file is None:
        return None
    found = text()
    reading = "text" if found else "engine" if reads_pdf and file.suffix == ".pdf" else "paste"
    method = cv.get("text_method") if found else None
    return {"name": cv.get("name") if isinstance(cv.get("name"), str) else file.name, "kind": file.suffix[1:],
            "size": file.stat().st_size, "uploaded_at": cv.get("uploaded_at") if isinstance(cv.get("uploaded_at"),
                                                                                             str) else None,
            "text": {"available": bool(found), "chars": len(found), "method": method if isinstance(method, str)
                     else None},
            "reading": reading}
