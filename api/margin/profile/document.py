"""A PDF or Word résumé, as the text `POST /profile` reads (§5.1).

```
bytes ──▶ sniff ──▶ pdf  ──▶ pdfminer layout analysis ──▶ ┐
                └─▶ docx ──▶ WordprocessingML walk     ──▶ ┴─▶ tidy ──▶ text
```

**This is a converter and nothing else.** It turns a document into text and
gives the text back; `POST /profile` is still the only thing that reads meaning
out of a résumé, and it still reads *text*. The split keeps the two properties
`routes.py` was protecting when it refused files:

- **Spans stay honest.** Every field `extract` emits is an offset into the
  text the person submitted. If the server converted and extracted in one
  step, those offsets would point into a text the person never saw. Here the
  converted text goes back to the screen first, the person can read and fix
  it, and *that* is what is submitted — so a span still points at words on the
  person's own screen.
- **Nothing is kept.** The bytes live in this request's memory and nowhere
  else: no temporary file, no object store, no row. The response says
  `discarded: true` for the same reason `POST /profile` does.

## Why pdfminer, and why not for Word

`extract`'s docstring names the one layout no rule set recovers from: a
two-column PDF whose text layer interleaves the columns. That interleaving is
what naive extraction does — it reads glyphs in content-stream order. pdfminer
groups glyphs into lines, lines into boxes, and orders the *boxes* by position
(`LAParams.boxes_flow`), which is the step that puts a sidebar after the main
column instead of through it. A dependency is a cost; this one buys the exact
failure `extract` says it cannot fix.

A `.docx` is a zip of XML, and the parts that carry a résumé's words are a
small, documented subset of WordprocessingML. The standard library reads them,
so there is no second parser to keep current or to trust.

## What it defends against

A résumé upload is a file from the internet handed to a parser, so every
limit here is a refusal with a reason, not a silent truncation:

- **Size** — `MAX_UPLOAD_BYTES`, enforced by the route while it reads the body.
- **Type** — the first bytes decide, never the filename or `Content-Type`.
- **Zip bombs** — a member's declared size is checked before it is opened, and
  the read is bounded again in case the declaration lies.
- **XML entity expansion** — a part with a `DOCTYPE` is refused. Word never
  writes one.
- **Time** — `MAX_PAGES` and `TIME_BUDGET_S`, checked between pages.
- **Scans and broken fonts** — a PDF with no text layer, or one whose fonts map
  glyphs to nothing, is refused with what to do instead. Posting either would
  extract a profile from garbage, and nothing downstream could tell.

What it deliberately does not do is rewrite words. Ligatures and odd spaces
are folded, invisible characters dropped, bullets made uniform; a hyphen at a
line end is left alone, because "full-\\nstack" and "Kuber-\\nnetes" look the
same and only one of them should be joined.
"""

from __future__ import annotations

import dataclasses
import io
import re
import time
import unicodedata
import zipfile
from collections.abc import Iterable, Sequence
from typing import Final
from xml.etree import ElementTree as ET

#: A résumé is one or two pages and rarely 500 kB. 5 MB leaves room for one
#: with a photo or embedded fonts and still bounds what a request can make the
#: parser hold.
MAX_UPLOAD_BYTES: Final = 5 * 1024 * 1024

#: Pages read from a PDF. A résumé longer than this is a CV with publications,
#: and the first ten pages carry everything §7.7 scores on.
MAX_PAGES: Final = 10

#: Wall-clock budget for one conversion, checked between pages and between
#: Word parts. pdfminer cannot be interrupted mid-page, so this bounds the
#: work started, not the work finished.
TIME_BUDGET_S: Final = 20.0

#: Uncompressed ceiling for any one XML part of a .docx, and for all of them
#: together. A real `document.xml` for a two-page résumé is under 1 MB.
MAX_PART_BYTES: Final = 20 * 1024 * 1024
MAX_TOTAL_XML_BYTES: Final = 40 * 1024 * 1024
MAX_ZIP_MEMBERS: Final = 2_000

#: Below this many letters, a document has no usable text.
MIN_LETTERS: Final = 40

FORMATS: Final = ("pdf", "docx")


class DocumentError(ValueError):
    """A document that cannot be turned into text, and what to do about it.

    `code` is stable and machine-readable; `detail` is written for the person
    holding the file, because they are the one who can fix it.
    """

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclasses.dataclass(frozen=True)
class Converted:
    text: str
    format: str
    #: PDF pages read, or `None` for Word, which has no fixed pages.
    pages: int | None
    #: PDF pages in the file, which differs from `pages` when it was capped.
    pages_total: int | None
    truncated: bool
    warnings: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "text": self.text,
            "format": self.format,
            "pages": self.pages,
            "pages_total": self.pages_total,
            "characters": len(self.text),
            "truncated": self.truncated,
            "warnings": list(self.warnings),
        }


# ════════════════════════════════════════════════════════════════════════
# Sniffing
# ════════════════════════════════════════════════════════════════════════

_OLE_MAGIC: Final = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def sniff(data: bytes) -> str:
    """`pdf` or `docx`, decided by content. Raises `DocumentError` otherwise.

    The PDF header may be preceded by up to 1 kB of junk (ISO 32000-1 §7.5.2
    tolerates it and real files do it), so the search is not anchored at 0.
    """
    if not data:
        raise DocumentError("empty", "That file is empty.")
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if data.startswith(_OLE_MAGIC):
        # Legacy `.doc`, and also what Word writes for a password-protected
        # `.docx`: both are OLE compound files rather than zips.
        raise DocumentError(
            "legacy_or_protected",
            "This is an older Word file (.doc) or a password-protected one. "
            "Open it in Word, remove any password, and save it as .docx or PDF.",
        )
    if data.startswith(b"PK\x03\x04"):
        return "docx"
    if data[:5] == b"{\\rtf":
        raise DocumentError(
            "unsupported",
            "This is a rich-text (.rtf) file. Save it as .docx or PDF, or paste the text.",
        )
    raise DocumentError(
        "unsupported",
        "This is not a PDF or a Word (.docx) file. Save it as one of those, or paste the text.",
    )


def convert(data: bytes, *, max_chars: int) -> Converted:
    """Bytes to text. The one entry point the route calls."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise DocumentError("too_large", too_large_detail())
    kind = sniff(data)
    started = time.monotonic()
    pages: int | None = None
    total: int | None = None
    if kind == "pdf":
        raw, pages, total, warnings = _pdf_text(data, started)
    else:
        raw, warnings = _docx_text(data, started)
    text = tidy(raw)
    if _letters(text) < MIN_LETTERS:
        if kind == "pdf":
            raise DocumentError(
                "no_text",
                "This PDF has no text in it, only pictures of text: it was probably "
                "scanned or exported as an image. Export it again from the original "
                "document, or paste the text.",
            )
        raise DocumentError("no_text", "This Word file has almost no text in it.")
    truncated = len(text) > max_chars
    if truncated:
        text = text[:max_chars].rstrip()
        warnings.append(
            f"Only the first {max_chars:,} characters were kept. A résumé is rarely "
            "this long; check nothing important is past that point."
        )
    return Converted(
        text=text,
        format=kind,
        pages=pages,
        pages_total=total,
        truncated=truncated,
        warnings=tuple(warnings),
    )


def too_large_detail() -> str:
    return (
        f"That file is over {MAX_UPLOAD_BYTES // (1024 * 1024)} MB. A résumé is usually "
        "well under 1 MB; save it without embedded images, or paste the text."
    )


def _letters(text: str) -> int:
    return sum(1 for ch in text if ch.isalpha())


def _over_budget(started: float) -> bool:
    return time.monotonic() - started > TIME_BUDGET_S


# ════════════════════════════════════════════════════════════════════════
# PDF
# ════════════════════════════════════════════════════════════════════════

#: pdfminer's placeholder for a glyph its font maps to no character.
_CID: Final = re.compile(r"\(cid:\d+\)")


def _pdf_text(data: bytes, started: float) -> tuple[str, int, int | None, list[str]]:
    # Imported here, not at module scope: the route is the only caller, and
    # an application that never converts a PDF does not pay pdfminer's import.
    from pdfminer.converter import PDFPageAggregator
    from pdfminer.layout import LAParams, LTPage, LTTextContainer
    from pdfminer.pdfdocument import PDFDocument, PDFEncryptionError, PDFPasswordIncorrect
    from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
    from pdfminer.pdfpage import PDFPage
    from pdfminer.pdfparser import PDFParser

    try:
        parser = PDFParser(io.BytesIO(data))
        doc = PDFDocument(parser, password="")
    except PDFPasswordIncorrect:
        raise DocumentError(
            "protected",
            "This PDF needs a password to open. Save a copy without one, or paste the text.",
        ) from None
    except PDFEncryptionError:
        raise DocumentError(
            "protected",
            "This PDF is encrypted in a way that cannot be read. Save a copy without "
            "protection, or paste the text.",
        ) from None
    except Exception as exc:  # noqa: BLE001 - pdfminer raises a wide, undocumented set
        raise DocumentError(
            "corrupt",
            "This PDF is damaged and could not be opened. Export it again, or paste the text.",
        ) from exc

    total = _pdf_page_count(doc)
    rsrc = PDFResourceManager(caching=True)
    # pdfminer's defaults, with `boxes_flow` stated: it is the parameter that
    # orders a sidebar after the main column rather than through it, and a
    # default that matters this much should not be implicit.
    device = PDFPageAggregator(rsrc, laparams=LAParams(boxes_flow=0.5))
    interpreter = PDFPageInterpreter(rsrc, device)

    pages: list[str] = []
    links: list[str] = []
    warnings: list[str] = []
    read = 0
    timed_out = False
    try:
        for page in PDFPage.create_pages(doc):
            if read >= MAX_PAGES:
                break
            if _over_budget(started):
                timed_out = True
                break
            interpreter.process_page(page)
            layout = device.get_result()
            if not isinstance(layout, LTPage):
                raise TypeError(f"pdfminer returned {type(layout).__name__}, not a page")
            boxes = [el for el in layout if isinstance(el, LTTextContainer)]
            pages.append(_page_text(boxes))
            links.extend(_pdf_links(page))
            read += 1
    except Exception as exc:  # noqa: BLE001
        if not pages:
            raise DocumentError(
                "corrupt",
                "This PDF is damaged and could not be read. Export it again, or paste the text.",
            ) from exc
        warnings.append(f"Page {read + 1} could not be read; the pages before it were used.")

    if timed_out:
        warnings.append(
            f"This PDF took too long to read, so only the first {read} "
            f"page{'s' if read != 1 else ''} were used."
        )
    elif total is not None and total > read and read >= MAX_PAGES:
        warnings.append(
            f"Only the first {read} of {total} pages were read. A résumé this long is "
            "unusual; check nothing important is further in."
        )

    text = strip_unmapped("\n\n".join(p for p in pages if p), warnings)
    return _append_links(text, links), read, total, warnings


#: A right-hand fragment that belongs to the row it sits on: a year or a date
#: range, or a link label such as `[GitHub]`. See `_page_text`.
_SATELLITE_DATE: Final = re.compile(r"\b(?:19|20)\d{2}\b|\b(?:present|current|now)\b", re.I)
_SATELLITE_LABEL: Final = re.compile(
    r"\[[^\[\]]{1,24}\]|(?:github|gitlab|linkedin|portfolio|website|demo|live demo|"
    r"code|repo|repository|source|paper|video|link|links)",
    re.I,
)
#: Longest fragment that can be a satellite. A date range with months, or a
#: city and state, fits; a sentence does not.
_SATELLITE_MAX_CHARS: Final = 40
#: Lines in one satellite box. A date over a location is two; pdfminer merges
#: the right-hand column of a compact education section, two schools on
#: consecutive rows, into one box of four.
_SATELLITE_MAX_LINES: Final = 6
#: How close two fragments' edges must be to count as aligned, in points.
_ALIGN_SLACK: Final = 8.0
#: The least gap between a fragment and the line to its left, in points.
_SATELLITE_GAP: Final = 12.0


def _page_text(boxes: Sequence[object]) -> str:
    """One page's text, with right-hand fragments put back beside their rows.

    `boxes_flow` orders pdfminer's boxes by position, which is what keeps a
    sidebar after the main column instead of through it. But it orders a
    right-aligned date the same way: `DES Pune University` on the left and
    `2024 – 2027` on the right of one row are two boxes, and the date came out
    after *both* schools. A résumé of four dated achievements read as four
    titles followed by `2026`, `2026`, `2026`, `2026`, and a `[GitHub]` label
    printed at the end of a project's last line landed under the next
    section's heading, where `extract` read it as a project.

    So a box is moved, and nothing else is, when it is unmistakably a
    **satellite** of a row:

    - it is at most six short lines;
    - every line is a link label, or ends on the right edge of a column of
      dates and is right-aligned there: it ends where another fragment ends,
      and starts somewhere else;
    - every line shares its row with a line of some other box, which ends at
      least `_SATELLITE_GAP` points to its left.

    Each of its lines is then written directly **below** that partner line.
    Below, not beside: a degree pattern reads `[A-Za-z&\\s]` after `in`, and
    `B.Tech in Computer Science & Technology Pune` is what gluing would have
    made of the degree. A dated title over its dates is also the layout
    `extract` already reads as one position. The words are unchanged and no
    separator is invented; only the order moves.

    A sidebar is never a satellite. Its lines are left-aligned in their own
    column, so they share a left edge rather than a right one, and a box of
    more than six lines is not considered at all. A fragment with no other
    to align with stays where pdfminer put it, which is no worse than before.
    """
    from pdfminer.layout import LTChar, LTTextLine

    def lines_of(box: object) -> list[LTTextLine]:
        if isinstance(box, LTTextLine):
            return [box]
        return [ln for ln in box if isinstance(ln, LTTextLine)]  # type: ignore[attr-defined]

    def measure(line: LTTextLine) -> tuple[float, float] | None:
        """Left and right edge of the line's visible glyphs. pdfminer counts
        leading space glyphs in `x0`, and a right-aligned label is often set
        with a run of them."""
        xs = [(c.x0, c.x1) for c in line if isinstance(c, LTChar) and c.get_text().strip()]
        if not xs:
            return None
        return min(x0 for x0, _ in xs), max(x1 for _, x1 in xs)

    per_box = [lines_of(b) for b in boxes]
    inks = {id(ln): measure(ln) for lines in per_box for ln in lines}

    def ink(line: LTTextLine) -> tuple[float, float] | None:
        return inks[id(line)]

    def short(line: LTTextLine) -> bool:
        text = line.get_text().strip()
        return bool(text) and len(text) <= _SATELLITE_MAX_CHARS and ink(line) is not None

    short_boxes = {
        i
        for i, lines in enumerate(per_box)
        if lines and len(lines) <= _SATELLITE_MAX_LINES and all(short(ln) for ln in lines)
    }
    # Every short fragment, whatever pdfminer boxed it with: a location set
    # under a date is one box on one page and its own box on the next, and
    # the same layout should read the same way either way.
    fragments = [(e, ln.get_text().strip()) for i in short_boxes for ln in per_box[i] if (e := ink(ln))]
    dated_ends = [e[1] for e, text in fragments if _SATELLITE_DATE.search(text)]

    def satellite(line: LTTextLine) -> bool:
        """A link label; or a line on the date column's right edge that is
        right-aligned there with another fragment.

        Right-aligned means another fragment ends where this one does but
        starts elsewhere: `2026`, `2024 – 2027` and `Pune, Maharashtra` end
        within a point of each other and start 50 points apart. A left-aligned
        sidebar is the opposite, its lines share a left edge. A page's right
        *margin* does not work as the test, because justified and overrunning
        body lines end anywhere in its last 15 points.
        """
        text, edge = line.get_text().strip(), ink(line)
        if edge is None:
            return False
        if _SATELLITE_LABEL.fullmatch(text):
            return True
        if not any(abs(end - edge[1]) <= _ALIGN_SLACK for end in dated_ends):
            return False
        return any(
            abs(other[1] - edge[1]) <= _ALIGN_SLACK and abs(other[0] - edge[0]) > _ALIGN_SLACK
            for other, _ in fragments
        )

    candidates = {i for i in short_boxes if all(satellite(ln) for ln in per_box[i])}
    located = [
        (i, ln, edge)
        for i, lines in enumerate(per_box)
        for ln in lines
        if (edge := ink(ln)) is not None
    ]

    def partner(line: LTTextLine, among: set[int]) -> LTTextLine | None:
        """The line of a box in `among` that shares `line`'s row, to its left."""
        edge = ink(line)
        if edge is None:
            return None
        best: tuple[float, float, LTTextLine] | None = None
        for i, other, (_ox0, ox1) in located:
            if i not in among:
                continue
            if ox1 > edge[0] - _SATELLITE_GAP:
                continue
            overlap = min(line.y1, other.y1) - max(line.y0, other.y0)
            if overlap < 0.5 * min(line.height, other.height):
                continue
            # The most overlap wins; between equals, the nearest on the left.
            key = (overlap, ox1)
            if best is None or key > best[:2]:
                best = (overlap, ox1, other)
        return best[2] if best else None

    # A candidate with nothing at all to its left cannot move, so it stays an
    # anchor for the others. `TASE-CLP | ICETCI 2026 — Accepted` is short and
    # dated, which makes it a candidate; it is also the row its own `2026`
    # has to go back to.
    everything = set(range(len(per_box)))
    stays = {i for i in candidates if any(partner(ln, everything - {i}) is None for ln in per_box[i])}
    anchors = everything - (candidates - stays)

    below: dict[int, list[str]] = {}
    moved: set[int] = set()
    for i in sorted(candidates - stays):
        found = [partner(ln, anchors) for ln in per_box[i]]
        if any(p is None for p in found):
            continue  # not every line has a row to go back to: leave it
        for ln, p in zip(per_box[i], found, strict=True):
            below.setdefault(id(p), []).append(ln.get_text().strip())
        moved.add(i)

    out: list[str] = []
    for i, box in enumerate(boxes):
        if i in moved:
            continue
        lines = per_box[i]
        if not lines or not any(id(ln) in below for ln in lines):
            text = box.get_text()  # type: ignore[attr-defined]
            if text.strip():
                out.append(text.strip("\n"))
            continue
        parts: list[str] = []
        for ln in lines:
            parts.append(ln.get_text().rstrip("\n"))
            parts.extend(below.get(id(ln), []))
        out.append("\n".join(parts))
    return "\n".join(out)


def strip_unmapped(text: str, warnings: list[str]) -> str:
    """Drop pdfminer's `(cid:N)` placeholders, or refuse when they are the text.

    A handful is a symbol font somewhere in the page and costs nothing. When
    they are a fifth of the words, the fonts carry no character map at all
    and what is left is not the résumé.
    """
    cids = len(_CID.findall(text))
    if not cids:
        return text
    if cids / (len(text.split()) or 1) > 0.2:
        raise DocumentError(
            "unmapped_fonts",
            "The fonts in this PDF do not say which letters they draw, so its text "
            "cannot be read. Export it again (\"Save as PDF\" from Word or Google Docs "
            "usually fixes it), or paste the text.",
        )
    warnings.append("A few characters in this PDF could not be read and were left out.")
    return _CID.sub("", text)


def _pdf_page_count(doc: object) -> int | None:
    """The page tree's `/Count`, without walking it. `None` when absent or odd."""
    from pdfminer.pdftypes import resolve1

    try:
        catalog = doc.catalog  # type: ignore[attr-defined]
        count = resolve1(resolve1(catalog["Pages"])["Count"])
        return int(count) if isinstance(count, int) and count >= 0 else None
    except Exception:  # noqa: BLE001
        return None


def _pdf_links(page: object) -> list[str]:
    """URI targets of a page's link annotations.

    A résumé's "LinkedIn" or "GitHub" is usually a word with a link behind it,
    and the text layer has only the word. The address is what `extract` can
    read as a `link` field, so it is recovered from the annotation.
    """
    from pdfminer.pdftypes import resolve1

    out: list[str] = []
    try:
        annots = resolve1(getattr(page, "annots", None)) or []
        for ref in list(annots)[:500]:
            annot = resolve1(ref)
            if not isinstance(annot, dict):
                continue
            action = resolve1(annot.get("A"))
            if not isinstance(action, dict):
                continue
            uri = resolve1(action.get("URI"))
            if isinstance(uri, bytes):
                uri = uri.decode("utf-8", "replace")
            if isinstance(uri, str) and uri.strip():
                out.append(uri.strip())
    except Exception:  # noqa: BLE001 - a broken annotation is not a broken résumé
        return out
    return out


# ════════════════════════════════════════════════════════════════════════
# Word
# ════════════════════════════════════════════════════════════════════════

_W: Final = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_R: Final = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_MC: Final = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_REL: Final = "{http://schemas.openxmlformats.org/package/2006/relationships}"

_HEADER_PART: Final = re.compile(r"^word/header\d*\.xml$")
_FOOTER_PART: Final = re.compile(r"^word/footer\d*\.xml$")
#: A footer line that is only a page number, which is most of them.
_PAGE_NUMBER: Final = re.compile(r"^\s*(?:page\s*)?\d+(?:\s*(?:of|/)\s*\d+)?\s*$", re.I)

#: Elements whose contents are not words on the page: formatting, tracked
#: deletions, and field codes (`HYPERLINK "…"`, `PAGE`).
_SKIP: Final = frozenset(
    {f"{_W}pPr", f"{_W}rPr", f"{_W}delText", f"{_W}instrText", f"{_W}del", f"{_W}fldData"}
)


class _Reader:
    """Bounded access to one archive's XML parts."""

    def __init__(self, zf: zipfile.ZipFile, started: float) -> None:
        self.zf = zf
        self.names = {i.filename for i in zf.infolist()}
        self.started = started
        self.used = 0

    def part(self, name: str) -> ET.Element | None:
        if name not in self.names:
            return None
        if _over_budget(self.started):
            raise DocumentError("timeout", "This Word file took too long to read. Save it again, or paste the text.")
        info = self.zf.getinfo(name)
        if info.file_size > MAX_PART_BYTES or self.used + info.file_size > MAX_TOTAL_XML_BYTES:
            raise _bomb()
        with self.zf.open(info) as fh:
            # Bounded again: the size in the zip directory is a claim, and a
            # crafted archive can understate it.
            raw = fh.read(MAX_PART_BYTES + 1)
        if len(raw) > MAX_PART_BYTES:
            raise _bomb()
        self.used += len(raw)
        if self.used > MAX_TOTAL_XML_BYTES:
            raise _bomb()
        # Word writes every part as UTF-8 and never writes a DTD. The part is
        # decoded strictly first, so the DTD check below reads the same
        # characters the parser will: scanning raw bytes would miss a
        # `<!DOCTYPE` spelled in UTF-16, which expat would then honour.
        try:
            xml = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise DocumentError(
                "unsupported", "This Word file is not encoded the way Word writes files, so it was not read."
            ) from None
        folded = xml.lower()
        if "<!doctype" in folded or "<!entity" in folded:
            # A crafted file or not Word. Refusing every DTD closes off entity
            # expansion entirely, rather than relying on the parser's limits.
            raise DocumentError(
                "unsupported", "This Word file contains markup Word does not write, so it was not read."
            )
        try:
            # Parsed from the decoded `str`, so an `encoding=` declaration in
            # the prolog cannot make expat read the bytes some other way.
            return ET.fromstring(xml)  # noqa: S314 - DTDs refused above; no entities can expand
        except ET.ParseError as exc:
            raise DocumentError(
                "corrupt", "This Word file is damaged and could not be read. Save it again, or paste the text."
            ) from exc

    def rels(self, part_name: str) -> dict[str, str]:
        folder, _, leaf = part_name.rpartition("/")
        return _relationships(self.part(f"{folder}/_rels/{leaf}.rels"))


def _bomb() -> DocumentError:
    return DocumentError(
        "too_large", "This Word file expands to far more than a résumé holds, so it was not read."
    )


def _docx_text(data: bytes, started: float) -> tuple[str, list[str]]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise DocumentError(
            "corrupt", "This Word file is damaged and could not be opened. Save it again, or paste the text."
        ) from exc
    with zf:
        if len(zf.infolist()) > MAX_ZIP_MEMBERS:
            raise DocumentError("corrupt", "This Word file has an unusual structure, so it was not read.")
        reader = _Reader(zf, started)
        if "word/document.xml" not in reader.names:
            # A zip, but not a Word document: an .xlsx, a .pptx, an .odt, or
            # just an archive.
            if "content.xml" in reader.names:
                raise DocumentError(
                    "unsupported",
                    "This looks like an OpenDocument (.odt) file. Save it as .docx or PDF, "
                    "or paste the text.",
                )
            raise DocumentError(
                "unsupported",
                "This is a zip file but not a Word document. Upload a .docx or PDF, or paste the text.",
            )
        try:
            body = reader.part("word/document.xml")
            if body is None:  # checked above; here for the type, not the case
                raise DocumentError("corrupt", "This Word file has no document in it.")
            main = _paragraphs(body, reader.rels("word/document.xml"))
            headers: list[str] = []
            for name in sorted(n for n in reader.names if _HEADER_PART.match(n)):
                root = reader.part(name)
                if root is not None:
                    headers.extend(_paragraphs(root, reader.rels(name)))
            footers: list[str] = []
            for name in sorted(n for n in reader.names if _FOOTER_PART.match(n)):
                root = reader.part(name)
                if root is not None:
                    footers.extend(_paragraphs(root, reader.rels(name)))
        except (zipfile.BadZipFile, RuntimeError, OSError, EOFError) as exc:
            # A member that fails its CRC or uses an unsupported compression
            # method, or an encrypted member (RuntimeError).
            raise DocumentError(
                "corrupt", "This Word file is damaged and could not be read. Save it again, or paste the text."
            ) from exc

    # A header repeats on every page, and first-page, odd and even headers
    # often say the same thing. Each line once, and only if the body does not
    # already say it.
    seen = {line.strip() for line in main if line.strip()}
    head = _unique(line for line in headers if line.strip() not in seen)
    foot = _unique(
        line for line in footers if line.strip() not in seen and not _PAGE_NUMBER.match(line)
    )
    lines = [*head, *([""] if head else []), *main, *([""] if foot else []), *foot]
    return "\n".join(lines), []


def _unique(lines: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        key = line.strip()
        if key and key in seen:
            continue
        seen.add(key)
        out.append(line)
    return out


def _relationships(root: ET.Element | None) -> dict[str, str]:
    """`r:id` to external target, for hyperlinks."""
    if root is None:
        return {}
    out: dict[str, str] = {}
    for rel in root.iter(f"{_REL}Relationship"):
        rid, target = rel.get("Id"), rel.get("Target")
        if rel.get("TargetMode") == "External" and rid and target:
            out[rid] = target
    return out


def _paragraphs(root: ET.Element, rels: dict[str, str]) -> list[str]:
    """Every paragraph's text, in reading order, one entry each.

    The walk is over the whole element tree rather than over `w:body`'s
    children, because a résumé's words are not only in body paragraphs:
    templates put the contact block in a table, a sidebar in a text box, and a
    skills list in a content control. Each of those holds ordinary `w:p`
    elements, so a recursive walk that treats every `w:p` as a line finds
    them all.
    """
    lines: list[str] = []
    _walk(root, rels, lines)
    return lines


def _walk(el: ET.Element, rels: dict[str, str], lines: list[str]) -> None:
    tag = el.tag
    if tag == f"{_MC}AlternateContent":
        _alternate(el, rels, lines)
    elif tag == f"{_W}p":
        lines.append(_paragraph(el, rels, lines))
    elif tag == f"{_W}tbl":
        _table(el, rels, lines)
    elif tag not in _SKIP:
        for child in el:
            _walk(child, rels, lines)


def _alternate(el: ET.Element, rels: dict[str, str], lines: list[str]) -> None:
    """Word writes a modern drawing (`mc:Choice`) and a legacy VML copy of it
    (`mc:Fallback`) side by side. Both hold the same text box, so reading both
    would say everything in it twice."""
    choice = el.find(f"{_MC}Choice")
    target = choice if choice is not None else el.find(f"{_MC}Fallback")
    if target is not None:
        for child in target:
            _walk(child, rels, lines)


def _table(tbl: ET.Element, rels: dict[str, str], lines: list[str]) -> None:
    """A table, row by row.

    Résumé templates use tables for two different things and they read
    differently. A row of short cells — `2019 – 2022 | Acme | Engineer` — is
    one line of the résumé laid out in columns, and `extract` finds an
    employment period most reliably when the dates and the employer share a
    line. A row whose cells hold several paragraphs is a page laid out in
    columns, and those are read one cell after another.
    """
    for tr in tbl.findall(f"{_W}tr"):
        cells: list[list[str]] = []
        for tc in tr.findall(f"{_W}tc"):
            cell: list[str] = []
            for child in tc:
                _walk(child, rels, cell)
            cells.append([c for c in cell if c.strip()])
        filled = [c for c in cells if c]
        if not filled:
            continue
        if all(len(c) == 1 for c in filled):
            lines.append("\t".join(c[0].strip() for c in filled))
        else:
            for cell in filled:
                lines.extend(cell)
                lines.append("")


def _paragraph(p: ET.Element, rels: dict[str, str], lines: list[str]) -> str:
    """One paragraph's text. Text boxes anchored in it become their own lines."""
    parts: list[str] = []
    ppr = p.find(f"{_W}pPr")
    if ppr is not None and ppr.find(f"{_W}numPr") is not None:
        # A list item. Word draws the bullet from the numbering part rather
        # than writing it, and `extract` strips a leading bullet when it
        # matches a line, so writing one back costs nothing and keeps the
        # item looking like an item on the person's screen.
        parts.append("• ")
    _runs(p, rels, parts, lines)
    return "".join(parts).rstrip()


def _runs(el: ET.Element, rels: dict[str, str], parts: list[str], lines: list[str]) -> None:
    for child in el:
        tag = child.tag
        if tag in _SKIP:
            continue
        if tag == f"{_W}t":
            parts.append(child.text or "")
        elif tag in (f"{_W}tab", f"{_W}ptab"):
            parts.append("\t")
        elif tag in (f"{_W}br", f"{_W}cr"):
            parts.append("\n")
        elif tag == f"{_W}noBreakHyphen":
            parts.append("-")
        elif tag == f"{_W}hyperlink":
            inner: list[str] = []
            _runs(child, rels, inner, lines)
            shown = "".join(inner)
            parts.append(shown)
            target = rels.get(child.get(f"{_R}id") or "", "")
            if target and _worth_showing(target, shown):
                parts.append(f" ({_strip_mailto(target)})")
        elif tag == f"{_W}txbxContent":
            _walk(child, rels, lines)
        elif tag == f"{_MC}AlternateContent":
            _alternate(child, rels, lines)
        elif tag == f"{_W}p":
            # Only reachable through malformed nesting; read it as its own line.
            lines.append(_paragraph(child, rels, lines))
        else:
            _runs(child, rels, parts, lines)


def _strip_mailto(target: str) -> str:
    return target[7:] if target.lower().startswith("mailto:") else target


def _bare(url: str) -> str:
    return re.sub(r"^(https?://)?(www\.)?", "", url.strip().lower()).rstrip("/")


def _worth_showing(target: str, shown: str) -> bool:
    """Whether a link's address adds anything to the words it sits behind."""
    bare = _strip_mailto(target).strip()
    if not bare or bare.startswith("#"):
        return False
    return _bare(bare) not in _bare(shown)


# ════════════════════════════════════════════════════════════════════════
# Shared
# ════════════════════════════════════════════════════════════════════════


def _append_links(text: str, links: list[str]) -> str:
    """Addresses the text does not already show, under a `Links` heading.

    `Links` is one of `extract`'s section headings, so what lands here is read
    as links rather than as the tail of whatever section came last.
    """
    folded = text.lower()
    extra: list[str] = []
    for link in links:
        bare = _strip_mailto(link)
        key = _bare(bare)
        if not key or bare.startswith("#") or key in folded or bare in extra:
            continue
        extra.append(bare)
    if not extra:
        return text
    return text.rstrip() + "\n\nLinks\n" + "\n".join(extra)


#: Characters that carry no words: zero-width marks, the soft hyphen, the
#: byte-order mark, and the private-use area, which is where icon fonts put
#: the phone and envelope glyphs beside contact details.
_INVISIBLE: Final = re.compile("[­​-‍⁠﻿-]")
#: Bullet glyphs other than the ones `extract._BULLET` already knows, at the
#: start of a line, made into the one it does.
_BULLETS: Final = re.compile(
    "^([ \t]*)[●▪■◦‣⁃∙○❖➢►✓✔](?=\\s)",
    re.M,
)
_TRAILING_WS: Final = re.compile(r"[ \t]+$", re.M)
_RUNS_OF_SPACES: Final = re.compile(r"(?<=\S) {2,}(?=\S)")
_BLANK_RUNS: Final = re.compile(r"\n{3,}")


def tidy(text: str) -> str:
    """Make converted text read like typed text, without changing its words.

    NFKC folds what PDFs are full of and people never type — the `ﬁ`
    ligature, non-breaking and thin spaces, full-width digits — into the
    characters `extract` matches.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE.sub("", text)
    # Control characters other than tab and newline cannot be in a résumé a
    # person typed, and some PDFs emit them for unmapped glyphs.
    text = "".join(ch for ch in text if ch in "\t\n" or unicodedata.category(ch)[0] != "C")
    text = _BULLETS.sub(r"\1•", text)
    text = _TRAILING_WS.sub("", text)
    text = _RUNS_OF_SPACES.sub(" ", text)
    text = _BLANK_RUNS.sub("\n\n", text)
    return text.strip()
