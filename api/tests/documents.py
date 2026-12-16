"""PDF and Word files built in memory, for `test_profile_document`.

Built rather than checked in, so every fixture's construction is readable in
the test that uses it: a two-column PDF is two lists of lines at two x
positions, not an opaque binary somebody exported from a word processor once.

The PDFs are minimal but valid — a catalog, a page tree, Helvetica, one
content stream per page and a correct cross-reference table — which is what
pdfminer needs to read them the way it reads a real export. The `.docx` files
carry only the parts Word itself requires to open one.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence

#: (x, y, text) in PDF points, origin bottom-left. A US Letter page is 612×792.
Line = tuple[float, float, str]


def _pdf_string(text: str) -> str:
    return "(" + text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"


def make_pdf(
    pages: Sequence[Sequence[Line]],
    *,
    links: Sequence[tuple[tuple[float, float, float, float], str]] = (),
    prefix: bytes = b"",
) -> bytes:
    """A PDF with one Helvetica text run per `Line`. `links` go on page one."""
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog = add(b"")  # filled in once the page tree's number is known
    pages_obj = add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    kids: list[int] = []
    for index, lines in enumerate(pages):
        ops = ["BT", "/F1 11 Tf"]
        for x, y, text in lines:
            ops.append(f"1 0 0 1 {x:.1f} {y:.1f} Tm {_pdf_string(text)} Tj")
        ops.append("ET")
        stream = "\n".join(ops).encode("cp1252")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        annots = b""
        if index == 0 and links:
            refs = []
            for (x0, y0, x1, y1), uri in links:
                refs.append(
                    add(
                        f"<< /Type /Annot /Subtype /Link /Rect [{x0} {y0} {x1} {y1}] "
                        f"/Border [0 0 0] /A << /S /URI /URI {_pdf_string(uri)} >> >>".encode()
                    )
                )
            annots = b" /Annots [" + b" ".join(b"%d 0 R" % r for r in refs) + b"]"
        kids.append(
            add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 612 792] "
                b"/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R%s >>"
                % (pages_obj, font, content, annots)
            )
        )
    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_obj
    objects[pages_obj - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        b" ".join(b"%d 0 R" % k for k in kids),
        len(kids),
    )

    out = io.BytesIO()
    out.write(prefix + b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell() - len(prefix))
        out.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")
    xref = out.tell() - len(prefix)
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        out.write(b"%010d 00000 n \n" % offset)
    out.write(
        b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
        % (len(objects) + 1, catalog, xref)
    )
    return out.getvalue()


def text_width(text: str) -> float:
    """`text`'s width in points, in Helvetica at the 11 pt `make_pdf` uses —
    the same metrics pdfminer measures the glyphs with. ASCII only: the table
    is keyed by character, and an en dash is not in it under its own name."""
    from pdfminer.fontmetrics import FONT_METRICS

    widths = FONT_METRICS["Helvetica"][1]
    return sum(widths[ch] for ch in text) * 11 / 1000


def right_aligned(x1: float, y: float, text: str) -> Line:
    """A `Line` whose text *ends* at `x1`, the way a résumé sets its dates.
    `make_pdf` places text by its left edge, so it is worked out here."""
    return (x1 - text_width(text), y, text)


# ════════════════════════════════════════════════════════════════════════
# Word
# ════════════════════════════════════════════════════════════════════════

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
WPS_NS = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    "</Types>"
)
_ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>'
)


def p(*runs: str, bullet: bool = False) -> str:
    """A paragraph. Each run is either plain text or pre-built run XML."""
    ppr = '<w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>' if bullet else ""
    body = "".join(
        r if r.startswith("<") else f'<w:r><w:t xml:space="preserve">{_esc(r)}</w:t></w:r>'
        for r in runs
    )
    return f"<w:p>{ppr}{body}</w:p>"


def link(text: str, rid: str) -> str:
    return f'<w:hyperlink r:id="{rid}"><w:r><w:t>{_esc(text)}</w:t></w:r></w:hyperlink>'


def table(*rows: Sequence[str]) -> str:
    """Each cell is paragraph XML (one or more `p(...)`)."""
    trs = "".join(
        "<w:tr>" + "".join(f"<w:tc>{cell}</w:tc>" for cell in row) + "</w:tr>" for row in rows
    )
    return f"<w:tbl>{trs}</w:tbl>"


def text_box(*paragraphs: str) -> str:
    """A text box the way Word writes one: a modern drawing and a VML copy."""
    inner = "".join(paragraphs)
    return (
        "<w:r><mc:AlternateContent>"
        '<mc:Choice Requires="wps"><w:drawing><wps:txbx>'
        f"<w:txbxContent>{inner}</w:txbxContent></wps:txbx></w:drawing></mc:Choice>"
        f"<mc:Fallback><w:pict><w:txbxContent>{inner}</w:txbxContent></w:pict></mc:Fallback>"
        "</mc:AlternateContent></w:r>"
    )


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def part(root: str, body: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:{root} xmlns:w="{W_NS}" xmlns:r="{R_NS}" xmlns:mc="{MC_NS}" xmlns:wps="{WPS_NS}">'
        f"{body}</w:{root}>"
    )


def _rels(links: dict[str, str]) -> str:
    items = "".join(
        f'<Relationship Id="{rid}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
        f'Target="{_esc(target)}" TargetMode="External"/>'
        for rid, target in links.items()
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{items}</Relationships>"
    )


def make_docx(
    body: str,
    *,
    links: dict[str, str] | None = None,
    headers: Sequence[str] = (),
    footers: Sequence[str] = (),
    raw_document: str | bytes | None = None,
    extra: dict[str, bytes] | None = None,
    omit_document: bool = False,
) -> bytes:
    """A `.docx` whose body is `body` (paragraph and table XML)."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES)
        zf.writestr("_rels/.rels", _ROOT_RELS)
        if not omit_document:
            zf.writestr(
                "word/document.xml",
                raw_document
                if raw_document is not None
                else part("document", f"<w:body>{body}</w:body>"),
            )
            zf.writestr("word/_rels/document.xml.rels", _rels(links or {}))
        for n, header in enumerate(headers, start=1):
            zf.writestr(f"word/header{n}.xml", part("hdr", header))
        for n, footer in enumerate(footers, start=1):
            zf.writestr(f"word/footer{n}.xml", part("ftr", footer))
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return out.getvalue()
