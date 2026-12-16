"""S1's PDF and Word upload: `margin.profile.document` and `POST /profile/document`.

Three groups, in the order a file meets them:

1. **What is refused, and that the refusal says what to do.** A converter
   that returned garbage for a scanned PDF would be worse than none: the
   garbage would extract into a profile and nothing downstream could tell.
2. **What is read, and in what order.** The two-column PDF is the case
   `profile.extract` says no rule set recovers from; the Word cases are the
   places templates hide a résumé's words — tables, text boxes, headers,
   hyperlinks.
3. **The route.** Auth, limits, statuses, that nothing is stored, and that
   the text it returns is text `POST /profile` reads into a real profile.
"""

from __future__ import annotations

import io
import zipfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.account import auth
from margin.app import app
from margin.profile import document
from margin.profile.document import DocumentError, convert, sniff, tidy
from tests.documents import (
    link,
    make_docx,
    make_pdf,
    p,
    part,
    right_aligned,
    table,
    text_box,
    text_width,
)

MAX = 200_000

#: A résumé's worth of lines, enough letters to clear `MIN_LETTERS`.
NAME = "Aarti Deshpande"
EXPERIENCE = [
    "EXPERIENCE",
    "Backend Engineer | Jodo | Mar 2023 - Present",
    "Moved billing from Stripe to Razorpay and wrote the webhook replay path.",
    "Software Engineering Intern | Zerodha | Jun 2022 - Aug 2022",
    "Built an internal reconciliation tool in Python.",
]
SIDEBAR = ["SKILLS", "Go, Python, TypeScript", "Kubernetes, Terraform, AWS", "EDUCATION", "IIT Bombay"]


def _column_pdf(*, interleave: bool) -> bytes:
    """A two-column page. With `interleave`, the content stream alternates
    between the columns line by line, which is what a naive text layer reads
    as one jumbled column."""
    head = [(72, 720, NAME), (72, 706, "aarti.deshpande@example.invalid")]
    left = [(40, 660 - 14 * i, t) for i, t in enumerate(SIDEBAR)]
    right = [(230, 660 - 14 * i, t) for i, t in enumerate(EXPERIENCE)]
    body = [x for pair in zip(left, right, strict=True) for x in pair] if interleave else left + right
    return make_pdf([head + body])


def _err(data: bytes) -> DocumentError:
    with pytest.raises(DocumentError) as info:
        convert(data, max_chars=MAX)
    return info.value


# ════════════════════════════════════════════════════════════════════════
# 1. Refusals
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.no_db
class TestSniff:
    def test_pdf_is_recognised_even_after_leading_junk(self) -> None:
        assert sniff(_column_pdf(interleave=False)) == "pdf"
        assert sniff(make_pdf([[(72, 700, "x")]], prefix=b"\x00junk-before-header\n")) == "pdf"

    def test_docx_is_recognised_by_content_not_name(self) -> None:
        assert sniff(make_docx(p("hello"))) == "docx"

    def test_legacy_doc_and_protected_docx_are_named_and_explained(self) -> None:
        err = _err(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512)
        assert err.code == "legacy_or_protected"
        assert ".docx or PDF" in err.detail

    @pytest.mark.parametrize(
        "data",
        [b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, b"plain words, not a document", b"{\\rtf1\\ansi hello}"],
    )
    def test_anything_else_is_unsupported(self, data: bytes) -> None:
        assert _err(data).code == "unsupported"

    def test_empty(self) -> None:
        assert _err(b"").code == "empty"

    def test_over_the_size_limit_is_refused_before_parsing(self) -> None:
        err = _err(b"%PDF-1.4\n" + b"0" * (document.MAX_UPLOAD_BYTES + 1))
        assert err.code == "too_large"


@pytest.mark.no_db
class TestPdfRefusals:
    def test_a_pdf_with_no_text_layer_is_a_scan_and_says_so(self) -> None:
        err = _err(make_pdf([[]]))
        assert err.code == "no_text"
        assert "scanned" in err.detail

    def test_a_damaged_pdf_is_refused_not_guessed_at(self) -> None:
        assert _err(b"%PDF-1.4\nthis is not a pdf body at all\n%%EOF").code == "corrupt"

    def test_a_password_protected_pdf_is_named(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Building an encrypted PDF needs an RC4/AES writer this suite does
        # not have; what is under test is the mapping, so the parser raises
        # what pdfminer raises for a missing user password.
        from pdfminer import pdfdocument

        def locked(*_a: object, **_k: object) -> None:
            raise pdfdocument.PDFPasswordIncorrect

        monkeypatch.setattr(pdfdocument, "PDFDocument", locked)
        err = _err(_column_pdf(interleave=False))
        assert err.code == "protected"
        assert "password" in err.detail

    def test_fonts_that_map_to_nothing_are_refused(self) -> None:
        # Helvetica always maps, so a PDF this suite can build never produces
        # the placeholder wholesale; the decision is tested where it is made.
        garbage = " ".join(f"(cid:{n})" for n in range(80)) + " ok"
        with pytest.raises(DocumentError) as info:
            document.strip_unmapped(garbage, [])
        assert info.value.code == "unmapped_fonts"

    def test_a_few_unmapped_glyphs_are_dropped_with_a_warning(self) -> None:
        # Through the real path: the literal placeholder in the text layer is
        # what pdfminer emits for an unmapped glyph.
        pdf = make_pdf([[(72, 700, NAME), (72, 686, "Engineer (cid:12) at Jodo, building billing systems")]])
        out = convert(pdf, max_chars=MAX)
        assert "(cid:" not in out.text
        assert any("could not be read" in w for w in out.warnings)


@pytest.mark.no_db
class TestDocxRefusals:
    def test_a_doctype_is_refused_so_entities_never_expand(self) -> None:
        bomb = (
            '<?xml version="1.0"?><!DOCTYPE lol [<!ENTITY a "aaaaaaaaaa">'
            '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
            + part("document", "<w:body><w:p><w:r><w:t>&b;</w:t></w:r></w:p></w:body>")
            .split("?>", 1)[1]
        )
        assert _err(make_docx("", raw_document=bomb)).code == "unsupported"

    def test_a_doctype_spelled_in_utf16_is_refused_too(self) -> None:
        """A byte scan for `<!DOCTYPE` misses it in UTF-16, and expat would
        honour the prolog's encoding. Word only writes UTF-8."""
        bomb = (
            '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE x [<!ENTITY a "aaaa">]>'
            '<w:document xmlns:w="urn:x"><w:body><w:p><w:r><w:t>&a;</w:t></w:r></w:p></w:body></w:document>'
        ).encode("utf-16")
        assert b"<!DOCTYPE" not in bomb
        assert _err(make_docx("", raw_document=bomb)).code == "unsupported"

    def test_a_part_that_expands_past_the_ceiling_is_refused(self) -> None:
        # ~21 MB of one character deflates to a few kB: a zip bomb in miniature.
        huge = part("document", "<w:body>" + " " * (document.MAX_PART_BYTES + 1) + "</w:body>")
        data = make_docx("", raw_document=huge)
        assert len(data) < 200_000
        assert _err(data).code == "too_large"

    def test_a_zip_that_is_not_word(self) -> None:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zf:
            zf.writestr("xl/workbook.xml", "<workbook/>")
        assert _err(out.getvalue()).code == "unsupported"

    def test_an_odt_is_named(self) -> None:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zf:
            zf.writestr("mimetype", "application/vnd.oasis.opendocument.text")
            zf.writestr("content.xml", "<office:document-content/>")
        err = _err(out.getvalue())
        assert err.code == "unsupported"
        assert ".odt" in err.detail

    def test_malformed_xml_is_corrupt(self) -> None:
        assert _err(make_docx("", raw_document="<w:document><unclosed>")).code == "corrupt"

    def test_a_docx_with_almost_no_words(self) -> None:
        assert _err(make_docx(p("Hi"))).code == "no_text"


# ════════════════════════════════════════════════════════════════════════
# 2. Reading
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.no_db
class TestPdf:
    def test_a_two_column_page_reads_one_column_then_the_other(self) -> None:
        """`extract`'s named failure. The content stream alternates between
        the columns; the text must not."""
        out = convert(_column_pdf(interleave=True), max_chars=MAX)
        lines = out.text.splitlines()
        sidebar = [lines.index(t) for t in SIDEBAR]
        main = [lines.index(t) for t in EXPERIENCE]
        assert sidebar == sorted(sidebar) and main == sorted(main)
        assert sidebar == list(range(sidebar[0], sidebar[0] + len(SIDEBAR))), out.text
        assert main == list(range(main[0], main[0] + len(EXPERIENCE))), out.text
        assert out.format == "pdf" and out.pages == 1 and out.pages_total == 1

    def test_a_link_behind_a_word_is_recovered_under_a_links_heading(self) -> None:
        pdf = make_pdf(
            [[(72, 720, NAME), *[(72, 690 - 14 * i, t) for i, t in enumerate(EXPERIENCE)], (72, 600, "LinkedIn")]],
            links=[
                ((72, 598, 130, 610), "https://www.linkedin.com/in/aartid"),
                ((72, 598, 130, 610), "mailto:aarti@example.invalid"),
            ],
        )
        tail = convert(pdf, max_chars=MAX).text.split("\n\nLinks\n", 1)[1].splitlines()
        assert tail == ["https://www.linkedin.com/in/aartid", "aarti@example.invalid"]

    def test_a_link_the_text_already_shows_is_not_repeated(self) -> None:
        pdf = make_pdf(
            [[(72, 720, NAME), *[(72, 690 - 14 * i, t) for i, t in enumerate(EXPERIENCE)], (72, 600, "github.com/aartid")]],
            links=[((72, 598, 200, 610), "https://github.com/aartid/")],
        )
        assert "\nLinks\n" not in convert(pdf, max_chars=MAX).text

    def test_pages_past_the_cap_are_not_read_and_the_person_is_told(self) -> None:
        pages = [[(72, 700, f"Page {n} of a very long curriculum vitae with many words")] for n in range(1, 13)]
        out = convert(make_pdf(pages), max_chars=MAX)
        assert out.pages == document.MAX_PAGES
        assert out.pages_total == 12
        assert "Page 10 " in out.text and "Page 11 " not in out.text
        assert any("first 10 of 12 pages" in w for w in out.warnings)


@pytest.mark.no_db
class TestDocx:
    def test_paragraphs_bullets_and_line_breaks(self) -> None:
        out = convert(
            make_docx(
                p(NAME)
                + p("Backend Engineer | Jodo | Mar 2023 - Present")
                + p("Moved billing from Stripe to Razorpay", bullet=True)
                + p("<w:r><w:t>Go</w:t><w:tab/><w:t>Python</w:t><w:br/><w:t>Kubernetes</w:t></w:r>")
            ),
            max_chars=MAX,
        )
        assert out.text.splitlines() == [
            NAME,
            "Backend Engineer | Jodo | Mar 2023 - Present",
            "• Moved billing from Stripe to Razorpay",
            "Go\tPython",
            "Kubernetes",
        ]
        assert out.format == "docx" and out.pages is None

    def test_a_hyperlinks_address_is_shown_when_the_words_hide_it(self) -> None:
        out = convert(
            make_docx(
                p(NAME)
                + p(link("LinkedIn", "rId7"), " · ", link("aarti@example.invalid", "rId8"))
                + p("Backend Engineer at Jodo, moving billing to Razorpay."),
                links={"rId7": "https://www.linkedin.com/in/aartid", "rId8": "mailto:aarti@example.invalid"},
            ),
            max_chars=MAX,
        )
        assert "LinkedIn (https://www.linkedin.com/in/aartid) · aarti@example.invalid\n" in out.text

    def test_a_row_of_short_cells_is_one_line_and_a_row_of_long_cells_is_read_cell_by_cell(self) -> None:
        out = convert(
            make_docx(
                p(NAME)
                + table(
                    [p("Mar 2023 - Present"), p("Jodo"), p("Backend Engineer")],
                    [p("SKILLS") + p("Go, Python"), p("EXPERIENCE") + p("Moved billing to Razorpay")],
                )
            ),
            max_chars=MAX,
        )
        lines = [line for line in out.text.splitlines() if line]
        assert lines == [
            NAME,
            "Mar 2023 - Present\tJodo\tBackend Engineer",
            "SKILLS",
            "Go, Python",
            "EXPERIENCE",
            "Moved billing to Razorpay",
        ]

    def test_a_text_box_is_read_once_not_twice(self) -> None:
        out = convert(
            make_docx(p(NAME) + p(text_box(p("Sidebar: Kubernetes, Terraform, AWS"))) + p("Backend Engineer at Jodo")),
            max_chars=MAX,
        )
        assert out.text.count("Sidebar: Kubernetes") == 1

    def test_header_first_without_repeats_and_footer_without_page_numbers(self) -> None:
        out = convert(
            make_docx(
                p(NAME) + p("Backend Engineer at Jodo, moving billing to Razorpay."),
                headers=[p(NAME) + p("+91 98765 43210 | Pune"), p("+91 98765 43210 | Pune")],
                footers=[p("Page 1 of 2"), p("3"), p("References on request")],
            ),
            max_chars=MAX,
        )
        lines = [line for line in out.text.splitlines() if line]
        assert lines[0] == "+91 98765 43210 | Pune"
        assert lines.count(NAME) == 1 and lines.count("+91 98765 43210 | Pune") == 1
        assert lines[-1] == "References on request"
        assert not any(line.startswith("Page 1") or line == "3" for line in lines)

    def test_tracked_deletions_and_field_codes_are_not_words(self) -> None:
        out = convert(
            make_docx(
                p(NAME)
                + p(
                    "<w:r><w:t>Backend Engineer at </w:t></w:r>"
                    "<w:del><w:r><w:delText>Flipkart</w:delText></w:r></w:del>"
                    "<w:ins><w:r><w:t>Jodo</w:t></w:r></w:ins>"
                    '<w:r><w:instrText> HYPERLINK "https://x.invalid" </w:instrText></w:r>'
                    "<w:r><w:t>, billing and payments.</w:t></w:r>"
                )
            ),
            max_chars=MAX,
        )
        assert "Backend Engineer at Jodo, billing and payments." in out.text
        assert "Flipkart" not in out.text and "HYPERLINK" not in out.text


@pytest.mark.no_db
class TestTidy:
    def test_folds_what_pdfs_emit_and_people_never_type(self) -> None:
        raw = "Proﬁcient in Go  aarti@example.invalid​\r\n● Kubernetes\x07\n\n\n\nEnd   here  "
        assert tidy(raw) == "Proficient in Go aarti@example.invalid\n• Kubernetes\n\nEnd here"

    def test_a_hyphen_at_a_line_end_is_left_alone(self) -> None:
        # "full-\nstack" and "Kuber-\nnetes" look the same; joining either is
        # a guess that rewrites the person's words.
        assert tidy("full-\nstack") == "full-\nstack"


#: A résumé's right-hand column: each row's dates set flush right, so they
#: start at different places and end at the same one.
RIGHT = 560.0


@pytest.mark.no_db
class TestRightHandColumn:
    """Dates and link labels set flush right go back under their own rows.

    pdfminer makes the right-hand fragment of a row a box of its own and
    orders it after the left-hand column, so a real résumé read as two
    schools followed by two date ranges, four achievements followed by four
    `2026`s, and a project's `[GitHub]` under the next section's heading.
    """

    @staticmethod
    def _page(rows_gap: float) -> bytes:
        top = 600.0
        left = [
            "EDUCATION",
            "Fergusson College",
            "B.Sc in Physics",
            "Modern Polytechnic",
            "Diploma in Electronics",
        ]
        lines = [(72.0, 720.0, NAME), (72.0, 706.0, "aarti.deshpande@example.invalid")]
        lines += [(36.0, top - rows_gap * i, t) for i, t in enumerate(left)]
        lines += [
            right_aligned(RIGHT, top - rows_gap * 1, "2019 - 2022"),
            right_aligned(RIGHT, top - rows_gap * 2, "Pune, Maharashtra"),
            right_aligned(RIGHT, top - rows_gap * 3, "2016 - 2019"),
            right_aligned(RIGHT, top - rows_gap * 4, "Nashik"),
        ]
        return make_pdf([lines])

    @pytest.mark.parametrize("rows_gap", [30.0, 14.0], ids=["spread-out", "consecutive-rows"])
    def test_each_date_follows_the_row_it_sits_on(self, rows_gap: float) -> None:
        lines = convert(self._page(rows_gap), max_chars=MAX).text.splitlines()
        at = lines.index("EDUCATION")
        assert lines[at : at + 9] == [
            "EDUCATION",
            "Fergusson College",
            "2019 - 2022",
            "B.Sc in Physics",
            "Pune, Maharashtra",
            "Modern Polytechnic",
            "2016 - 2019",
            "Diploma in Electronics",
            "Nashik",
        ]

    def test_a_year_returns_to_a_title_that_names_a_year_itself(self) -> None:
        """`TASE-CLP | ICETCI 2026 — Accepted` is short and dated, and an
        indented line below it happened to end where it ends, so it looked
        like a right-aligned fragment too. It has nothing to its left and
        cannot move, and it must still be the row its own `2026` goes back to.
        """
        title = "Hackfest 2026 Finalist"
        title_end = 36.0 + text_width(title)
        lines = [
            (72.0, 720.0, NAME),
            (36.0, 640.0, "ACHIEVEMENTS"),
            (36.0, 613.0, title),
            # Indented, and ending exactly where the title ends.
            right_aligned(title_end, 600.0, "Won the data round."),
            (36.0, 573.0, "Odoo Hackathon Finalist"),
            right_aligned(RIGHT, 613.0, "2026"),
            right_aligned(RIGHT, 573.0, "2024 - 2025"),
        ]
        out = convert(make_pdf([lines]), max_chars=MAX).text.splitlines()
        at = out.index("ACHIEVEMENTS")
        assert out[at : at + 6] == [
            "ACHIEVEMENTS",
            title,
            "2026",
            "Won the data round.",
            "Odoo Hackathon Finalist",
            "2024 - 2025",
        ], out

    def test_a_link_label_returns_to_its_project(self) -> None:
        """Printed after a run of spaces at the end of the project's last
        line, which pdfminer counts in the label's `x0`."""
        lines = convert(
            make_pdf(
                [
                    [
                        (72, 720, NAME),
                        (36, 660, "PROJECTS"),
                        (36, 646, "Ledgerline | Python, FastAPI"),
                        (54, 632, "Matched bank statements against invoices."),
                        (300, 632, "                    [GitHub]"),
                        (36, 610, "EXPERIENCE"),
                        *[(36, 596 - 14 * i, t) for i, t in enumerate(EXPERIENCE[1:])],
                    ]
                ]
            ),
            max_chars=MAX,
        ).text.splitlines()
        at = lines.index("Matched bank statements against invoices.")
        assert lines[at + 1] == "[GitHub]"
        assert lines[at + 2] == "EXPERIENCE"

    def test_a_right_hand_sidebar_is_left_where_it_is(self) -> None:
        """The guard `boxes_flow` exists for, on the other side of the page.
        A sidebar is left-aligned, so its dates share a left edge, not a right
        one, and it reads after the main column, whole."""
        sidebar = ["EDUCATION", "IIT Bombay", "2018 - 2022", "SKILLS", "Go, Python"]
        main = [(40.0, 660 - 14 * i, t) for i, t in enumerate(EXPERIENCE)]
        side = [(400.0, 660 - 14 * i, t) for i, t in enumerate(sidebar)]
        lines = convert(make_pdf([[(72, 720, NAME), *main, *side]]), max_chars=MAX).text.splitlines()
        main_at = [lines.index(t) for t in EXPERIENCE]
        side_at = [lines.index(t) for t in sidebar]
        assert main_at == list(range(main_at[0], main_at[0] + len(EXPERIENCE)))
        assert side_at == list(range(side_at[0], side_at[0] + len(sidebar)))


@pytest.mark.no_db
def test_text_past_the_resume_ceiling_is_cut_with_a_warning() -> None:
    out = convert(make_docx(p(NAME) + p("word " * 400)), max_chars=500)
    assert out.truncated and len(out.text) <= 500
    assert any("first 500 characters" in w for w in out.warnings)


# ════════════════════════════════════════════════════════════════════════
# 3. The route
# ════════════════════════════════════════════════════════════════════════

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def signed_in(client, session: Session):
    link_ = auth.request_link(session, "upload@example.invalid")
    session.commit()
    assert client.get("/auth/callback", params={"token": link_.token}).status_code == 200
    return client


def _resume_docx() -> bytes:
    return make_docx(
        p(NAME)
        + p("aarti.deshpande@example.invalid | +91 98765 43210 | github.com/aartid")
        + p("EXPERIENCE")
        + p("Backend Engineer | Jodo | Mar 2023 - Present")
        + p("Moved billing from Stripe to Razorpay and wrote the webhook replay path.", bullet=True)
        + p("Software Engineering Intern | Zerodha | Jun 2022 - Aug 2022")
        + p("EDUCATION")
        + p("B.Tech in Computer Science, Indian Institute of Technology Bombay, 2018 - 2022")
        + p("TECHNICAL SKILLS")
        + p("Languages: Go, Python, TypeScript")
    )


def test_signed_out_is_refused(client) -> None:
    response = client.post("/profile/document", content=_resume_docx(), headers={"Content-Type": DOCX_TYPE})
    assert response.status_code == 401


def test_a_word_resume_becomes_text_and_nothing_is_stored(signed_in, session: Session) -> None:
    before = session.execute(text("SELECT count(*) FROM profile")).scalar_one()
    response = signed_in.post(
        "/profile/document", content=_resume_docx(), headers={"Content-Type": DOCX_TYPE}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["format"] == "docx"
    assert body["discarded"] is True
    assert body["text"].startswith(NAME + "\n")
    assert body["characters"] == len(body["text"])
    assert set(body) >= {"text", "format", "pages", "pages_total", "characters", "truncated", "warnings", "trace_id"}
    assert session.execute(text("SELECT count(*) FROM profile")).scalar_one() == before


def test_the_returned_text_reads_into_a_real_profile(signed_in) -> None:
    """The point of the route: what it returns is what `POST /profile` reads,
    and it reads into fields, not into an empty profile."""
    converted = signed_in.post(
        "/profile/document", content=_column_pdf(interleave=True), headers={"Content-Type": "application/pdf"}
    ).json()
    response = signed_in.post(
        "/profile",
        json={"resume_text": converted["text"]},
        headers={"Idempotency-Key": "document-to-profile-01"},
    )
    assert response.status_code == 201, response.text
    read = {(f["kind"], f["value"]) for f in response.json()["read"]["fields"]}
    kinds = {kind for kind, _ in read}
    assert {"name", "email", "employer", "skill"} <= kinds, read
    assert ("employer", "Jodo") in read


def test_the_content_type_is_ignored_and_the_bytes_decide(signed_in) -> None:
    response = signed_in.post(
        "/profile/document", content=_resume_docx(), headers={"Content-Type": "application/pdf"}
    )
    assert response.status_code == 200
    assert response.json()["format"] == "docx"


@pytest.mark.parametrize(
    ("data", "status", "code"),
    [
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, 415, "unsupported"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64, 415, "legacy_or_protected"),
        (b"%PDF-1.4\nnot a body\n%%EOF", 422, "corrupt"),
        (b"", 422, "empty"),
    ],
)
def test_refusals_are_problem_documents_with_a_stable_code(signed_in, data: bytes, status: int, code: str) -> None:
    response = signed_in.post("/profile/document", content=data, headers={"Content-Type": "application/octet-stream"})
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["X-Document-Refusal"] == code
    assert response.json()["detail"]


def test_an_oversized_upload_is_413_without_being_read(signed_in) -> None:
    response = signed_in.post(
        "/profile/document",
        content=b"%PDF-1.4\n" + b"0" * (document.MAX_UPLOAD_BYTES + 10),
        headers={"Content-Type": "application/pdf"},
    )
    assert response.status_code == 413
    assert response.headers["X-Document-Refusal"] == "too_large"


def test_it_is_rate_limited_per_user(signed_in) -> None:
    from margin import perimeter

    limit = perimeter.BUDGETS["document_user"].limit
    data = _resume_docx()
    for _ in range(limit):
        assert signed_in.post("/profile/document", content=data).status_code == 200
    refused = signed_in.post("/profile/document", content=data)
    assert refused.status_code == 429
    assert refused.headers["Retry-After"]
