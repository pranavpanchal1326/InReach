"""M5 — profile intake. §5.1, §7.7's axis 1, and Appendix B's note 1.

```
résumé text ──▶ extract ──▶ fields with spans ──▶ the "what we read" panel
                                                         │
writing samples ─▶ voice ──▶ ten measured features       │ correction
                                                         ▼
                                              profile.version + 1
                                                         │
                                                         ▼
                                        every candidate_score staled
                                        every unsent draft staled
```

Four modules, split along what each one is allowed to be wrong about:

- `extract` — text to fields. Deterministic, offset-preserving, and it
  abstains rather than guesses. Graded by `eval/e5_profile.py`.
- `voice` — writing samples to the ten features docs/06 specifies, then the
  samples are **discarded**. Nothing here stores prose.
- `skills` — the one vocabulary both sides of §7.7's axis 1 are normalised
  into, because a fit score between "Postgres" and "PostgreSQL" that reads
  zero is not a fit score.
- `store` — the profile row, the version bump, and the invalidation cascade
  that the bump exists to trigger.

**Why the spans are the milestone and not the fields.** §5.1's "one thing" is
that every extracted item points back at the span it came from, so the person
can see what was read before they trust what gets written. That is the same
evidence-binding idea as the letter, applied to the input — and it is why this
module stores a `quote` beside every `span` rather than only the span. The
résumé itself does not survive extraction (§9.7, and the M5 exit criterion),
so an offset into a document nobody kept is an offset into nothing. The quote
is what makes the binding outlive the upload, exactly as `fact.evidence_span`
does for the ledger.

**What `resume_ref` is.** `sha256:…` of the submitted document, and nothing
else. There is no object store in this deployment and §9.7 would not let one
hold a résumé indefinitely if there were. The digest is enough to answer the
only question worth asking of a discarded document — *is this the same file I
uploaded before?* — and it is also the proof the body was discarded, because
there is nowhere it could be.
"""

from __future__ import annotations

from margin.profile.extract import (
    FIELD_KINDS,
    Extracted,
    Extraction,
    extract_resume,
)
from margin.profile.skills import SKILL_ALIASES, normalise_skill, skill_set
from margin.profile.store import (
    STALEABLE_DRAFT_STATES,
    STATUSES,
    Correction,
    Staleness,
    apply_corrections,
    current,
    intake,
    live_fields,
    staleness,
)
from margin.profile.voice import (
    ENFORCEABLE,
    MIN_TOKENS_FOR_CONDITIONING,
    VOICE_FEATURES,
    Voice,
    conditioning_lines,
    measure_voice,
)

__all__ = [
    "ENFORCEABLE",
    "FIELD_KINDS",
    "MIN_TOKENS_FOR_CONDITIONING",
    "SKILL_ALIASES",
    "STALEABLE_DRAFT_STATES",
    "STATUSES",
    "VOICE_FEATURES",
    "Correction",
    "Extracted",
    "Extraction",
    "Staleness",
    "Voice",
    "apply_corrections",
    "conditioning_lines",
    "current",
    "extract_resume",
    "intake",
    "live_fields",
    "measure_voice",
    "normalise_skill",
    "skill_set",
    "staleness",
]
