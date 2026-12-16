"""M11 — the sender is held to their résumé the way the recipient is held to facts.

`margin.generate.sender` closes the gap §7.8 left: claims about the recipient
were bound to facts, and claims about the sender were checked by nothing. Two
failures followed, both seen on the first real letters, and each has a test:

- **the true sentence was refused** ("I built NEMESIS" has a proper noun, so
  it looked like an unbound claim), and
- **an invented one passed** ("I've run kubernetes in production" has no
  capital the old regex could see).

The rest pin the measured fixes: a résumé naming scikit-learn supports
"machine learning", the recipient's own company name is not a claim about the
sender, a question's numbers are not claims, and a sign-off with a name that
is not the sender's is caught.
"""

from __future__ import annotations

from typing import Any

import pytest

from margin.generate import sender as sender_mod
from margin.generate.sender import Sender

pytestmark = pytest.mark.no_db


def _field(kind: str, value: str, start: int, *, status: str = "accepted") -> dict[str, Any]:
    return {"kind": kind, "value": value, "quote": value, "span": [start, start + len(value)], "status": status}


def _profile(*fields: dict[str, Any]) -> dict[str, Any]:
    return {"facts": {"fields": list(fields)}}


PROFILE = _profile(
    _field("name", "Rohan Mehta", 0),
    _field("email", "rohan@example.invalid", 20),
    _field("phone", "+91 98765 43210", 50),
    _field("role", "Backend Engineer", 100),
    _field("employer", "Ledgerly", 120),
    _field("employment_period", "2023 – Present", 140),
    _field("role", "SDE Intern", 200),
    _field("employer", "Kitecraft", 220),
    _field("artefact", "NEMESIS Event-Sourced Platform", 300),
    _field("artefact", "kafka-stream-replayer", 340),
    _field("skill", "Python", 400),
    _field("skill", "PostgreSQL", 410),
    _field("skill", "scikit-learn", 420),
    _field("skill", "Docker", 430),
    _field("skill", "Haskell", 440, status="removed"),
    _field("degree", "B.Tech Computer Science", 500),
    _field("institution", "VIT Pune", 530),
)


@pytest.fixture
def rohan() -> Sender:
    return sender_mod.from_profile(PROFILE).addressed_to("Meera Iyer", "Paylark")


# ── what the composer is told ─────────────────────────────────────────


def test_roles_are_paired_with_their_employer_and_period_in_order(rohan: Sender) -> None:
    assert rohan.roles == ("Backend Engineer at Ledgerly (2023 – Present)", "SDE Intern at Kitecraft")


def test_contact_details_never_reach_the_prompt_or_the_vocabulary(rohan: Sender) -> None:
    prompt = repr(rohan.as_prompt())
    assert "rohan@example" not in prompt and "98765" not in prompt
    assert "98765" not in rohan.vocabulary


def test_a_removed_field_is_not_the_senders(rohan: Sender) -> None:
    """S1's review is the sender's consent: a skill they removed is not theirs."""
    assert "haskell" not in rohan.skill_set
    assert rohan.unsupported("I write Haskell.") == ["Haskell"]


def test_empty_sections_are_left_out_so_the_model_is_not_invited_to_fill_them() -> None:
    bare = sender_mod.from_profile(_profile(_field("skill", "Python", 0)))
    # No `"name": None` either: a null was copied into letters as "None".
    # And the skill as the résumé writes it, not its canonical form.
    assert bare.as_prompt() == {"skills": ["Python"]}


def test_skills_and_projects_a_reason_names_come_first() -> None:
    reasons = [
        "Their Backend Engineer role asks for docker, and docker and postgresql are on your résumé.",
        "You built kafka-stream-replayer, which uses apache kafka.",
    ]
    s = sender_mod.from_profile(
        PROFILE,
        prefer_skills=sender_mod.skills_in_reasons(reasons),
        prefer_projects=sender_mod.projects_in_reasons(reasons),
    )
    assert s.skills[:2] == ("docker", "postgresql")
    assert s.projects[0] == "kafka-stream-replayer"


def test_the_sign_off_is_the_signature_then_the_first_name_then_nothing() -> None:
    assert sender_mod.from_profile(PROFILE).sign_off == "Rohan"
    assert sender_mod.from_profile(PROFILE, signature="  R. Mehta\nLedgerly ").sign_off == "R. Mehta\nLedgerly"
    assert sender_mod.from_profile(PROFILE, display_name="Ro Mehta").sign_off == "Ro"
    assert sender_mod.from_profile(_profile(_field("skill", "Python", 0))).sign_off is None


# ── which sentences are about the sender ──────────────────────────────


@pytest.mark.parametrize(
    ("sentence", "about"),
    [
        ("I built NEMESIS in Python.", True),
        ("My last role was at Ledgerly.", True),
        ("I saw you're hiring a backend engineer.", False),
        ("Could I walk you through it?", False),
        ("Paylark is hiring.", False),
    ],
)
def test_a_sentence_is_about_the_sender_when_it_is_first_person_and_addresses_nobody(
    sentence: str, about: bool
) -> None:
    assert Sender.is_about_sender(sentence) is about


# ── grounding ─────────────────────────────────────────────────────────


def test_the_true_sentence_is_supported(rohan: Sender) -> None:
    """Failure 1: this was refused for naming its own author's project."""
    assert rohan.unsupported("I built NEMESIS, an event-sourced platform, in Python and PostgreSQL.") == []


def test_an_invented_skill_is_caught_without_a_capital_letter(rohan: Sender) -> None:
    """Failure 2: no capital, so the old check never looked at it."""
    assert "kubernetes" in rohan.unsupported("I've run kubernetes in production for years.")


def test_an_invented_employer_and_number_are_caught(rohan: Sender) -> None:
    assert rohan.unsupported("I spent 6 years at Stripe.") == ["6", "Stripe"]


def test_a_tool_on_the_resume_supports_the_field_it_is_used_for(rohan: Sender) -> None:
    """Measured: four of six letters were refused for "machine learning" or
    "ML" on a résumé naming scikit-learn. The implication is one-way."""
    assert rohan.unsupported("I've done machine learning work, mostly ML pipelines.") == []
    plain = sender_mod.from_profile(_profile(_field("skill", "machine learning", 0)))
    assert plain.unsupported("I use scikit-learn daily.") == ["scikit-learn"]


def test_the_recipients_names_are_context_not_claims(rohan: Sender) -> None:
    assert rohan.unsupported("I'd like to build that at Paylark.") == []
    assert sender_mod.from_profile(PROFILE).unsupported("I'd like to build that at Paylark.") == ["Paylark"]


def test_a_questions_names_and_numbers_are_not_claims_but_its_skills_are(rohan: Sender) -> None:
    assert rohan.unsupported("Could I have 15 minutes on Thursday?") == []
    assert rohan.unsupported("Want someone who has run kubernetes?") == ["kubernetes"]


def test_a_project_name_is_not_a_claim_to_the_skill_inside_it(rohan: Sender) -> None:
    """`kafka-stream-replayer` mined as "apache kafka" refused the sender's own
    project. The name is theirs; Kafka as a skill still has to be on the
    résumé."""
    assert rohan.unsupported("I built kafka-stream-replayer last spring.") == []
    assert rohan.unsupported("I've run Kafka in production.") == ["apache kafka"]


def test_supports_needs_both_first_person_and_grounding(rohan: Sender) -> None:
    assert rohan.supports("I built kafka-stream-replayer.")
    assert not rohan.supports("I built Stripe Radar.")
    assert not rohan.supports("You built kafka-stream-replayer.")


# ── sign-offs ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("line", "impostors"),
    [
        ("Rohan", []),
        ("Best, Rohan", []),
        ("Best, Alex", ["Alex"]),
        ("Meera", ["Meera"]),  # the recipient's name, signed as the sender
        ("Hi Meera,", []),  # a greeting, not a sign-off
        ("Could we talk Thursday?", []),
        ("I built NEMESIS for Ledgerly last year.", []),  # too long to be a sign-off
    ],
)
def test_a_sign_off_with_someone_elses_name_is_caught(
    rohan: Sender, line: str, impostors: list[str]
) -> None:
    assert rohan.signs_as_someone_else(line) == impostors


def test_the_signature_is_the_senders_own_name() -> None:
    s = sender_mod.from_profile(PROFILE, signature="RM, Ledgerly")
    assert s.signs_as_someone_else("RM") == []


# ── words ─────────────────────────────────────────────────────────────


def test_words_of_splits_compounds_and_keeps_the_whole() -> None:
    assert sender_mod.words_of("Event-Sourced CI/CD, Node.js.") >= {
        "event-sourced", "event", "sourced", "ci", "cd", "node.js",
    }  # fmt: skip


# ── a project, or a job, is never tied to a skill ─────────────────────


@pytest.mark.parametrize(
    ("sentence", "tied"),
    [
        # From the first real letters: two true fields, one invented claim.
        ("I built NEMESIS, which uses Python and Docker.", ["docker", "python"]),
        ("I built the NEMESIS Event-Sourced Platform in PostgreSQL.", ["postgresql"]),
        ("At Ledgerly I shipped scikit-learn models.", ["scikit-learn"]),
        ("I worked at Kitecraft, where I used Docker.", ["docker"]),
    ],
)
def test_a_skill_in_the_clause_that_names_a_project_or_job_is_refused(
    rohan: Sender, sentence: str, tied: list[str]
) -> None:
    found = rohan.tied_to_work(sentence)
    assert [pair.split(" (with ")[0] for pair in found] == tied
    # Every skill in it is on the résumé: this is not `unsupported`'s to catch.
    assert rohan.unsupported(sentence) == []


@pytest.mark.parametrize(
    "sentence",
    [
        # The shape the prompt teaches: the project, then the skills on their own.
        "I built NEMESIS, and I work in Python and Docker.",
        "I built NEMESIS. I work in Python and PostgreSQL.",
        "I was a Backend Engineer at Ledgerly, and my main tools are Python and Docker.",
        # A skill inside the work's own name is that name, not a claim.
        "I built kafka-stream-replayer.",
        # What the ranker's own reason says ("You built kafka-stream-replayer,
        # which uses apache kafka"), a letter may say.
        "I built kafka-stream-replayer, which uses Kafka.",
        "I built NEMESIS, an event-sourced platform.",
        # No project or job named: a claim about the sender, checked elsewhere.
        "I work in Python and PostgreSQL.",
        # Not about the sender at all.
        "Could I show you how NEMESIS uses Python?",
    ],
)
def test_a_project_and_a_skill_in_separate_clauses_are_two_true_claims(
    rohan: Sender, sentence: str
) -> None:
    assert rohan.tied_to_work(sentence) == []


def test_employers_are_kept_by_name_for_the_check(rohan: Sender) -> None:
    assert rohan.employers == ("Ledgerly", "Kitecraft")


def test_the_prompts_example_letter_obeys_the_rule_it_teaches() -> None:
    """The example used to say "I built ledger-sync in Go and Postgres", which
    taught the model exactly the claim this check refuses."""
    from margin.generate import compose

    meera = Sender(
        name="Meera Iyer",
        projects=("ledger-sync",),
        skills=("go", "postgresql"),
        skill_set=frozenset({"go", "postgresql"}),
        vocabulary=frozenset({"meera", "iyer", "ledger-sync", "ledger", "sync", "go", "postgresql"}),
    )
    example = compose.SYSTEM_PROMPT.split("An example of the shape")[1]
    assert "I built ledger-sync, and I work in Go and Postgres." in example
    assert meera.tied_to_work("I built ledger-sync, and I work in Go and Postgres.") == []
    assert meera.tied_to_work("I built ledger-sync in Go and Postgres.") != []


@pytest.mark.parametrize(
    "sentence",
    [
        "My main tools are Python and Docker.",
        "At Ledgerly I shipped Python services.",
        "Recently I built NEMESIS.",
        "Most of my work is in Python.",
        "I built NEMESIS. Most of it is Python.",
    ],
)
def test_a_sentence_may_start_with_an_ordinary_word(rohan: Sender, sentence: str) -> None:
    """Every one of these was refused for its first word, so every sentence
    about the sender had to begin "I built" or "I worked on"."""
    assert rohan.unsupported(sentence) == []


@pytest.mark.parametrize(
    ("sentence", "invented"),
    [
        ("Stripe is where I learned Python.", ["Stripe"]),
        ("I built NEMESIS at Google.", ["Google"]),
        ("I worked At Stripe.", ["At", "Stripe"]),
    ],
)
def test_a_name_is_still_a_name_in_any_position(
    rohan: Sender, sentence: str, invented: list[str]
) -> None:
    assert rohan.unsupported(sentence) == invented


# ── skills, as the résumé writes them ─────────────────────────────────


def _skill(value: str, quote: str, start: int) -> dict[str, Any]:
    return {"kind": "skill", "value": value, "quote": quote, "span": [start, start + len(quote)], "status": "accepted"}


SPELLED = _profile(
    _field("artefact", "ledger-sync", 0),
    _skill("postgresql", "PostgreSQL", 20),
    _skill("retrieval augmented generation", "RAG", 40),
    # A second list's label, left on its first value by the PDF's text.
    _skill("tools & cloud: docker", "Tools & Cloud: Docker", 60),
    _skill("aws", "AWS", 90),
    _skill("node.js", "Node.js", 100),
    _skill("go", "Go", 110),
)


def test_the_prompt_shows_skills_as_the_resume_writes_them() -> None:
    """The first real letters said "I work in aws, backend, fullstack,
    node.js": the prompt showed the canonical forms, and the model copied
    them."""
    s = sender_mod.from_profile(SPELLED)
    assert s.skills == ("postgresql", "retrieval augmented generation", "docker", "aws", "node.js", "go")
    assert s.as_prompt()["skills"] == ["PostgreSQL", "RAG", "Docker", "AWS", "Node.js", "Go"]
    assert "docker" in s.skill_set and "tools & cloud: docker" not in s.skill_set
    assert s.unsupported("I work in AWS, PostgreSQL, RAG, Node.js and Docker.") == []


def test_a_reason_is_respelled_for_the_model_and_a_title_keeps_its_capitals() -> None:
    s = sender_mod.from_profile(SPELLED)
    reason = "Their Go Backend Engineer role asks for go and aws, and aws and postgresql are on your résumé."
    assert s.respell(reason) == (
        "Their Go Backend Engineer role asks for Go and AWS, and AWS and PostgreSQL are on your résumé."
    )
    # Only whole names: not inside a word, a hyphenated word or a dotted name.
    assert s.respell("awsome go-to-market work on node.js") == "awsome go-to-market work on Node.js"
    assert s.respell("") == "" and Sender(name=None).respell("aws") == "aws"


@pytest.mark.parametrize("sentence", ["I work in Python, Postgres and Sklearn.", "Postgres is most of my work."])
def test_a_short_form_of_a_resume_skill_is_supported(rohan: Sender, sentence: str) -> None:
    """Refused on real letters: the résumé says PostgreSQL and scikit-learn,
    and "Postgres" and "Sklearn" are how people write them."""
    assert rohan.unsupported(sentence) == []


def test_a_short_form_of_a_skill_not_on_the_resume_is_still_refused(rohan: Sender) -> None:
    missing = rohan.unsupported("I work in Postgres and K8s.")
    assert "Postgres" not in missing and "K8s" in missing



def test_a_one_word_employer_is_named_only_as_a_whole_word() -> None:
    meta = Sender(
        name=None,
        employers=("Meta", "Google"),
        skill_set=frozenset({"python", "google cloud"}),
        vocabulary=frozenset({"meta", "google", "cloud", "python"}),
    )
    assert meta.tied_to_work("I work with metadata pipelines in Python.") == []
    # Google named only inside the skill's own name is not a claim about Google.
    assert meta.tied_to_work("I work in Google Cloud.") == []
    assert meta.tied_to_work("At Meta I wrote Python.") == ["python (with Meta)"]


def test_a_number_word_opening_a_sentence_is_still_a_claim(rohan: Sender) -> None:
    """"Two years at Ledgerly" says how long; the résumé may not."""
    assert rohan.unsupported("Two years at Ledgerly taught me Python.") == ["Two"]


def test_a_skill_spelled_like_a_template_word_is_not_respelled() -> None:
    s = Sender(name=None, spellings=(("it", "IT"), ("aws", "AWS")))
    assert s.respell("Their Support role asks for it and aws.") == "Their Support role asks for it and AWS."


def test_a_plural_spelling_of_one_skill_takes_are() -> None:
    """`rank` writes "llm is on your résumé" for one canonical name, and the
    résumé's "LLMs" made that "LLMs is". Only a spelling that adds the s:
    "Pandas" is one library and keeps its "is"."""
    s = Sender(name=None, spellings=(("llm", "LLMs"), ("pandas", "Pandas"), ("aws", "AWS")))
    assert s.respell("They are hiring an AI Engineer, and llm is on your résumé.") == (
        "They are hiring an AI Engineer, and LLMs are on your résumé."
    )
    assert s.respell("They are hiring a Data Engineer, and pandas is on your résumé.") == (
        "They are hiring a Data Engineer, and Pandas is on your résumé."
    )
    assert s.respell("…, and aws and llm are on your résumé.") == "…, and AWS and LLMs are on your résumé."


def test_every_reason_in_a_payload_is_respelled_and_nothing_else_is() -> None:
    """S2's row carries its reasons twice, flat and under each axis; both are
    shown, so both are respelled. A `text` that is not a reason's is not."""
    s = Sender(name=None, spellings=(("aws", "AWS"), ("postgresql", "PostgreSQL")))
    reason = {"axis": "fit", "text": "…, and aws and postgresql are on your résumé.", "fact_id": "f1", "weight": 0.5}
    payload = {
        "reasons": [reason],
        "axes": {"fit": {"value": 0.5, "reasons": [reason], "note": "aws"}},
        "company": {"name": "aws", "text": "aws"},
    }
    out = sender_mod.respell_reasons(payload, s.respell)
    spelled = "…, and AWS and PostgreSQL are on your résumé."
    assert out["reasons"][0]["text"] == spelled
    assert out["axes"]["fit"]["reasons"][0]["text"] == spelled
    assert out["axes"]["fit"]["note"] == "aws" and out["company"] == {"name": "aws", "text": "aws"}
    # The scoring payload itself is left as `rank` wrote it.
    assert reason["text"] == "…, and aws and postgresql are on your résumé."
    # And what the letter path parses back out is the same either way.
    assert sender_mod.skills_in_reasons([spelled]) == sender_mod.skills_in_reasons([reason["text"]])


@pytest.mark.parametrize(
    ("name", "signed"),
    [
        # A résumé heading in capitals signed a real letter "PRANAV".
        ("MEERA SANTOSH KULKARNI", "Meera"),
        ("ANNE-MARIE D'SOUZA", "Anne-Marie"),
        # Initials, not a heading: left as written.
        ("AJ RAO", "AJ"),
        # Any lower-case letter is the person's own spelling.
        ("McKenzie Rao", "McKenzie"),
        ("ADITI rao", "ADITI"),
    ],
)
def test_a_name_set_in_capitals_is_signed_in_title_case(name: str, signed: str) -> None:
    # The vocabulary `from_profile` gives every sender: the name's own words.
    s = Sender(name=name, vocabulary=frozenset(sender_mod.words_of(name)))
    assert s.first_name == signed and s.sign_off == signed
    # Whatever the casing, the sign-off is still recognised as the sender's.
    assert s.signs_as_someone_else(signed) == []


def test_a_set_signature_is_used_as_written() -> None:
    assert Sender(name="MEERA KULKARNI", signature="MEERA K.").sign_off == "MEERA K."
