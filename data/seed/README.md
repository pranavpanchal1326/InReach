# The seed: Indian startups worth writing to

`india-startups.json` is the real sample a fresh InReach database starts with.
Compose's `seed` service loads it on every `up`, and the load is idempotent:

```sh
cd api && python -m margin.seed load      # or: docker compose up
python -m margin.seed status              # what the database holds of it
```

## What is in it

**131 companies and 251 current founders**, taken from Y Combinator's own
public directory: the company rows from the `yc-oss` mirror
(`https://yc-oss.github.io/api/companies/all.json`) that
`margin.ingest.sources.yc` already ingests, and each founder roster from that
company's page on `ycombinator.com/companies`. The file was built on
2026-12-13 by `api/tools/seed.py build`. Every request went through
`margin.ingest.fetch.safe_fetch`, so robots.txt and the per-host rate limits
applied.

Each company carries `why`, the reasons it passed:

| criterion | rule | why |
|---|---|---|
| In India | YC's region tag or location string (`yc.is_india`) | the brief |
| Operating | YC status `Active` | a letter to a company that is gone is not a letter |
| Recent | batch from 2018 on | early-stage teams, where one engineer's work is visible |
| Small enough to notice you | team of 3 to 500 | below three is rarely hiring; above 500, a founder is the wrong reader |
| Reachable | a website with a registered domain | every later stage starts at the domain |
| Someone to write to | at least one current founder on the YC page | founders, not "founding engineers" |

Of YC's 6,416 companies, 232 are in India, 135 pass the first five criteria,
and 131 have a current founder listed. 41 were hiring when the file was
built. The order is hiring first, then newest batch, then name.

Which of these is worth working at for a given person is not decided here.
`margin.rank` scores each company and founder against each résumé on fit,
warrant and receptivity, and the list shows those three axes. The file only
decides who is in the pool.

## What is not in it, on purpose

- **No email addresses.** A committed file of real founders' addresses is a
  contact list, and this repository is not one. The builder keeps a founder's
  name and title only, and drops YC's bios because a bio sometimes contains an
  address. `tests/test_seed.py` fails the build if an address ever appears.
  Addresses are found after loading, by M2's own pattern and DNS stage, which
  the loader queues for each company. Most of them come out as `guessed`;
  ADR-0006 explains what the product does with a guess.
- **Nothing scraped from LinkedIn, Wellfound or any site whose terms forbid
  it.** YC's directory and the mirror are public, and both are already
  sources the live pipeline reads.

## Rebuilding it

```sh
cd api
DATABASE_URL=... TICK_TOKEN=... python tools/seed.py build --dry-run   # the selection only
DATABASE_URL=... TICK_TOKEN=... python tools/seed.py build             # about five minutes
```

A rebuild changes the file's content hash. The next `load` sees a new version
and lands only what is new: companies and founders are matched, never
duplicated, and facts are content-addressed.
