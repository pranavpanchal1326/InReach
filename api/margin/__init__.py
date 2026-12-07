"""InReach — the control plane and schema of record.

The package is named `margin` on disk and stays that way. The product was
renamed to InReach after M1 shipped, and the import path, the database names
and `margin-web` were kept by decision, not by neglect: `MANIFEST.sha256` and
`appendix_b.lock.json` pin shipped migrations and the reflected schema, so a
cosmetic rename cannot pay for itself. See `docs/18-flow-and-voice.md`
("The name, decided"). This mismatch is not a defect to be tidied up.

BLUEPRINT.md §7.1 states the one architectural rule this package exists to
enforce: nothing calls the next stage directly. Every stage writes rows to
`work_item` and a worker claims them.
"""

__version__ = "0.1.0"
