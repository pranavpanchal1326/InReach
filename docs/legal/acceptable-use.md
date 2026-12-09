# Acceptable use

**Version** 1.0 · **Effective** 2026-12-08 · **Contact** [OPERATOR: contact
mailbox] · Part of the [terms of use](terms.md)

This policy is enforceable: a breach ends the account. It is also, in several
places, enforced by the product rather than by this document — where that is
true, it says so, because a rule the system refuses to break is worth more
than a rule the user is asked not to.

## Forbidden

### 1. Bulk unsolicited commercial mail

This is not a mailing tool. One letter, to one person, that could only have
been written to them.

Concretely: do not use the product to send the same letter to many people, do
not import a purchased list, and do not attempt to raise your sending volume
beyond the warmup ladder.

**Partly enforced.** The product refuses to generate a letter it cannot
support with specific evidence about that company, which makes a hundred
near-identical letters expensive rather than free. A per-domain limit of one
message per six hours refuses twenty letters to one company in an afternoon.
A daily ceiling of 100 letters applies to every account, permanently.

### 2. Impersonation

Do not send as somebody who is not you. Do not sign a letter with another
person's name, do not connect a mailbox you are not authorised to use, and do
not represent yourself as acting for a company, investor or institution that
has not authorised you.

**Partly enforced.** Letters are sent through your own authenticated Google
mailbox, so the sending identity is one you proved you control.

### 3. Having us scrape on your behalf

Do not use the product as a crawler for data you want for another purpose. In
particular: do not request enrichment of companies you have no intention of
contacting, do not use the export as a bulk data extract, and do not attempt
to drive the ingestion pipeline at a company list of your own.

**Why it is a rule rather than a setting.** Every fetch this product makes is
made under its own identity, against a robots policy it checks, at a politeness
budget it keeps. A user who turns that into a scraping service spends somebody
else's reputation — the operator's — and the sources whose terms we honour
cannot tell the difference.

### 4. Defeating an opt-out

Do not attempt to contact an address on the suppression list, from another
account, at a second address of the same person, or by any route that works
around a request to stop. Do not remove an unsubscribe link from a draft.

**Enforced, inside the send transaction, with no bypass.** The suppression
list is global across all accounts and permanent, and the check is not a
setting. Every letter carries a one-click unsubscribe header and a visible
line.

### 5. Harassment, deception and unlawful content

No threats, no abuse, no sexual content, no discriminatory content, no
misrepresentation of a material fact to obtain something, no phishing, no
malware, no links to any of the above. Do not use the product to contact
somebody who has told you by any means to stop.

### 6. Attacking the product

No attempt to read another user's data, to bypass row-level security, to
extract model prompts or credentials, to overwhelm the queue, or to use the
quota of another account. Security research is welcome at the contact address
above; testing against other people's data is not research.

## What happens on a breach

| Severity | Consequence |
| --- | --- |
| Bulk mail, impersonation, defeating an opt-out, unlawful content | **the account ends**, immediately, and the mailbox grant is revoked |
| Scraping on our behalf, quota abuse | sending suspended pending explanation; a second occurrence ends the account |
| Anything ambiguous | we ask you first |

We will always tell you which clause. We will not restore an account ended
under the first row. An opt-out or an erasure honoured before the account
ended stays honoured afterwards — the suppression list outlives the account
that caused the entry.

## What we will not do to enforce it

We do not read your drafts to police them. There is no human review of your
correspondence, no model scoring you for compliance, and no retention of your
letters beyond the windows in the [privacy policy](privacy.md). Enforcement
starts from a recipient's complaint, a bounce pattern, or an operational
signal — which is the only honest position for a product whose whole argument
is that the user's name is on the letter.
