# If you received a letter sent through this product

**Version** 1.0 · **Effective** 2026-12-08 · **Data fiduciary** [OPERATOR:
legal name and registered address] · **Contact** [OPERATOR: contact mailbox]
· **Grievance officer** [OPERATOR: name and address]

You did not sign up for anything. Somebody used this product to write to you,
and that means this system holds some information about you. This page says
what, why, and how to make it stop — **without an account, without a login,
and without replying to the person who wrote to you** if you would rather not.

§11.10 of the design calls this "the one most products skip and the one this
product most needs", for a reason that is worth stating here rather than in a
design document: *the people with the strongest claim against this system never
signed up for it.*

## The short version

- **To never be contacted again:** click the unsubscribe link in the letter.
  One click, no confirmation page, no login. It is permanent and it applies to
  **every** user of this product, not only the person who wrote to you.
- **To have your record deleted entirely:** see "Erasure" below. There are two
  routes and neither needs an account.
- **To ask what is held:** write to the contact address above.

Either action is honoured whether or not you reply to the letter, and we do
not tell the sender which one you chose — an unsubscribe closes the
conversation on their side without reporting you.

## What is held about you, and where it came from

Only things a public source published, and only these:

- **your name and the public role a source stated** — founder, CTO, head of
  engineering;
- **your company**, and facts about it: sector, city, domain, public
  technology signals, registry identifiers, funding announcements, public
  code repositories, public job postings;
- **a work email address** — either published by a source, or derived from
  your company's address pattern and checked by an SMTP conversation that
  **sends no message**;
- **the correspondence**: the letter you were sent, and your reply if you sent
  one.

**Every single fact is stored with its source.** If you ask, we can tell you
which page or dataset each one came from and when it was read.

### What is never held

No personal phone number. No home address. No date of birth, PAN, Aadhaar or
other government identifier. No inferred demographics. Nothing from behind a
login, and nothing from LinkedIn or Wellfound — their terms forbid it, so they
are not used at all.

### Where it came from

Government and public sources: the DPIIT recognised-startup list, the MCA
company register through its public API, Y Combinator's public company
directory, public funding announcements, public GitHub organisations, and
companies' own websites and careers pages. Each is fetched under a robots
policy we check and at a rate we limit.

## Why

**Legitimate use for business communication** under the DPDP Act 2023: one
professional writing to another about work, using information that was already
public, so that the letter is about something real rather than a template with
your name pasted into it.

Nothing is sold. Nothing is shared with a third party for their own purposes.
Nothing is used to profile you for advertising. There is no advertising.

## Your rights, and how to use them

### Opt out — the fastest route

The unsubscribe link in the letter. RFC 8058 one-click: your mail client may
show it as a native "Unsubscribe" button. We store a **hash** of your address
on a permanent suppression list, which is what makes the block survive — the
address cannot be re-derived from your company's pattern and used again
tomorrow.

The hash is not reversible and is not an address. It exists only to refuse a
future send.

### Erasure — deletion of the record

Two routes, and you may use either:

1. **Write to [OPERATOR: contact mailbox]**, from any address, saying you want
   your record erased and naming the letter you received. The operator runs
   the erasure. This is the route to use if you did not keep the letter, or if
   you want a human to confirm it to you.
2. **Use the letter itself.** The unsubscribe link in your letter is also your
   authority to erase: a `DELETE` request to `/person/{id}` carrying that
   token erases the record the letter was addressed to. The token is in the
   letter you already have, it cannot be computed for anybody else, and it is
   the mechanism that lets this route exist without a login and without
   becoming a way for a stranger to delete other people's records.

**What erasure deletes:** you, your facts, your addresses, every draft written
to you, the delivery records of what was sent, your threads and the text of
your replies, and the scores that ranked you.

**What survives, and why — all three are named rather than discovered:**

| Survives | Why |
| --- | --- |
| a hash of your address, on the suppression list | otherwise the next ingestion run re-derives the address and you are contactable again |
| a **tombstone** — a hash, a date, and a count of what was removed | it is what stops the next ingestion run recreating the whole record. It contains no name, no address and no company |
| one audit-log row saying an erasure was honoured | it is the evidence we honoured it. It names our own identifiers, not you |

An erasure also persists in nightly backups for up to five weeks before the
copies are pruned.

### Correction

Write to the contact address. A correction writes a retraction and a new
assertion rather than overwriting, so the record shows what was believed, when,
and on whose say-so.

### Access

Write to the contact address and we will send what is held about you,
including each fact's source.

### Complaint

To the grievance officer above. You may also complain to the Data Protection
Board of India.

## Timing

An erasure or opt-out is honoured **[OPERATOR: statutory window, and in any
case no later than the Act requires]**. An unsubscribe click takes effect
immediately — before the next send, not within a day.

## One thing we will not do

We will not ask you to create an account, verify an identity, or pass through
a confirmation screen to exercise any of this. A right you have to sign up for
is not a right.
