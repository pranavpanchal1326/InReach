# The legal surface — §11.10's four documents

> A product that sends mail in a person's name on their behalf needs four
> documents, and they are a day's work, not a lawyer's retainer.
>
> — BLUEPRINT.md §11.10

Appendix F carried **G24** — *"The legal documents do not exist. §11.10 names
four. None is written. This blocks any real user, and nothing else blocks on
it."* — through every revision. These are the four.

| Slug | Document | The one thing §11.10 says it must say |
| --- | --- | --- |
| [`terms`](terms.md) | Terms of use | what the user is responsible for — it is their name on the letter |
| [`privacy`](privacy.md) | Privacy policy | DPDP notice: what is collected, why, retention, the erasure route |
| [`acceptable-use`](acceptable-use.md) | Acceptable use | no bulk unsolicited commercial mail, no scraping on our behalf, no impersonation; breach ends the account |
| [`data-processing`](data-processing.md) | Data-processing note | what we hold about **recipients**, and how a recipient exercises erasure without having an account |

## How they are published

`GET /legal` lists them and `GET /legal/{slug}` serves one, both
unauthenticated — §11.10's fourth document is addressed to people who have no
account and never will, so a login in front of it would void the promise it
makes. `margin.ops.legal` reads these files; it does not hold a second copy.

## Three rules these documents are written under

1. **They describe what the code does, not what a lawyer would prefer it did.**
   Every retention window below is `handlers/retain.py`'s `RULES`; every
   survivor of a deletion is one the response body counts; the erasure route is
   the one in `margin/ops/erase.py`. A document that promised a shorter window
   than the job enforces would be the most expensive kind of wrong.
2. **Nothing is invented.** The controller's identity, postal address and
   contact mailbox are `[OPERATOR: …]` placeholders. A privacy notice naming a
   company that does not exist is not a stronger document than one that says
   who must fill the name in, and §0.4's discipline about credentials applies
   just as well to identities.
3. **They are versioned in git and dated in the file.** "Effective" is the date
   the text was written. A change to any of them is a commit, which is the only
   change history a free-tier product can honestly claim to keep.

## What is still not done

**No lawyer has read these.** They are written against the DPDP Act 2023 and
against §9.6, §9.7, §11.5 and §11.11 of the design, by the person who wrote
the system. That is enough to stop being a product with no documents at all —
G24's actual claim — and it is not enough to be advice. §11.10's own estimate
is "a day's work, not a lawyer's retainer"; the honest reading of that is that
the day's work comes first and the retainer comes before the first real user
who is not the author.
