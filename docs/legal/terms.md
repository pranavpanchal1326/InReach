# Terms of use

**Version** 1.0 · **Effective** 2026-12-08 · **Operator** [OPERATOR: legal
name and registered address] · **Contact** [OPERATOR: contact mailbox]

These terms govern your use of InReach ("the product"). They are short because
there is one thing in them that matters, and burying it would be a way of not
saying it.

## 1. It is your name on the letter

The product drafts outreach email and sends it **from your mailbox, under your
name, through your own Google account**. A recipient who reads one of these
letters is reading a letter from you. You are its sender in every sense that
matters — legally, professionally, and in the recipient's inbox.

Specifically, you are responsible for:

- **every letter you approve.** Nothing is sent that you have not approved in
  the review interface. There is no automatic send, no scheduled campaign and
  no "approve all"; a draft the product generates sits in `review` until a
  person reads it. One exception exists and it is narrow: a referral chained
  from a reply produces a draft, and that draft also waits in `review`.
- **the accuracy of what the letter claims.** Every factual sentence is bound
  to a source the product can show you, and the review interface shows you the
  source before you approve. A claim you approve is a claim you made.
- **who you contact.** The product will refuse to send to a suppressed
  address, and it will refuse a draft it cannot support with evidence. It will
  not tell you whether contacting a particular person is appropriate.
- **your use of the recipient's reply.** A person who answers your letter is
  corresponding with you, not with us.

## 2. What the product does and does not promise

**It does:** find companies from public sources, extract facts with the source
recorded, rank them against your profile, draft letters bound to those facts,
run them through content gates, send what you approve through your own
mailbox, and track replies.

**It does not promise:** that a founder's address is correct, that a letter
will be delivered, that it will avoid a spam folder, that a reply will come,
or that a fact extracted from a public page is true because a public page said
it. Email-address finding is a probabilistic waterfall and it reports its own
confidence; a `guess` is labelled a guess.

**Availability.** The product runs on free infrastructure tiers. It will be
unavailable sometimes, work queues will be late, and generation stops when the
day's model quota is spent. None of that is an incident and none of it is
compensable.

## 3. Your account, your mailbox

- You sign in with an email address you control. Your mailbox grant is an
  OAuth token stored encrypted, used only to send letters you approved and to
  read replies to them.
- **You may disconnect a mailbox at any time**, which revokes the grant at
  Google first and then destroys it here.
- **You may leave at any time.** `DELETE /me` removes your account, profile,
  drafts, outbox, threads, mailbox rows and settings. Three things survive,
  each named in the [privacy policy](privacy.md) and counted in the response:
  the global suppression list, the audit log reduced to a hashed subject, and
  product events with no owner.
- **You may export at any time.** `GET /export` returns one JSON file with
  your profile, drafts, sent messages, replies and settings.

## 4. What ends your account

The [acceptable use policy](acceptable-use.md) is part of these terms. A breach
of it ends the account — bulk unsolicited commercial mail, impersonation, using
the product to have us scrape on your behalf, or attempting to defeat the
suppression list. We will tell you which clause and we will not restore the
account.

## 5. Liability, stated plainly

The product is provided as-is, with no warranty. To the extent the law allows,
the operator's liability for your use of it is limited to nothing, because you
pay nothing and because the letter is yours. If the law where you live does not
allow that, it is limited to the minimum that law allows.

Two things this limit does **not** cover, and they are the operator's own
duties rather than yours: processing recipients' personal data lawfully
(see the [data-processing note](data-processing.md)), and honouring an erasure
or opt-out request once it is made.

## 6. Changes

A change to these terms is a commit in the repository and a new date at the
top of this file. A change that reduces your rights or widens your
responsibilities will be announced to your account address before it takes
effect.

## 7. Law

[OPERATOR: governing law and courts]. The DPDP Act 2023 applies to personal
data processed here regardless of what this section says, which is why the
privacy notice is written to it rather than to this clause.
