"""§11.4's classification: headers before prose, with an abstention.

The two orderings this file exists to pin down, because both live in prose
elsewhere and prose does not survive a refactor:

1. **`from_headers` runs first and no configuration skips it.** §11.4's own
   reason for giving `auto_reply` a row is that counting an out-of-office as a
   reply corrupts every downstream metric, and RFC 3834 exists so that nothing
   has to guess at it. A test that only checked the prose rules would pass
   against a classifier that had stopped reading headers.
2. **`unsubscribe` is decided before the confidence floor.** §11.5: a system
   that only honours the machine-readable path has effectively ignored the
   person who wrote "please remove me".
"""

from __future__ import annotations

import pytest

from margin.replies import classify as classify_mod
from tests.replies import a_dsn, a_reply, inbound


def label_of(body: str, **kwargs) -> classify_mod.Label:
    return classify_mod.classify(inbound(a_reply(body=body, **kwargs)), floor=0.55)


# ── 1. the table itself ─────────────────────────────────────────────────


def test_every_class_in_the_schema_is_a_class_the_classifier_can_say():
    """Migration 0010's CHECK and `CLASSES` are one vocabulary.

    A class the schema allows and the classifier cannot produce is dead; one
    the classifier produces and the schema rejects is an exception at write
    time, on a row that came from a stranger's email.
    """
    assert classify_mod.CLASSES == (
        "interested",
        "not_now",
        "referral",
        "wrong_person",
        "rejection",
        "auto_reply",
        "unsubscribe",
        "bounce",
        "unclear",
    )


def test_no_confidence_anywhere_is_one():
    """1.0 is reserved for nothing in this module — see `from_headers`."""
    bodies = [
        "Please remove me from your list.",
        "Happy to chat, send me your availability.",
        "I am out of the office until Monday.",
        "Not interested, thanks.",
    ]
    for body in bodies:
        assert label_of(body).confidence < 1.0


# ── 2. the headers win, and they are not optional ───────────────────────


@pytest.mark.parametrize(
    "header,value",
    [
        ("Auto-Submitted", "auto-replied"),
        ("Auto-Submitted", "auto-generated"),
        ("X-Autoreply", "yes"),
        ("X-Autorespond", "vacation"),
        ("Precedence", "bulk"),
    ],
)
def test_a_header_that_says_automatic_is_auto_reply_whatever_the_body_says(header, value):
    """The body here would otherwise classify as `interested`, which is the
    point: an auto-responder quoting our own call to action must not count."""
    label = label_of(
        "Happy to chat! Let's set up a call, send me your availability.",
        headers={header: value},
    )
    assert label.klass == "auto_reply"
    assert label.classifier == "headers"
    assert label.confidence >= 0.85


def test_auto_submitted_no_is_a_human_saying_so():
    """RFC 3834 §5: `auto-submitted: no` is the explicit statement that a
    person wrote it. Treating the header's mere presence as automatic would
    misclassify every message from a client that sets it correctly."""
    label = label_of(
        "Happy to chat! Let's set up a call.", headers={"Auto-Submitted": "no"}
    )
    assert label.klass == "interested"


def test_a_delivery_report_is_a_bounce_and_is_checked_before_the_auto_rules():
    """A DSN is machine-generated too, and `bounce` is the more specific and
    more actionable of the two: §7.10's pattern table is fed from it."""
    label = classify_mod.classify(inbound(a_dsn(original_message_id="x@margin.invalid")))
    assert label.klass == "bounce"
    assert label.classifier == "headers"


def test_x_failed_recipients_is_a_bounce():
    label = label_of("Delivery to the following recipient failed permanently.",
                     headers={"X-Failed-Recipients": "founder@acme.invalid"})
    assert label.klass == "bounce"
    assert label.extracted["failed_recipients"] == "founder@acme.invalid"


# ── 3. the prose rules, one per class ───────────────────────────────────


@pytest.mark.parametrize(
    "body,expected",
    [
        # unsubscribe — the generous set §11.5 asks for
        ("Please remove me from your list.", "unsubscribe"),
        ("unsubscribe", "unsubscribe"),
        ("Take me off this list please.", "unsubscribe"),
        ("Please stop emailing me.", "unsubscribe"),
        ("Do not contact me again.", "unsubscribe"),
        ("No further emails, thank you.", "unsubscribe"),
        # referral
        ("I'm not the right person — talk to Ananya, she runs platform.", "referral"),
        ("You should speak with Rohan about this.", "referral"),
        ("Forwarding this to Meera.", "referral"),
        ("Let me introduce you to Vikram.", "referral"),
        # wrong_person
        ("I no longer work at Acme.", "wrong_person"),
        ("This isn't my area, sorry.", "wrong_person"),
        # interested
        ("Happy to chat — what's your availability?", "interested"),
        ("Let's set up a call next week.", "interested"),
        ("Sounds interesting. Send over your CV.", "interested"),
        # not_now
        ("Not hiring right now, but check back in three months.", "not_now"),
        ("We'll circle back after the funding round.", "not_now"),
        # rejection
        ("Not interested, thanks.", "rejection"),
        ("We don't have a fit for this.", "rejection"),
        ("No open roles at the moment.", "rejection"),
        # auto_reply, as prose, for the senders that set no header
        ("I am out of the office until 14 January.", "auto_reply"),
        ("I'm on annual leave and will be back on the 20th.", "auto_reply"),
    ],
)
def test_the_prose_rules(body, expected):
    assert label_of(body).klass == expected


def test_a_reply_with_no_pattern_abstains_rather_than_guessing():
    """G23 has no eval set, so a classifier with no abstention would turn
    unmeasured accuracy into confident wrong labels."""
    label = label_of("Noted.")
    assert label.klass == "unclear"
    assert label.confidence == 0.0
    assert "no rule matched" in label.why


# ── 4. the two precedences inside the rule order ────────────────────────


def test_unsubscribe_beats_a_rejection_in_the_same_sentence():
    """"Not interested, and please remove me" is both. The one that must not be
    missed wins, and `_RULES`' order is how."""
    assert label_of("Not interested, and please remove me from your list.").klass == "unsubscribe"


def test_a_referral_beats_wrong_person_in_the_same_sentence():
    """§11.4's canonical example is both. The referral is the actionable half:
    both paths re-target within the company and only one names who to."""
    label = label_of("I'm not the right person — talk to Ananya, she runs platform.")
    assert label.klass == "referral"


# ── 5. the floor, and the one class exempt from it ──────────────────────


def test_a_weak_verdict_becomes_unclear_and_says_what_it_withheld():
    label = label_of("I am on annual leave.", headers={})
    # `auto_reply` as prose scores 0.70; a floor above that withholds it.
    withheld = classify_mod.classify(
        inbound(a_reply(body="I am on annual leave.")), floor=0.9
    )
    assert label.klass == "auto_reply"
    assert withheld.klass == "unclear"
    assert withheld.extracted["withheld_class"] == "auto_reply"
    assert "below the floor" in withheld.why


def test_unsubscribe_is_never_withheld_by_the_floor():
    """§11.5's asymmetry: a false unsubscribe costs one conversation, a missed
    one is a letter to somebody who asked in writing to be left alone."""
    label = classify_mod.classify(
        inbound(a_reply(body="Please remove me from your list.")), floor=0.99
    )
    assert label.klass == "unsubscribe"


# ── 6. the body the classifier actually reads ───────────────────────────


def test_our_own_quoted_letter_is_not_read_as_their_reply():
    """Without `strip_quotes`, every reply classifies as whatever our letter
    asked for — here, a call."""
    body = (
        "Not interested.\n"
        "\n"
        "On Tue, 10 Mar 2026 at 12:00, Aarti <me@example.invalid> wrote:\n"
        "> Happy to chat? Let's set up a call — what's your availability?\n"
    )
    assert label_of(body).klass == "rejection"


def test_html_only_mail_is_classified_from_its_text():
    """Some clients send nothing else, and a classifier with an empty body
    abstains — which would lose the referral inside it."""
    label = classify_mod.classify(
        inbound(a_reply(body="Please talk to Ananya instead.", html=True)), floor=0.55
    )
    assert label.klass == "referral"


def test_the_subject_is_read_for_auto_reply_and_nothing_else():
    """"Out of Office: Re: your note" with an empty body is the case this
    covers. §11.4's prohibition is on *threading* by subject, which this is
    not — and the subject is deliberately not consulted for any other class,
    because a subject line is our own words coming back."""
    automatic = label_of("", subject="Out of Office: Re: the billing migration")
    assert automatic.klass == "auto_reply"
    # The same trick must not manufacture interest.
    assert label_of("", subject="Re: happy to chat about the call").klass == "unclear"


# ── 7. §11.4's `not_now` extraction ─────────────────────────────────────


@pytest.mark.parametrize(
    "body,days",
    [
        ("check back in three months", 90),
        ("circle back in 2 weeks", 14),
        ("ping me in a month", 30),
        ("revisit this in one quarter", 91),
        ("let's talk in 6 days", 6),
        # Capped: a timeframe this long is a rejection wearing a date, and a
        # row that resurfaces in 2031 is a row nobody ever sees again.
        ("check back in 12 years", 365),
    ],
)
def test_a_stated_timeframe_becomes_days(body, days):
    assert classify_mod.timeframe_days(body) == days


def test_no_stated_timeframe_is_none_not_zero():
    """`None` is "they did not say"; 0 would be "now", and the snooze would be
    no snooze at all."""
    assert classify_mod.timeframe_days("not right now, sorry") is None


def test_a_not_now_carries_its_timeframe_into_the_label():
    label = label_of("Not hiring right now — check back in two months.")
    assert label.klass == "not_now"
    assert label.extracted["timeframe_days"] == 60


# ── 8. the model path, without a model ──────────────────────────────────


def test_a_malformed_completion_becomes_unclear_with_the_answer_kept():
    """A classifier that crashed the tick on a bad completion would make the
    reply loop as reliable as the model's worst day."""
    label = classify_mod._parse("I think it's interested?", classifier="ollama/x")
    assert label.klass == "unclear"
    assert label.confidence == 0.0
    assert "not a class" in label.why


def test_a_well_formed_completion_is_taken_at_its_word():
    label = classify_mod._parse(
        '{"class": "referral", "confidence": 0.82, "why": "names somebody else"}',
        classifier="ollama/x",
    )
    assert (label.klass, round(label.confidence, 2)) == ("referral", 0.82)
    assert label.why == "names somebody else"


def test_a_class_outside_the_vocabulary_is_refused_at_construction():
    with pytest.raises(ValueError, match="not one of"):
        classify_mod.Label(klass="maybe", confidence=0.5, classifier="x", why="")


def test_not_engagement_is_one_constant_and_holds_the_two_that_matter():
    """Three copies of this list is three chances for an out-of-office to be
    counted somewhere."""
    assert classify_mod.NOT_ENGAGEMENT == frozenset({"auto_reply", "bounce"})
    assert not classify_mod.Label(
        klass="auto_reply", confidence=0.9, classifier="headers", why=""
    ).engagement
    assert classify_mod.Label(
        klass="interested", confidence=0.9, classifier="lexical", why=""
    ).engagement
