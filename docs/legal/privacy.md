# Privacy policy

**Version** 1.1 · **Effective** 2026-12-13 · **Data fiduciary** [OPERATOR:
legal name and registered address] · **Contact** [OPERATOR: contact mailbox]

This is the notice required by the **Digital Personal Data Protection Act,
2023**. It covers two different sets of people, and it says so at the top
because conflating them is how a privacy notice becomes useless:

1. **users** — people with an account, who use the product to write outreach;
2. **recipients** — founders and other professionals whose public details this
   product holds so that a user can write to them. **Recipients never signed
   up.** Their notice is the [data-processing note](data-processing.md), and it
   is the one that matters most. This document covers them too, in §3 and §6.

## 1. What we collect about a user, and why

| Data | Why | Lawful basis |
| --- | --- | --- |
| email address | to sign you in; there is no password | your consent, by signing in |
| your resume and the facts read out of it | to rank companies against your background and to write letters in your own terms | your consent |
| writing samples you paste | to measure features of your style (sentence length, register, punctuation habits) so that drafts read like you | your consent |
| your preferences and weights | to rank | your consent |
| your Google mailbox grant | to send the letters you approve and read the replies to them | your consent, revocable |
| drafts, sent letters, replies | the product's own records of your outreach | performance of the service |
| product events (which screens you used, whether you edited a draft) | to tell whether generation is good enough — the honest measure is how often you approve without editing | legitimate use |

**Your writing samples are not kept.** Features are extracted and the raw text
is discarded; this is enforced in the code rather than promised here (§5.1 of
the design, M5's exit criterion).

**There is no third-party analytics.** No tracking script, no advertising
identifier, no session recorder, nothing that leaves the database. Product
events are one table in the same Postgres instance as everything else.

**If you ask for early access on the website**, before you have an account,
the form sends your email address and, if you give them, what you do, your
city and a line about the team you want, to [OPERATOR: the service that
receives early-access requests]. They are used only to tell you when there is
a place, they are not written to the product's database, and they are deleted
[OPERATOR: when — at the latest once access is open to you]. Until that service
is named the form sends nothing: the site is built without an address to send
it to, and says so.

## 2. What we collect about a recipient, and why

Only what a public source published, and only these kinds:

- name, and the public role a source stated (founder, CTO, head of
  engineering);
- the company, its sector, its city, its domain, its public technology
  signals, its registry identifiers and its funding announcements;
- a work email address, either **published** by a source or **derived** from
  the domain's pattern and verified by an SMTP conversation that sends no
  message;
- the correspondence a user had with them through this product.

**Not collected, as a rule and not as a default setting:** personal phone
numbers, home addresses, dates of birth, government identifiers, inferred
demographics, social-media activity, or anything behind a login. Sources whose
terms forbid it — LinkedIn and Wellfound among them — are not used at all.

**Lawful basis: legitimate use for business communication**, over data that
was already public, for the purpose of one professional writing to another.
Nothing is resold, nothing is shared with a third party for their own
purposes, and nothing is used for secondary analytics.

## 3. Your rights, and the route for each

| Right | How |
| --- | --- |
| Access / portability | **users:** `GET /export` returns one JSON file. **recipients:** write to the contact address above |
| Correction | **users:** the profile screen shows every fact with its source; correcting one writes a retraction and a new assertion rather than overwriting. **recipients:** write to the contact address |
| Erasure | **users:** `DELETE /me`. **recipients:** `DELETE /person/{id}` — see the [data-processing note](data-processing.md) for the two ways to reach it without an account |
| Withdraw consent | disconnect the mailbox, or delete the account |
| Opt out of contact | the one-click unsubscribe link in every letter. It is permanent and it is global: nobody using this product can contact that address again |
| Grievance | [OPERATOR: grievance officer name and address] — DPDP §13 |

**An erasure request is honoured within [OPERATOR: statutory window, and in
any case no later than the Act requires].** What it does is in §6.

## 4. How long we keep things

These are the windows a nightly job actually enforces, not intentions. The job
writes every deletion to the audit log.

| Data | Kept |
| --- | --- |
| raw fetched documents | 30 days (the hash that proves what was fetched is kept permanently; the bytes are not) |
| facts about a company or a person | until an erasure request |
| drafts you sent, and their records | 2 years |
| drafts rejected or held | 90 days |
| the text of a reply | 2 years, then the words are deleted and the classification is kept |
| outreach events | 30 days |
| product events | 30 days |
| resolved operational alerts | 30 days |
| finished queue rows | 7 days |
| **the suppression list** | **permanent** — it is how an opt-out is honoured |
| **erasure tombstones** | **permanent** — a tombstone with an expiry is an erasure with an expiry |
| entity-resolution decisions | permanent, except where an erasure removes them |

## 5. Where it is, and who can reach it

One Postgres database on a managed free tier, with row-level security so that
one user's queries cannot return another user's rows. Mailbox tokens are
encrypted with a key held outside the database. Backups are nightly, encrypted
at rest by the platform, and pruned to seven daily and four weekly copies —
**a deletion therefore persists in a backup for up to five weeks**, which is
stated because it is true rather than left for you to assume otherwise.

Model inference uses a hosted provider for drafting. What is sent to it is the
selected facts and your style features; your resume is not sent as a document
and no recipient's address is in the prompt. A local model is the fallback and
the same bound applies.

**Breach.** Documented runbook, and notification within the 72 hours the Act
requires.

## 6. What an erasure actually deletes

For a recipient, `DELETE /person/{id}`:

- deletes the person, their facts, their blocking keys, their affiliations,
  their email candidates, every draft addressed to them, the delivery records
  of letters sent to them, their threads and the text of their replies, and
  the scores that ranked them;
- **adds** a hash of each known address to the suppression list, so that the
  address cannot be re-derived and used tomorrow;
- writes a tombstone — a hash, a date and a count of what was removed, with no
  name, no address and no company in it — so that the next ingestion run
  cannot recreate the record;
- writes one audit-log row saying an erasure was honoured.

**Three things survive an erasure and each is deliberate.** The suppression
hash, because a person who said stop must not become contactable again. The
audit row, because it is the evidence the request was honoured — it names our
own identifiers, never yours. And any backup taken before the request, for up
to five weeks.

For a user, `DELETE /me` is described in §3 of the [terms](terms.md), with the
same three survivors.

## 7. Children

The product is for professional outreach between adults. We do not knowingly
process the data of a child, and nothing here is directed at one.

## 8. Changes

A change to this notice is a commit in the repository and a new date at the
top of this file. A change that widens what is collected or how it is used
will be notified to account addresses before it takes effect, and will never
be applied retroactively to data already collected under this version.
