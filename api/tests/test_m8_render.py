"""One message, composed. §11.5's consent headers and §7.10's idempotency key.

Pure: no session, no network, no clock beyond the `Date` header. Which is why
this file can assert the things that are hardest to assert anywhere else —
that the key is a function of exactly three inputs, that the body is the bytes
that were hashed, and that a recipient who reads only plain text can still get
out.
"""

from __future__ import annotations

import base64
import email

import pytest

from margin.deliver import render

BASE = "https://inreach.example"

COMMON = {
    "draft_id": "11111111-1111-1111-1111-111111111111",
    "recipient": "Founder@Acme.Invalid",
    "sender": "me@example.invalid",
    "sender_name": "Aarti Deshpande",
    "subject": "the billing migration",
    "sentences": ["You moved billing to Razorpay in March.", "I have done the same."],
    "signature": "— Aarti",
    "base_url": BASE,
}


def _one(**overrides) -> render.Rendered:
    return render.render(**{**COMMON, **overrides}, token="tok-fixed-for-the-test")


# ════════════════════════════════════════════════════════════════════════
# §11.5 — RFC 8058 one-click
# ════════════════════════════════════════════════════════════════════════


def test_both_unsubscribe_headers_are_present_and_the_mailto_is_the_sender() -> None:
    """`List-Unsubscribe` alone does not produce a one-click control, and the
    `mailto:` is the **sender's own address**: a recipient who replies "take me
    off this" should reach the person who wrote to them. Routing it to platform
    infrastructure would make the letter's claim to come from a person false in
    its own headers."""
    message = _one()

    assert message.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    unsub = message.headers["List-Unsubscribe"]
    assert f"<{BASE}/u/tok-fixed-for-the-test>" in unsub
    assert "<mailto:me@example.invalid>" in unsub


def test_a_recipient_who_reads_only_plain_text_can_still_get_out() -> None:
    """§11.5: letters are `text/plain`, so the visible line is the only form of
    the control that a client rendering no headers will show."""
    message = _one()

    assert f"{BASE}/u/tok-fixed-for-the-test" in message.body_text
    assert message.body_text.rstrip().endswith("tok-fixed-for-the-test")
    # Separated from the letter by `--`, so it does not read as a closing
    # paragraph. A letter whose last sentence is a compliance notice looks like
    # bulk mail whatever the headers say.
    assert "\n\n--\n" in message.body_text


def test_the_token_is_sized_as_a_credential_and_is_the_same_every_time() -> None:
    """Two properties that pull against each other, and both are required.

    No login sits behind `POST /u/{token}`, so the token *is* the authorisation
    and 32 bytes is the floor. And it has to be **stable**, because it is in the
    body, the body is what `body_hash` covers, and §7.10's idempotency key is a
    function of that hash: a random token makes one letter hash differently on
    every render, which makes a duplicate send possible. Hence
    `consent.mint_token`'s keyed derivation rather than `secrets.token_urlsafe`.
    """
    minted = render.render(**COMMON)
    assert render.TOKEN_BYTES == 32
    assert len(minted.unsubscribe_token) == 43
    assert minted.unsubscribe_token == render.render(**COMMON).unsubscribe_token
    assert minted.idempotency_key == render.render(**COMMON).idempotency_key

    # A different draft, or a different recipient, is a different token: the
    # token is a capability over one letter and must not be shared between two.
    other_draft = render.render(**{**COMMON, "draft_id": "22222222-2222-2222-2222-222222222222"})
    other_to = render.render(**{**COMMON, "recipient": "someone.else@acme.invalid"})
    assert len({minted.unsubscribe_token, other_draft.unsubscribe_token, other_to.unsubscribe_token}) == 3


def test_there_is_no_tracking_of_any_kind() -> None:
    """§11.5 again: no open pixel, no rewritten link, no `utm_`. Asserted
    rather than asserted-in-prose, because every one of the three is something
    a later change could add without noticing."""
    message = _one()
    blob = (message.body_text + str(message.headers)).lower()

    for forbidden in ("<img", "utm_", "/click", "/open", "pixel", "track"):
        assert forbidden not in blob


# ════════════════════════════════════════════════════════════════════════
# §7.10 — sha256(draft_id || recipient || body_hash)
# ════════════════════════════════════════════════════════════════════════


def test_the_key_is_a_function_of_the_three_things_it_names() -> None:
    first = _one()
    assert first.idempotency_key == render.idempotency_key(
        draft_id=COMMON["draft_id"],
        recipient="founder@acme.invalid",
        digest=first.body_hash,
    )
    # A different body is a different message, and a different recipient is a
    # different message. Either changes the key.
    assert _one(sentences=["Something else entirely."]).idempotency_key != first.idempotency_key
    assert _one(recipient="other@acme.invalid").idempotency_key != first.idempotency_key
    # The subject is **not** in the key, and that is §7.10's own choice: the
    # body is what the recipient reads, and two approvals that differ only in a
    # retitled subject are still one letter.
    assert _one(subject="a different subject").idempotency_key == first.idempotency_key


def test_the_recipient_is_normalised_into_the_key() -> None:
    """Otherwise `Founder@Acme.Invalid` and `founder@acme.invalid` are two
    messages to one mailbox — which is the exact double send §7.10 forbids."""
    assert _one(recipient="FOUNDER@ACME.INVALID").idempotency_key == _one().idempotency_key


def test_concatenation_cannot_forge_a_collision() -> None:
    """The textbook attack on a concatenated key, and the reason the separator
    is a NUL: `("a", "bc")` and `("ab", "c")` must not hash alike."""
    left = render.idempotency_key(draft_id="a", recipient="bc@x.invalid", digest="d")
    right = render.idempotency_key(draft_id="abc@x.invalid", recipient="d", digest="")
    assert left != right


def test_the_body_hash_is_over_the_bytes_that_are_sent() -> None:
    """Not over the sentences, not over the subject. The hashed string is the
    body, so a message whose key says one thing and whose bytes say another is
    not representable."""
    message = _one()
    assert message.body_hash == render.body_hash(message.body_text)

    parsed = email.message_from_bytes(message.as_bytes())
    assert parsed.get_payload(decode=True).decode("utf-8") == message.body_text


# ════════════════════════════════════════════════════════════════════════
# the MIME message
# ════════════════════════════════════════════════════════════════════════


def test_the_message_is_one_plain_text_part_in_utf8() -> None:
    parsed = email.message_from_bytes(_one().as_bytes())

    assert parsed.is_multipart() is False
    assert parsed.get_content_type() == "text/plain"
    assert parsed.get_content_charset() == "utf-8"


def test_the_message_id_s_domain_is_the_sending_domain() -> None:
    """A Message-ID whose right-hand side is not the sending domain is a weak
    spam signal on its own, and it is free to get right."""
    assert _one().rfc_message_id.endswith("@example.invalid>")
    assert render.message_id("a@sub.theirstartup.com").endswith("@sub.theirstartup.com>")


def test_the_from_header_carries_the_display_name_and_the_address() -> None:
    assert _one().sender == "Aarti Deshpande <me@example.invalid>"
    assert _one(sender_name=None).sender == "me@example.invalid"
    assert _one(sender_name="   ").sender == "me@example.invalid"


def test_the_raw_form_is_base64url_without_padding() -> None:
    """Gmail's `users.messages.send` body field. Standard base64 is rejected,
    and so is padding, so this is asserted by decoding rather than by eye."""
    raw = _one().as_raw()

    assert "=" not in raw and "+" not in raw and "/" not in raw
    recovered = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    assert b"List-Unsubscribe-Post" in recovered


def test_the_payload_is_everything_needed_to_send_without_re_rendering() -> None:
    """Migration 0009's `outbox.payload`. The send handler rebuilds the message
    from this and must never re-compose, because a signature edited between
    approval and the tick would otherwise produce bytes the idempotency key
    does not describe."""
    message = _one()
    payload = message.payload()

    assert set(payload) == {
        "subject",
        "body_text",
        "headers",
        "rfc_message_id",
        "sender",
        "body_hash",
    }
    assert render.body_hash(payload["body_text"]) == payload["body_hash"]


# ════════════════════════════════════════════════════════════════════════
# the refusals
# ════════════════════════════════════════════════════════════════════════


def test_a_letter_with_no_subject_is_not_rendered_with_a_default() -> None:
    """docs/06 ③'s Don't-Send refusal has no subject. A cold letter titled
    "(no subject)" is worse than one that was never sent, so this raises rather
    than papering over it."""
    for missing in (None, "", "   "):
        with pytest.raises(ValueError, match="subject"):
            _one(subject=missing)


def test_a_letter_with_no_sentences_is_not_rendered() -> None:
    for empty in ([], ["", "  "]):
        with pytest.raises(ValueError, match="sentences"):
            _one(sentences=empty)


def test_something_that_is_not_an_address_is_not_rendered() -> None:
    with pytest.raises(ValueError, match="not an address"):
        _one(recipient="founder-at-acme")


def test_a_missing_signature_does_not_leave_a_dangling_blank_line() -> None:
    """Small, and the kind of thing a reviewer sees immediately: a letter that
    ends with two blank lines before the rule looks unfinished."""
    message = _one(signature=None)
    assert "\n\n\n" not in message.body_text
    assert message.body_text.startswith("You moved billing")
