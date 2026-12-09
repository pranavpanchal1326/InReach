# Security

## Reporting a vulnerability

Email **security@inreach.invalid** with what you found, how to reproduce it,
and what you think it lets somebody do. Please do not open a public issue
first: this system holds other people's names, addresses and employment
history, and a public report is a working exploit until it is fixed.

You will get an acknowledgement within three working days and a decision —
fixed, accepted with a stated limit, or not a vulnerability and why — within
fourteen. If the decision is "accepted with a stated limit", it is written
into `docs/23-release-readiness-gaps.md` alongside the rest, not left in the
inbox.

## What this system holds, and what that means for severity

The corpus is personal data about people who did not sign up: founders'
names, roles, company affiliations and work email addresses, assembled from
public filings and company pages (BLUEPRINT.md §1). Treat anything that
widens access to it as high severity even when it is read-only, and anything
that reveals *which* people the corpus holds as a finding in its own right —
enumeration is the attack this product's design spends the most effort on.

In rough order of how seriously a report is taken:

1. **Cross-tenant read or write.** Every per-user table is behind PostgreSQL
   row-level security and the API sets the tenant per request (§11.2,
   `margin/account/rls.py`). A path that returns another user's rows is the
   most serious thing you can find here.
2. **Sending as somebody.** Mailbox grants are stored encrypted under
   `MAILBOX_KEY` and a letter leaves from the user's own address. Anything
   that sends, or that extracts a grant, is next.
3. **Corpus extraction or enumeration.** Including the subtle forms: a
   difference in timing or wording between "this address has an account" and
   "it does not", or a `person_id` that can be walked.
4. **Erasure and suppression bypass.** A DPDP erasure is final and writes a
   tombstone (§9.6); the suppression list is permanent and keyed by hash
   (§11.1). Anything that resurrects an erased person, or that lets a
   suppressed address be written to, defeats a promise made in a published
   legal document.
5. **Operator surface exposure.** `/ops/*` and `/tick` are behind a bearer
   token or an admin session. The dashboard is aggregate, but it aggregates
   every user's activity.

## Things that are already known, and are not findings

- **`AUTH_LINK_IN_RESPONSE=true` lets anybody sign in as anybody.** It is a
  development setting, defaults to false, and the API returns a warning
  string beside the link when it is on. Do not run it on a reachable
  deployment. If you find a deployment of ours with it on, that *is* a
  report.
- **`POST /auth/magic-link` answers the same `202` for an address with an
  account and one without.** That is deliberate and the point.
- **`DELETE /person/{id}` with no credential is a `401`.** Appendix C once
  specified it as unauthenticated; the route refuses to be, and
  `api/margin/ops/routes.py` explains why at length.
- **The frontend's API types are hand-written.** The routes return bare
  JSON, so a generated client would type every field `unknown`. The contract
  is pinned from both sides instead (`web/src/lib/api/contract.json`).

## Secrets

§0.4: no keys in the repository, ever. `.env` is gitignored and
`.env.example` carries empty values and the commands to generate the two
required ones. If you find a credential in the history, report it as a
vulnerability — do not assume it is a test value.

## Supported versions

This is a single deployment, not a distributed product. The supported
version is `main`.
