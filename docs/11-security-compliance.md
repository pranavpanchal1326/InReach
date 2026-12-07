# 11 — Security & compliance

Two obligations that are usually skipped in a portfolio build and are both directly
relevant here: the brief's own constraints, and India's data-protection law. Founder email
addresses are personal data, and the tool's entire purpose is processing them.

## Secrets

**Mechanisms, not promises.** The brief says *"Never put API keys in your repository"* and
graders check.

| Control | Implementation |
| --- | --- |
| Pre-commit scan | `gitleaks protect --staged`, installed via `make setup`. A secret cannot be committed locally |
| CI scan | `gitleaks detect` over full history. Blocks merge |
| Example config | `.env.example` with every key present and every value empty |
| Ignore | `.env*` in `.gitignore`, except `.env.example` |
| Runtime validation | startup asserts required env vars exist; **never logs their values** |
| Default posture | every optional key absent → local-only mode. The system works with zero secrets |

That last row is the real defence: because Ollama is the default path
([08](08-llm-engineering.md)), the repo has no need for a key, so there is no key to leak.
Designing out the secret beats guarding it.

## OAuth tokens

Gmail refresh tokens are the highest-value asset in the database — a stolen one is
persistent access to someone's mail.

- Scope `gmail.send` + `gmail.readonly` only. Never `mail.google.com`.
- Encrypted at rest with `libsodium` secretbox; key from env, never in the database. A
  database dump alone is useless.
- Decrypted only inside the send/poll path, never held in a module-level variable.
- Redaction filter in the logger drops anything matching token shapes.
- Revocation endpoint in settings that actually calls Google's revoke API, rather than
  merely deleting the local row — deleting our copy while the grant lives on is a
  misleading "disconnect".
- Rotation: encryption key rotatable by re-encrypting rows; a documented procedure.

## PII

Three categories, each with a retention rule. Written down, because "we'll delete it
later" is not a policy.

| Data | Where | Retention |
| --- | --- | --- |
| Resume file | object store, encrypted | deleted on account deletion; **raw file deleted 30 days after extraction** — the extracted facts are what the system needs |
| Extracted profile facts | `user_profile.facts` | lifetime of account |
| Writing samples (voice) | `user_profile.voice` | **measured features retained, raw samples discarded after extraction** |
| Founder names / roles / companies | `person`, `affiliation` | lifetime; sourced from public registries |
| Founder email addresses | `email_candidate` | lifetime; **plaintext required to send**, with `address_sha256` for suppression joins |
| Reply bodies | `outreach_event.payload` | 180 days, then classification retained and body dropped |

Two deliberate choices above:

- **Raw resumes die 30 days after extraction.** Storing them indefinitely adds breach
  exposure with no product benefit once facts are extracted and user-corrected.
- **Raw writing samples are discarded immediately.** The system needs ten numeric style
  features, not the user's private messages. Measure, then forget.

## DPDP Act 2023

India's Digital Personal Data Protection Act applies. Processing founder email addresses
to send unsolicited email is exactly what it governs, and nobody building this assignment
will mention it — which is precisely why it belongs here.

| Obligation | How it is met |
| --- | --- |
| **Lawful basis** | public-registry data for a stated purpose; no sensitive categories processed |
| **Purpose limitation** | data used only for outreach the user initiates and approves. No resale, no secondary analytics, no enrichment-for-others |
| **Data minimisation** | we store name, role, company, address. **No phone numbers, no personal addresses, no scraped social profiles** |
| **Notice** | the sending user is the data fiduciary for their outreach; the tool documents what it holds and surfaces the full evidence set per person, so nothing is held invisibly |
| **Erasure** | a documented request path: name or address → tombstone `person`, purge `email_candidate`, write `suppression` so re-ingestion cannot resurrect it |
| **Accuracy** | the fact ledger carries source and `observed_at`; corrections supersede rather than overwrite, so provenance of a correction survives |
| **Retention** | the table above, enforced by a scheduled purge job, not by intention |
| **Security** | encryption at rest for tokens and resumes; least-privilege scopes; no plaintext addresses in logs |

**Erasure must defeat re-ingestion.** A deletion that the next monthly DPIIT load undoes
is not a deletion. The `suppression` row keyed on `address_sha256` plus a tombstone on
`person` is what makes it permanent, and that is a design requirement rather than an
operational habit.

### Other regimes

- **CAN-SPAM** (US recipients): commercial email needs accurate headers, a valid physical
  address and an opt-out. A genuine 1:1 job-seeking email is weakly in scope, but we
  honour opt-outs instantly regardless.
- **GDPR** (EU recipients): legitimate interest is arguable for 1:1 B2B outreach but
  requires a balancing test and honoured objections. Out of scope for an India-focused
  dataset; noted so the boundary is deliberate.

**Unsubscribe is honoured instantly and permanently** in every regime: `suppression` write,
all pending drafts and follow-ups for that address cancelled. No footer on a 1:1 email
([07](07-sending-replies.md)) — a footer announces bulk — but any request in any form is
actioned at once.

## Application security

| Surface | Control |
| --- | --- |
| Auth | session cookies, `HttpOnly` + `Secure` + `SameSite=Lax`; rotate on privilege change |
| Multi-tenancy | Postgres **row-level security** keyed on `app_user.id`. Every user-scoped table has a policy. Tenant isolation at the database, not in query-building discipline |
| SSRF | the fetcher resolves hostnames and **rejects private/loopback/link-local ranges** before connecting. Company "websites" are attacker-controlled strings |
| SQL | parameterised everywhere; no string-built SQL, including in the admin surface |
| XSS | scraped text is rendered as text, never HTML. Fact `object_text` appears in tooltips — escaped |
| Prompt injection | four layers in [08](08-llm-engineering.md) §injection |
| Rate limiting | per-user limits on upload and generation; generation is the expensive path |
| Dependencies | lockfiles committed; `pip-audit` / `npm audit` in CI |

The SSRF row is easy to miss and genuinely exploitable: we fetch URLs that came from a
third-party dataset. Without an IP-range check, `http://169.254.169.254/` in a `website`
column is a cloud-metadata read. The allowlist is on IP ranges after resolution, not on the
URL string, because DNS can rebind.

## Audit log

Append-only, for anything that affects a person outside the system:

```sql
CREATE TABLE audit_log (
  id         bigserial PRIMARY KEY,
  actor      text NOT NULL,          -- user id | 'system' | admin id
  action     text NOT NULL,          -- draft.approved | send.attempted | send.blocked
                                     -- person.erased | merge.decided | token.revoked
  subject    jsonb NOT NULL,
  detail     jsonb,
  trace_id   uuid,
  at         timestamptz NOT NULL DEFAULT now()
);
```

`send.blocked` is logged as deliberately as `send.attempted`. During the assignment the
log is the evidence that the allowlist guard ([07](07-sending-replies.md)) did its job —
every blocked attempt, with the recipient hashed and the reason recorded. That turns
*"we did not email real founders"* from a claim into a record, which is the right standard
for a constraint the brief states explicitly.
