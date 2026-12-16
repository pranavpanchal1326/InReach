"""M5 — the extractor, and the one invariant everything downstream rests on.

The invariant is §5.1's: **every field is bound to the text that produced
it**, as a `(start, end)` offset pair into the document the person uploaded.
That is what makes S1's correction screen possible — a person cannot confirm a
field they cannot see the origin of — and it is what `profile.store` stores in
place of the résumé body.

An offset is a silent thing to get wrong. A field whose span is off by two
characters still looks right in a test that only reads `value`, and it shows
up for the first time as a highlight landing on the wrong word in a screen
that nobody has built yet. So the first test here asserts the span rather
than the value, over every field the fixture produces, and `test_crlf_`
asserts it again over the same document with Windows line endings — the single
most likely way for an offset to shift, because every `\\n` the extractor
counted is two characters in the file the person actually uploaded.
"""

from __future__ import annotations

import hashlib

import pytest

from margin.profile import skills
from margin.profile.extract import FIELD_KINDS, extract_resume
from tests.world import RESUME


def test_every_span_holds_its_own_quote() -> None:
    """§5.1's invariant, over every field, at once.

    This is the test that makes the rest of M5 trustworthy. `_emit` refuses to
    produce a field whose span does not hold its quote, so a regression here
    is not a wrong highlight — it is a field that should have been dropped and
    was not, which means `_emit` stopped being the chokepoint.
    """
    ex = extract_resume(RESUME)
    assert ex.fields, "the fixture résumé must extract something"
    for field in ex.fields:
        start, end = field.span
        assert 0 <= start < end <= len(RESUME), f"{field.kind} span out of bounds"
        assert RESUME[start:end] == field.quote, f"{field.kind}: span does not hold quote"
        assert field.kind in FIELD_KINDS
        assert 0.0 < field.confidence <= 1.0


def test_crlf_shifts_no_offset() -> None:
    r"""The same document with `\r\n`: same values, and every span still holds.

    `_lines` walks the string rather than using `splitlines()` for exactly
    this reason. `splitlines()` discards the separator, so the obvious
    implementation — enumerate the lines, track a running offset, add
    `len(line) + 1` — drifts by one character per line on a CRLF document and
    the drift is cumulative. By the skills section it is a dozen characters,
    which is a highlight landing on the wrong line.
    """
    crlf = RESUME.replace("\n", "\r\n")
    a, b = extract_resume(RESUME), extract_resume(crlf)

    assert [(f.kind, f.value) for f in a.fields] == [(f.kind, f.value) for f in b.fields]
    for field in b.fields:
        start, end = field.span
        assert crlf[start:end] == field.quote, f"{field.kind}: CRLF shifted the span"


def test_the_dateless_role_is_unsure_and_not_dropped() -> None:
    """The fixture's `Platform Engineer` line has no date range.

    `_experience` anchors on the date range, so this line cannot be parsed
    with the confidence the others get. The §5.1 answer is neither to drop it
    (the person did hold the job) nor to assert it (the extractor does not
    know the employer or the dates), but to emit it `unsure` and let S1 ask.

    A fixture the extractor handled perfectly would never exercise this path,
    which is why `tests.world.RESUME` contains the line on purpose.
    """
    ex = extract_resume(RESUME)
    unsure = ex.unsure
    assert unsure, "the dateless role must survive as an unsure field"
    assert any("Platform Engineer" in f.quote for f in unsure)
    for field in unsure:
        assert field.confidence < 1.0
        start, end = field.span
        assert RESUME[start:end] == field.quote


def test_a_skills_label_is_not_a_skill() -> None:
    """`Languages: Go, Python` yields three skills, not four.

    `Languages` reads exactly like a skill to a comma splitter, and a profile
    that claims it would put it into `capability_fit`'s intersection, where it
    would match nothing and dilute the denominator — a silent score penalty
    for having a well-organised résumé.
    """
    ex = extract_resume(RESUME)
    values = {f.value for f in ex.by_kind("skill")}
    assert {"go", "python", "typescript", "kubernetes", "terraform"} <= values
    assert "languages" not in values
    assert "infra" not in values
    assert "technical skills" not in values


def test_contacts_and_name_come_from_the_header() -> None:
    ex = extract_resume(RESUME)
    assert [f.value for f in ex.by_kind("name")] == ["Aarti Deshpande"]
    assert [f.value for f in ex.by_kind("email")] == ["aarti.deshpande@example.invalid"]
    assert ex.by_kind("phone"), "a phone number is a field S1 shows for correction"
    assert any("github.com" in f.value for f in ex.by_kind("link"))


def test_employers_and_education_are_separated_by_section() -> None:
    ex = extract_resume(RESUME)
    employers = {f.value for f in ex.by_kind("employer")}
    assert {"Jodo", "Zerodha"} <= employers
    # The institution belongs to education, and must not have been read as an
    # employer — `warrant` counts a shared employer as a signal, and an
    # institution counted as one would fire on every alumnus of the same
    # college, which is a different claim than the one §7.7 is making.
    assert not any("Institute" in e for e in employers)
    assert any("Institute of Technology" in f.value for f in ex.by_kind("institution"))
    assert ex.by_kind("degree")


def test_the_document_does_not_survive_extraction() -> None:
    """`digest` is the résumé's hash, and the body is nowhere in the payload.

    `profile.store` writes `as_dict()` and nothing else, so this assertion is
    what makes "the résumé is discarded" true rather than intended. The quotes
    survive, because they are the evidence §5.1 requires; the document does
    not, because a field's quote is bounded by the field.
    """
    ex = extract_resume(RESUME)
    assert ex.digest == "sha256:" + hashlib.sha256(RESUME.encode()).hexdigest()

    payload = repr(ex.as_dict())
    # Every quote is short. The test is that no *paragraph* survived: pick the
    # longest line of the résumé and assert it is not in the payload.
    longest = max(RESUME.splitlines(), key=len).strip()
    assert longest not in payload
    assert len(longest) > 40, "the fixture must contain a line long enough to matter"


def test_an_empty_document_extracts_nothing_and_says_so() -> None:
    ex = extract_resume("")
    assert ex.fields == ()
    assert ex.characters == 0
    assert ex.digest.startswith("sha256:")


def test_an_unknown_skill_passes_through_rather_than_vanishing() -> None:
    """ADR-0001's consequence, asserted.

    `SKILL_ALIASES` is hand-built, so it is permanently incomplete. The
    decision recorded there is that an unrecognised token is casefolded and
    kept, not dropped: a person whose stack is a 2026 framework the table has
    never heard of still gets a profile that says so.
    """
    assert skills.normalise_skill("  ZigLang  ") == "ziglang"
    assert skills.normalise_skill("Postgres") == skills.normalise_skill("PostgreSQL")
    assert skills.normalise_skill("") == ""
    assert skills.skill_set("Go, Golang, go") == frozenset({"go"})


def test_a_wall_of_text_is_flagged_rather_than_mis_parsed() -> None:
    """A two-column PDF pasted as text has no line structure to anchor on.

    The extractor cannot section it, so it says so. `layout_warning` is what
    S1 shows instead of a confident wrong answer, and it exists because the
    alternative — extracting a handful of fields with plausible spans from
    scrambled text — is the failure mode a person cannot detect by reading the
    correction screen.
    """
    wall = " ".join(RESUME.split())
    ex = extract_resume(wall)
    assert ex.layout_warning, "a single-line document must raise the layout warning"
    for field in ex.fields:
        start, end = field.span
        assert wall[start:end] == field.quote


#: Three ordinary layouts a browser pass of S1 found the extractor mangling.
BRACKETED = """\
Aarav Mehta
Bengaluru, India

Experience
Software Engineer, Razorpay (2022 - 2025)
Built the payouts reconciliation service in Go and Postgres.

Software Engineering Intern, Swiggy (2021)
Worked on delivery ETA prediction with Python and Kafka.

Education
B.Tech in Computer Science, IIT Bombay (2018 - 2022)
"""


def test_bracketed_dates_leave_no_brackets_in_the_employer() -> None:
    """`Razorpay (2022 - 2025)` is the employer `Razorpay`, not `Razorpay ( )`.

    The date range is blanked to keep offsets, and the brackets around it
    used to survive as part of the name, which would then be written into a
    letter as the place the person worked.
    """
    ex = extract_resume(BRACKETED)
    employers = [f.value for f in ex.by_kind("employer")]
    assert "Razorpay" in employers
    assert not any("(" in e or ")" in e for e in employers)
    for field in ex.fields:
        start, end = field.span
        assert BRACKETED[start:end] == field.quote


def test_a_single_year_is_a_position_and_keeps_its_employer() -> None:
    """`Software Engineering Intern, Swiggy (2021)` has a year, not a range.

    It used to fall through to the dateless path: one `unsure` role holding
    the whole line, and no employer. A single year on a line that reads as a
    title is the position's date.
    """
    ex = extract_resume(BRACKETED)
    assert "Swiggy" in {f.value for f in ex.by_kind("employer")}
    assert "Software Engineering Intern" in {f.value for f in ex.by_kind("role")}
    assert "2021" in {f.value for f in ex.by_kind("employment_period")}
    assert not any("Swiggy" in f.quote for f in ex.unsure)


def test_a_bracketed_range_does_not_cut_the_institution() -> None:
    """The ` - ` inside `(2018 - 2022)` is not a clause separator."""
    ex = extract_resume(BRACKETED)
    assert [f.value for f in ex.by_kind("institution")] == ["IIT Bombay"]


@pytest.mark.parametrize(
    ("raw", "skill"),
    [
        ("Tools & Cloud: Docker", "docker"),
        ("Frameworks: React", "react"),
        ("Databases:  Postgres", "postgresql"),
        # A colon with no space after it is part of a name, and stays.
        ("node:alpine", "node:alpine"),
    ],
)
def test_a_second_lists_label_left_on_its_first_value_is_dropped(raw: str, skill: str) -> None:
    """A PDF's text can put two labelled lists on one line ("Tailwind CSS
    Tools & Cloud: Docker, Git"): the line-start label is dropped by the
    extractor, and the second one was kept as "tools & cloud: docker", so
    the ranker never saw Docker. Fixed where every skill is read, so a
    résumé already stored is repaired too."""
    assert skills.normalise_skill(raw) == skill


#: Two shapes a real PDF résumé produced, as `POST /profile/document` now
#: returns them: a title that ends in a full stop over its own dates, and a
#: link label left on a line of its own at the end of a project.
PUNCTUATED = """Meera Kulkarni
meera.kulkarni@example.invalid

PROJECTS
Ledgerline Reconciliation Engine | Python, FastAPI, PostgreSQL
• Matched bank statements against invoices with a rules engine.
[GitHub]
Tideway Offline Notes App | TypeScript, React
• Synced notes between devices without a server.
Demo

EXPERIENCE
Northwind Analytics Pvt. Ltd. | Data Engineering Intern.
Jun 2025 – Aug 2025
• Wrote the nightly load that replaced a spreadsheet.
"""


def test_a_title_ending_in_a_full_stop_keeps_its_employer_and_role() -> None:
    """The full stop after `Intern` made the line fail the title test, so the
    date range below it was read as a position of its own: a period with no
    employer and no role. A line that is not a bullet, with nothing but a date
    range under it, is a title however it is punctuated."""
    ex = extract_resume(PUNCTUATED)
    assert "Northwind Analytics Pvt. Ltd." in {f.value for f in ex.by_kind("employer")}
    # The role loses the closing full stop; the employer keeps its own.
    assert "Data Engineering Intern" in {f.value for f in ex.by_kind("role")}
    assert "Jun 2025 – Aug 2025" in {f.value for f in ex.by_kind("employment_period")}
    for field in ex.fields:
        start, end = field.span
        assert PUNCTUATED[start:end] == field.quote


def test_a_bullet_sentence_over_a_date_is_still_not_a_title() -> None:
    """The relaxation above is for title lines only. A bullet that names a
    role and ends in a full stop is a sentence about the job, and a date line
    under it does not make it one."""
    text = "EXPERIENCE\n• Mentored a junior software engineer.\n2023 - 2024\n"
    assert not extract_resume(text).by_kind("role")


@pytest.mark.parametrize("label", ["[GitHub]", "Demo", "(Code)", "[Live Demo]", "Repository"])
def test_a_link_label_in_a_projects_section_is_not_a_project(label: str) -> None:
    """`[GitHub]` marks where a project's link was. Read as a project name,
    it is the one artefact a letter could cite that the person never made."""
    text = PUNCTUATED.replace("Demo\n", f"{label}\n").replace("[GitHub]\n", f"{label}\n")
    names = {f.value for f in extract_resume(text).by_kind("artefact")}
    assert names == {"Ledgerline Reconciliation Engine", "Tideway Offline Notes App"}
