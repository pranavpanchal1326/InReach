# 21 — Founder emails: discovery beyond the listing page

[04](04-ingestion.md) has the **verification** ladder (MX → catch-all-first → `RCPT`,
six statuses, bounce feedback). It does not have enough **discovery**. This document is
the discovery half, and its premise is the one the brief is really testing:

> The founder's email is almost never on a page that lists founder emails.
> It is in something they wrote, filed, signed, committed or published — where the
> address is incidental to the artefact.

So we do not look for directories. We look for **artefacts with an author field**.

---

## Two kinds of address, and they are not the same

| | `confirmed` | `probable` |
| --- | --- | --- |
| Origin | observed in an artefact the person authored | generated from a name + domain pattern |
| Evidence | a URL and a commit SHA / filing number | a probability |
| What it is for | sending **and** teaching the pattern model | sending only after the ladder clears it |

Every `confirmed` address does double duty: it is a contact, and it is a **label** that
collapses the pattern space for every other person at that domain. One confirmed
`arjun@zyro.in` turns twelve guesses for the CTO into one. This is why discovery is worth
far more engineering than verification — discovery is what makes verification cheap.

---

## Source A — the India-specific unlock: the statutory register

Every private limited company in India files an **email address** with the MCA, and that
address is public master data, published by the state for public inspection.

- **MCA21 "View Company/LLP Master Data"** — per-CIN lookup, free, no login. Returns
  `Email Id`, registered office, date of incorporation, directors' DINs, authorised and
  paid-up capital. One request per company; polite rate, cached forever (it changes
  perhaps yearly).
- **data.gov.in bulk MCA company master data** — state-wise CSV dumps of the same fields,
  open-licensed. This is the difference between 1,000 lookups and one download.
- **DPIIT Startup India recognised-startup directory** — gives the recognition number,
  sector, and the company's own description, which is what joins MCA rows to a brand name.
- **DIN / DIR-3 KYC** — director-level email exists but is **not public**. We do not
  attempt it. Named here so the omission is deliberate rather than accidental.

The part worth knowing: **at a company with three employees, the MCA email is very often
a founder's personal Gmail**, because that is what they had when they incorporated. It is
a `confirmed` address with a filing number as its provenance. No commercial database
mines this, because it is Indian-specific and the portal is unpleasant.

Related, same family: **IPO India patent filings** and **trademark (IP India) applications**
carry an applicant correspondence email. Deep-tech and D2C respectively.

---

## Source B — code the founder wrote

Technical founders leak their address into git. Three routes, no cloning:

1. **GitHub Events API** — `GET /users/{login}/events/public` and
   `GET /orgs/{org}/events`. `PushEvent` payloads carry `commits[].author.email` directly.
   Free, 5,000 req/h with a PAT.
2. **The `.patch` endpoint** — `https://github.com/{org}/{repo}/commit/{sha}.patch`
   begins `From: Name <email>`. One GET, no API budget spent.
3. **Package registries** — `npm view <pkg> author.email`, PyPI `PKG-INFO`
   `Author-email`, crates.io, Maven POM `<developers><email>`. Founders publish the
   company's SDK under their own account.

Filter `*@users.noreply.github.com`, bot addresses, and `*.local`. Expect a real address
on roughly a third of commits; expect near-total coverage on dev-tool and infra startups,
near-zero on D2C.

---

## Source C — the company's own site, where the address is not on the contact page

The contact page has `hello@`. The founder's address is elsewhere on the same origin:

| Where | What it yields |
| --- | --- |
| `/.well-known/security.txt` | `Contact: mailto:` — often a named engineer |
| DNS `TXT` → DMARC `rua=`/`ruf=` | a real mailbox, and proof the domain is managed |
| `MX` + SPF `include:` | the **provider**, which decides whether `RCPT` will ever work |
| RSS/Atom `<author><email>` | Hugo/Jekyll blogs emit it; founders write the early posts |
| PDF metadata on hosted decks, whitepapers, annual reports | `/Author`, `/Creator` fields |
| `mailto:` inside the **JS bundle**, not the HTML | Next.js config chunks routinely carry it |
| `sitemap.xml` → `/press`, `/media`, `/team/{name}` | pages no nav links to any more |
| **crt.sh** certificate transparency | every subdomain they ever had, including the forgotten ones with old contact pages |

crt.sh deserves its own line: it is a free, complete history of a domain's certificates,
so it surfaces `careers.`, `old.`, `staging.`, `investors.` hosts that the current site
does not link. Those stale pages are where the pre-privacy-policy contact details live.

---

## Source D — what the founder published elsewhere, with their address attached

- **Hacker News** — "Launch HN:" and the monthly "Who is hiring" threads. Founders post
  `me@company.com` in plain text and ask you to write. The HN Algolia API is free and
  fully searchable. This is the single highest-intent source in the list: the address was
  published *in order to be emailed*.
- **arXiv / Google Scholar** — deep-tech founders (AI, bio, materials) put a correspondence
  email in the PDF header. arXiv's bulk metadata is open.
- **Press-wire releases** (PRNewswire India, Business Wire India, company newsroom pages)
  end with "For media queries: name@company.com". At a seed-stage startup that person is
  a founder.
- **Conference CFPs and speaker pages** — PyCon India, Rootconf, JSFoo, FOSSAsia, Nasscom.
- **Public mailing-list archives** — Apache, Kubernetes, Linux, W3C. Public by design.
- **Devfolio / Devpost / Kaggle** profiles for founders who came out of hackathons.

---

## What we deliberately do not do

Stated here so it reads as a decision rather than a gap:

- **No LinkedIn, no Wellfound, no AngelList scraping.** Against their terms. The brief
  asks us to respect them; so does [11](11-security-compliance.md).
- **No account-enumeration endpoints.** Google's and Microsoft's sign-in flows will tell
  you whether an address exists. Using them is abuse of an authentication system, not
  verification, and the fact that it works is not a reason.
- **No purchased scraped lists.** Unknown provenance means we cannot answer "how do you
  know that?", which is the question the whole product is built to answer.
- **No DIN/KYC director emails.** Not public.

---

## Pattern inference: from one confirmed address to a whole company

Twelve canonical patterns, plus the Indian-name cases that break the naive set:

- **mononyms** — a single-token legal name has no `{last}`; `{first}@` is the only form.
- **initial-as-surname** — "Venkatesh R", "Karthik S". `{first}@` dominates; `{f}{last}`
  degenerates to two characters and is usually wrong.
- **transliteration variants** — Shreya/Shreyaa, Krishnan/Krishnann, Sidharth/Siddharth.
  Generate the variants; let MX and the ladder kill the wrong ones.
- **surname-first ordering** in some South Indian conventions.

Scoring is a per-domain Bayesian posterior, not a fixed ranking:

```
P(pattern | domain) ∝ P(pattern | provider, company_size, tld) × Π observations
```

The global prior comes from our own `confirmed` set — at Indian startups under ~20 people
`{first}@` is the dominant form, because the domain was cheap and they took the short
one. Every `confirmed` address, every `verified` probe and **every hard bounce** updates
the posterior for that domain. The bounce loop in [04](04-ingestion.md) is what closes it.

---

## Verification: the three things worth adding to [04](04-ingestion.md)

1. **Record the provider before probing, and let it set expectations.** Zoho (`mx.zoho.in`
   — very common in India), Titan, cPanel and self-hosted give usable `RCPT` signal.
   Google Workspace and Microsoft 365 return a uniform accept and rate-limit probes from
   cloud and residential IPs. Verification coverage is therefore a **function of provider
   mix**, and the honest deliverable is the distribution, not an accuracy claim.
2. **Gravatar as a zero-contact existence probe.** `GET https://gravatar.com/avatar/{md5}?d=404`
   — a `200` proves that exact address was registered by a human. No mail server is
   touched, nothing is sent, it costs nothing. Hit rate is low (developers, mostly) but a
   hit is a strong positive, and it works precisely where `RCPT` does not — on Gmail.
3. **Port 25 is the real constraint.** Residential ISPs and AWS/GCP/Azure block outbound
   25 by default. A probe fleet means a VPS on a provider that permits it (Hetzner, OVH,
   Contabo on request), which is the only recurring cash cost in the free route — and
   the IP reputation you spend there is the cost nobody prices.

---

## Cost per 1,000 founders

Self-built route, all figures checked December 2026:

| Line | Cost per 1,000 |
| --- | --- |
| MCA + data.gov.in + DPIIT bulk | ₹0 |
| GitHub API, npm/PyPI, crt.sh, HN Algolia | ₹0 |
| DNS / MX resolution | ₹0 |
| Gravatar probes | ₹0 |
| SMTP probe VPS (Hetzner CX22 ≈ €3.79/mo, ~50k probes/mo) | ≈ ₹7 |
| LLM name/entity normalisation (local Qwen, no API) | ₹0 |
| **Cash total** | **≈ ₹10 after the first month; ≈ ₹370 including the first month's VPS** |
| Engineering | 6–8 h to build, then unattended |
| IP reputation | the real price — see [04](04-ingestion.md) |

Commercial benchmarks, from their own pricing pages today:

| Vendor | Unit | Per 1,000 |
| --- | --- | --- |
| **Apollo.io** Basic, $49/seat/mo billed annually, 30,000 credits, **1 credit = 1 email** | $0.0016 | **≈ $1.63 (₹140)** |
| Apollo.io **Free**, 900 credits/month, 25-record selection limit | ₹0 | 900 addresses/month, awkward to bulk-export |
| Dedicated finders (Hunter, Snov, Findymail, Prospeo) | $0.02–0.07 | $20–70 (₹1,700–6,000) |
| Verification-only (NeverBounce, ZeroBounce) | $0.004–0.008 | $4–8 (₹350–700) |

The conclusion is not "ours is cheaper". Apollo at ₹140 per 1,000 is cheaper than our
engineering time, and saying otherwise would be dishonest. The argument for building it is
different and worth stating plainly:

**a bought address has no provenance.** It arrives as a string. Ours arrives with the
commit SHA, the filing number or the HN comment it came from — and that provenance is the
same object the email engine cites in [06](06-email-engine.md). The waterfall is not
primarily an email finder. It is the first stage of evidence collection, and the address
is a by-product.

Apollo's free 900 credits/month is nonetheless the right **control**: run it beside our
waterfall on the same sample and report where they agree, where we win on coverage, and
where they do.

---

## What gets measured, and what gets admitted

Per [14](14-roadmap.md) M3, the deliverable is a real run, not a claim:

- ~100 real Indian startup founders, full waterfall, distribution across all six statuses
  committed to `eval/results/`
- broken down **by mail provider**, with the Google Workspace share called out
- one `confirmed` address traced end-to-end back to the artefact it came from
- both cost routes priced from vendor pages, dated
- **no email sent to any real founder** — [11](11-security-compliance.md)'s
  `assertSendable()` allowlist makes that a control, not a promise

Expected honest coverage: **55–70%** reach `confirmed`, `verified` or `probable`. Anyone
quoting 95% on Indian seed-stage founders is quoting a vendor's marketing page.
