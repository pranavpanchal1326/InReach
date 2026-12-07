"""
E5 — Résumé extraction, field-level precision and recall
========================================================

BLUEPRINT §10.2's exit criterion for M5 is a number:

    field-level F1 >= 0.90 on a labelled set of résumés

This file is that measurement. **It is E5, and §10.2's criterion calls it E1.**
That is not a typo in either place: the repository carries two incompatible
E-schemes. docs/09's table numbers nine sets with E1 as résumé → facts, which
is this one; §8.2 numbers five with E1 as the 120-query graded-relevance
retrieval set, which needs human judges and still does not exist. §8.2 is
operative because every eval actually built follows it, so this set took a new
number there rather than a number already spoken for, and §10.2's wording was
left alone rather than edited to agree with work done after it. §8.2 carries
the full note.

It is also the eval in this project with the weakest epistemic standing, and the
reason is worth stating before the number rather than after it.

**The labeller and the extractor's author are the same person.** The set in
`e5_resumes.json` was written to be a fair sample of what S1 will be pasted,
and it was written by somebody who knew what `margin/profile/extract.py` keys
on. That is a real bias with a known direction: it inflates the score. E0's
whole argument for itself was that "the labels are objective, so the person who
wants a particular answer cannot produce it by labelling", and E5 does not have
that property. What it has instead:

  1. **The labels are what a reader would say, not what the extractor emits.**
     Several are deliberately beyond what the current rules can reach — r07's
     `Chargebee` sits on a `Role, Company` line with the dates below it, which
     is precisely the layout `_experience` anchors on and cannot parse. Those
     labels were left in. A set trimmed to what passes is not a set.
  2. **Each document names its own difficulty**, so a regression reports which
     shape broke rather than only that the mean fell.
  3. **The honest reading is reported alongside the headline**: a per-kind
     table, because a single F1 over all kinds is dominated by whichever kind
     is most numerous (skills, by a factor of four), and an extractor that
     nailed skills and found no employers would still clear 0.90.

What would fix the bias is résumés this project did not write — a public corpus
with third-party labels, or eight résumés from people who have never seen the
code. Neither exists here, so §10.2's criterion is reported as *measured under
a stated bias*, and `docs/milestones/m5-exit-report.md` says so in the same
words.

Scoring
-------
Per `(kind, value)` pair, set-valued, case-insensitive on values the extractor
canonicalises (skills) and exact on the others:

    precision = |predicted ∩ labelled| / |predicted|
    recall    = |predicted ∩ labelled| / |labelled|
    F1        = harmonic mean

A field the extractor marked `unsure` counts as **predicted**, not as an
abstention. That is the strict reading and it is the right one: `unsure` still
puts the claim in front of the person in S1, so a wrong `unsure` field is a
wrong field. The run reports what the score would be if abstentions were
excused, as a second line, so the cost of the strictness is visible.

A second check runs alongside, and it is pass/fail rather than scored: **every
emitted span holds its own quote**, over every field of every document, and
again over the same documents with CRLF line endings. §5.1's invariant is not a
quality metric — an extractor that is 0.95 accurate and reports the wrong
offsets is not 95% useful, it is unusable, because the correction screen is
what the fields are for.

Run: python eval/e5_profile.py
     python eval/e5_profile.py --json eval/results/e5_profile_<stamp>.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "api"))

from margin.profile.extract import extract_resume  # noqa: E402
from margin.profile.skills import normalise_skill  # noqa: E402

SET = os.path.join(HERE, "e5_resumes.json")

#: §10.2's bar.
F1_TARGET = 0.90

#: Kinds E5 scores. `link`, `employment_period` and `degree` are extracted and
#: not scored: the first is a URL whose canonical form is not settled (a bare
#: host, a full URL, with or without a scheme), and the other two are labelled
#: only where the document is unambiguous, which makes their denominators too
#: small for a rate to mean anything. They are counted and reported as raw
#: totals so the omission is visible rather than silent.
SCORED = ("name", "email", "phone", "employer", "role", "institution", "skill", "artefact")
REPORTED_ONLY = ("link", "employment_period", "degree")

#: Kinds whose values the extractor canonicalises, so comparison is on the
#: canonical form rather than on the document's spelling.
CANONICAL = {"skill"}


def canonical(kind: str, value: str) -> str:
    if kind in CANONICAL:
        return normalise_skill(value)
    return " ".join((value or "").split())


def score_one(document: dict) -> dict:
    text = document["text"]
    labels = {k: set(v) for k, v in document["labels"].items()}
    extraction = extract_resume(text)

    # §5.1's invariant, on this document and on its CRLF twin. Pass/fail, not
    # scored — see the module docstring.
    spans_hold = all(text[a:b] == f.quote for f in extraction.fields for a, b in [f.span])
    crlf = text.replace("\n", "\r\n")
    crlf_fields = extract_resume(crlf).fields
    crlf_holds = all(crlf[a:b] == f.quote for f in crlf_fields for a, b in [f.span])
    crlf_same = [(f.kind, f.value) for f in crlf_fields] == [
        (f.kind, f.value) for f in extraction.fields
    ]

    per_kind: dict[str, dict] = {}
    for kind in SCORED:
        gold = {canonical(kind, v) for v in labels.get(kind, set())}
        predicted = {canonical(kind, f.value) for f in extraction.by_kind(kind)}
        sure = {
            canonical(kind, f.value)
            for f in extraction.by_kind(kind)
            if f.status != "unsure"
        }
        hit = gold & predicted
        per_kind[kind] = {
            "labelled": len(gold),
            "predicted": len(predicted),
            "correct": len(hit),
            "missed": sorted(gold - predicted),
            "spurious": sorted(predicted - gold),
            # The lenient variant: abstentions excused, so a field the
            # extractor flagged `unsure` costs nothing.
            "correct_if_unsure_excused": len(gold & sure),
            "predicted_if_unsure_excused": len(sure),
        }

    return {
        "id": document["id"],
        "difficulty": document["difficulty"],
        "characters": extraction.characters,
        "layout_warning": extraction.layout_warning,
        "unsure": len(extraction.unsure),
        "spans_hold": spans_hold,
        "crlf_spans_hold": crlf_holds,
        "crlf_values_identical": crlf_same,
        "per_kind": per_kind,
        "reported_only": {k: len(extraction.by_kind(k)) for k in REPORTED_ONLY},
    }


def prf(correct: int, predicted: int, labelled: int) -> dict:
    precision = correct / predicted if predicted else 0.0
    recall = correct / labelled if labelled else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "correct": correct,
        "predicted": predicted,
        "labelled": labelled,
    }


def run() -> dict:
    with open(SET, encoding="utf-8") as fh:
        corpus = json.load(fh)
    documents = corpus["resumes"]
    rows = [score_one(d) for d in documents]

    totals: dict[str, dict] = {}
    for kind in SCORED:
        correct = sum(r["per_kind"][kind]["correct"] for r in rows)
        predicted = sum(r["per_kind"][kind]["predicted"] for r in rows)
        labelled = sum(r["per_kind"][kind]["labelled"] for r in rows)
        totals[kind] = prf(correct, predicted, labelled)

    micro = prf(
        sum(t["correct"] for t in totals.values()),
        sum(t["predicted"] for t in totals.values()),
        sum(t["labelled"] for t in totals.values()),
    )
    lenient = prf(
        sum(r["per_kind"][k]["correct_if_unsure_excused"] for r in rows for k in SCORED),
        sum(r["per_kind"][k]["predicted_if_unsure_excused"] for r in rows for k in SCORED),
        sum(r["per_kind"][k]["labelled"] for r in rows for k in SCORED),
    )
    # The macro average is the one that cannot be carried by the skills
    # column. Kinds with no labels anywhere are left out of it.
    scored_kinds = [k for k in SCORED if totals[k]["labelled"]]
    macro = round(sum(totals[k]["f1"] for k in scored_kinds) / len(scored_kinds), 4)

    invariant = all(
        r["spans_hold"] and r["crlf_spans_hold"] and r["crlf_values_identical"]
        for r in rows
    )

    # A perfect score is a statement about the set, not only about the
    # extractor, and the report says so rather than leaving a reader to
    # conclude the problem is solved. Every document here was fixed *by*
    # changing the extractor (five defects: the bare `work` heading, the
    # missing analytics vocabulary, dates on the line below the title, skills
    # mined out of job titles, and the project name losing to its URL), which
    # means the set has done its job and has stopped discriminating.
    saturated = micro["f1"] >= 1.0 and macro >= 1.0

    return {
        "eval": "E5",
        "what": "résumé field extraction, precision and recall per field kind",
        "criterion": f"BLUEPRINT §10.2: field-level F1 >= {F1_TARGET}",
        "bias": (
            "the labelled set was written by the extractor's author; the direction "
            "of the bias is upward and it is not corrected for. See the module "
            "docstring and docs/milestones/m5-exit-report.md."
        ),
        "documents": len(documents),
        "generated_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "micro_f1": micro["f1"],
        "macro_f1": macro,
        "micro": micro,
        "lenient_micro": lenient,
        "per_kind": totals,
        "span_invariant_holds": invariant,
        "saturated": saturated,
        "saturation_note": (
            (
                "Every document in the set now scores perfectly. This set has "
                "stopped measuring: it can no longer distinguish an extractor "
                "that got better from one that got narrower. Extend it with "
                "layouts nobody here has looked at before citing the number as "
                "evidence of anything but regression safety."
            )
            if saturated
            else None
        ),
        "per_document": rows,
        "verdict": (
            "PASS" if micro["f1"] >= F1_TARGET and macro >= F1_TARGET and invariant else "FAIL"
        ),
    }


def _wrap(sentence: str, width: int = 70) -> list[str]:
    words, lines, row = sentence.split(), [], ""
    for word in words:
        if len(row) + len(word) + 1 > width:
            lines.append(row)
            row = word
        else:
            row = f"{row} {word}".strip()
    if row:
        lines.append(row)
    return lines


def report(result: dict) -> None:
    print()
    print("E5 — résumé field extraction")
    print("=" * 64)
    print(f"documents       {result['documents']}")
    print(f"span invariant  {'holds' if result['span_invariant_holds'] else 'BROKEN'}")
    print()
    print(f"{'kind':<16}{'P':>8}{'R':>8}{'F1':>8}{'gold':>7}{'pred':>7}")
    print("-" * 64)
    for kind, row in result["per_kind"].items():
        print(
            f"{kind:<16}{row['precision']:>8.3f}{row['recall']:>8.3f}"
            f"{row['f1']:>8.3f}{row['labelled']:>7}{row['predicted']:>7}"
        )
    print("-" * 64)
    m = result["micro"]
    print(
        f"{'micro':<16}{m['precision']:>8.3f}{m['recall']:>8.3f}{m['f1']:>8.3f}"
        f"{m['labelled']:>7}{m['predicted']:>7}"
    )
    print(f"{'macro F1':<16}{result['macro_f1']:>24.3f}")
    print(
        f"{'micro, lenient':<16}{result['lenient_micro']['f1']:>24.3f}"
        "   (fields marked unsure excused)"
    )
    print()
    print("per document")
    print("-" * 64)
    for row in result["per_document"]:
        missed = sum(len(k["missed"]) for k in row["per_kind"].values())
        spurious = sum(len(k["spurious"]) for k in row["per_kind"].values())
        print(f"  {row['id']:<28} missed {missed:<3} spurious {spurious:<3} unsure {row['unsure']}")
        if missed or spurious:
            for kind, k in row["per_kind"].items():
                if k["missed"]:
                    print(f"      - {kind} missed: {k['missed']}")
                if k["spurious"]:
                    print(f"      + {kind} spurious: {k['spurious']}")
        print(f"      ({row['difficulty']})")
    print()
    print(f"criterion  {result['criterion']}")
    print(f"verdict    {result['verdict']}")
    if result.get("saturated"):
        print()
        print("SATURATED — read this before citing the score:")
        for line in _wrap(result["saturation_note"]):
            print(f"  {line}")
    print()
    print("Read the bias note before citing this number:")
    print(f"  {result['bias']}")
    print()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", help="also write the full report here")
    args = parser.parse_args()

    result = run()
    report(result)
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=1, ensure_ascii=False)
        print(f"wrote {args.json}")
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
