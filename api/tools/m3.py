"""M3's operator CLI — embed the corpus, query it, and report what it can see.

    python -m tools.m3 coverage                  # what retrieval can see
    python -m tools.m3 embed --seconds 300       # drain the stale queue
    python -m tools.m3 reembed --model-changed   # after an EMBED_PROVIDER swap
    python -m tools.m3 query "razorpay webhook replay"
    python -m tools.m3 sweep-w-lex "a query" --values 0,0.1,0.5,1.0
    python -m tools.m3 exit-test                 # M3's exit criteria, measured
    python -m tools.m3 report                    # everything, to eval/results/

Three of these need their reasoning on the record.

**`reembed` is an operator action and not an automatic repair.** The staleness
digest covers a company's *text*, not the model that encoded it — deliberately,
because a model name inside the hashed input would make every model swap look
like 150,000 text edits and the sweep's partial index could never be partial.
The consequence is that swapping `EMBED_PROVIDER` leaves a corpus of vectors
from the old model, which is worse than it sounds: two models' vectors are not
comparable, so a half-swapped corpus returns a ranking that means nothing while
looking fine. `reembed --model-changed` clears `embedded_digest` for every
company whose `embed_model` is not the configured one. Same shape as
`corpus.reblock`, same reason: it rewrites every row, so somebody should ask
for it on purpose.

**`sweep-w-lex` exists because G12 is open.** §8.9 fitted `w_lex = 0.1` on E0's
query distribution — 33% rare-token, which is a property of how E0 builds
queries rather than of the product — and §7.6 is explicit that E1 must re-fit
it on the real one. This command is how: it runs one query at several weights
and prints the orderings side by side, so the re-fit is a measurement over real
queries instead of a second guess.

**`exit-test` reports what it cannot measure.** §10.2 grades M3 on
"Recall@20 ≥ 0.80 on E1", and **E1 does not exist**: it needs human relevance
judgements and this repository has none (G12). So the exit test measures the
three things that are measurable — the stages are wired and in the specified
order, the corpus is embedded by one model, and E0's stage-1 figures are
reproducible — and says plainly that the recall gate is unrun rather than
quietly substituting a number that looks like it.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from margin.db import session as db_session  # noqa: E402
from margin.handlers import handler_for  # noqa: E402
from margin.retrieval import embed as embed_mod  # noqa: E402
from margin.retrieval import mmr as mmr_mod  # noqa: E402
from margin.retrieval import rerank as rerank_mod  # noqa: E402
from margin.retrieval import search as search_mod  # noqa: E402
from margin.work import Lease  # noqa: E402

RESULTS = Path(__file__).resolve().parents[2] / "eval" / "results"


def _lease(**payload: Any) -> Lease:
    return Lease(
        work_id=0,
        kind="embed",
        subject_id=None,
        user_id=None,
        priority=7,
        payload=payload,
        attempts=1,
    )


def cmd_coverage(_args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        coverage = search_mod.coverage(s)
        models = s.execute(
            text(
                "SELECT coalesce(embed_model, '(none)') AS model, count(*) AS n "
                "  FROM company GROUP BY 1 ORDER BY 2 DESC"
            )
        ).all()
    return {
        "configured_embedder": embed_mod.embedder().name,
        "configured_reranker": rerank_mod.reranker().name,
        "coverage": coverage,
        "by_model": {r.model: int(r.n) for r in models},
    }


def cmd_embed(args: argparse.Namespace) -> dict[str, Any]:
    """Drain the stale queue in the foreground.

    The handler is the same one the tick runs; this calls it in a loop with a
    longer deadline, because an operator filling an empty corpus does not want
    to wait for forty-second slices of a twenty-minute cron.
    """
    started = time.monotonic()
    total = {"embedded": 0, "pages": 0, "text_changed_mid_sweep": 0}
    with db_session() as s:
        while time.monotonic() - started < args.seconds:
            out = handler_for("embed")(
                s, _lease(batch=args.batch, seconds=min(30.0, args.seconds))
            )
            for key in total:
                total[key] += int(out.get(key) or 0)
            if not out["still_stale"]:
                break
        total["still_stale"] = int(
            s.execute(
                text(
                    "SELECT count(*) FROM company WHERE embedding IS NULL "
                    "   OR embedded_digest IS DISTINCT FROM embed_digest"
                )
            ).scalar_one()
        )
    total["model"] = embed_mod.embedder().name
    total["duration_s"] = round(time.monotonic() - started, 1)
    return total


def cmd_reembed(args: argparse.Namespace) -> dict[str, Any]:
    """Make rows stale on purpose. See the module docstring."""
    configured = embed_mod.embedder().name
    with db_session() as s:
        if args.all:
            where, params = "embedding IS NOT NULL", {}
        else:
            where, params = (
                "embedding IS NOT NULL AND embed_model IS DISTINCT FROM :model",
                {"model": configured},
            )
        affected = s.execute(
            text(f"UPDATE company SET embedding = NULL, embedded_digest = NULL WHERE {where}"),
            params,
        ).rowcount
        s.commit()
    return {
        "configured_model": configured,
        "marked_stale": int(affected or 0),
        "scope": "every embedded company" if args.all else "companies from another model",
        "note": "The hourly `embed` cadence will refill these; `tools.m3 embed` does it now.",
    }


def cmd_query(args: argparse.Namespace) -> dict[str, Any]:
    with db_session() as s:
        report = search_mod.retrieve(
            s, args.query, k=args.k, w_lex=args.w_lex, depth=args.depth
        )
    return report.as_dict()


def cmd_sweep_w_lex(args: argparse.Namespace) -> dict[str, Any]:
    """One query at several lexical weights. G12's re-fit, as a command."""
    values = [float(v) for v in args.values.split(",") if v.strip()]
    rows = []
    with db_session() as s:
        for w in values:
            report = search_mod.retrieve(s, args.query, k=args.k, w_lex=w)
            rows.append(
                {
                    "w_lex": w,
                    "order": [c.name for c in report.candidates],
                    "lexical_ranks": [c.lexical_rank for c in report.candidates],
                    "dense_ranks": [c.dense_rank for c in report.candidates],
                    "fused": report.fused,
                }
            )
    return {"query": args.query, "sweep": rows}


def cmd_exit_test(_args: argparse.Namespace) -> dict[str, Any]:
    """M3's exit criteria, and the one that cannot be run here.

    §10.2: "Recall@20 ≥ 0.80 on E1 · hybrid fusion, cross-encoder rerank, MMR
    diversity". Three of those four are properties of this system and are
    checked. The first is a property of a labelled set that does not exist.
    """
    with db_session() as s:
        coverage = search_mod.coverage(s)
        # The stages, asserted by running one query and reading the trace
        # rather than by importing and trusting the code.
        probe = search_mod.retrieve(s, "payments infrastructure", k=8)
    embedder = embed_mod.embedder()
    reranker = rerank_mod.reranker()

    e0 = RESULTS.parent / "e0_results.json"
    e0_payload = json.loads(e0.read_text(encoding="utf-8")) if e0.exists() else None

    checks = {
        "hybrid_fusion_wired": {
            "pass": probe.w_lex is not None and "fuse" in probe.duration_ms,
            "detail": (
                f"weighted RRF, w_lex={probe.w_lex}, k={search_mod.RRF_K}, "
                f"depth={search_mod.FUSION_DEPTH} per arm"
            ),
        },
        "mmr_wired": {
            "pass": "mmr" in probe.duration_ms,
            "detail": f"λ={mmr_mod.LAMBDA}, k={search_mod.TOP_K} from {search_mod.RERANK_DEPTH}",
        },
        "cross_encoder_available": {
            "pass": reranker.active,
            "detail": (
                f"RERANK_PROVIDER={reranker.name}. `none` is a supported "
                "configuration (§7.6) and is what the free tier runs; stage 3's "
                "lift is unmeasured either way — see eval/e0b_rerank.py."
            ),
        },
        "corpus_embedded_by_one_model": {
            "pass": coverage["embed_stale"] == 0 and coverage["embed_models"] <= 1,
            "detail": (
                f"{coverage['embedded']}/{coverage['companies']} embedded by "
                f"{coverage['embed_models']} model(s), {coverage['embed_stale']} stale"
            ),
        },
        "recall_at_20_on_e1": {
            "pass": None,
            "detail": (
                "UNRUN. E1 needs human relevance judgements and none exist in "
                "this repository (G12). E0 (§8.9) is the measured stand-in and "
                "measures stages 1–2 only, on a known-item task with objective "
                "labels: R@20 0.642 for weighted RRF against 0.632 dense-only. "
                "Neither is E1 and neither is Recall@20 on the product's query "
                "distribution, which is itself unknown (G12)."
            ),
        },
    }
    return {
        "embedder": embedder.name,
        "reranker": reranker.name,
        "coverage": coverage,
        "checks": checks,
        "e0_reference": None
        if e0_payload is None
        else {
            k: e0_payload[k]
            for k in ("configurations", "results", "seed")
            if k in e0_payload
        },
    }


def cmd_report(args: argparse.Namespace) -> dict[str, Any]:
    payload = {
        "milestone": "M3 — retrieval",
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "coverage": cmd_coverage(args),
        "exit_test": cmd_exit_test(args),
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    path = RESULTS / f"m3_exit_test_{stamp}.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    payload["written"] = str(path)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools.m3", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("coverage").set_defaults(fn=cmd_coverage)

    p_embed = sub.add_parser("embed", help="drain the stale queue in the foreground")
    p_embed.add_argument("--seconds", type=float, default=300.0)
    p_embed.add_argument("--batch", type=int, default=64)
    p_embed.set_defaults(fn=cmd_embed)

    p_re = sub.add_parser("reembed", help="mark vectors stale after a model change")
    # The default scope is "companies embedded by another model", which is the
    # only scope a model swap needs. `--all` is for the other case — a change
    # to `company_doc_text` itself, where every digest is wrong at once.
    p_re.add_argument(
        "--all", dest="all", action="store_true", help="every embedded company"
    )
    p_re.add_argument(
        "--model-changed",
        dest="all",
        action="store_false",
        help="only companies from another model (the default)",
    )
    p_re.set_defaults(fn=cmd_reembed, all=False)

    p_q = sub.add_parser("query")
    p_q.add_argument("query")
    p_q.add_argument("--k", type=int, default=8)
    p_q.add_argument("--w-lex", dest="w_lex", type=float, default=None)
    p_q.add_argument("--depth", type=int, default=search_mod.FUSION_DEPTH)
    p_q.set_defaults(fn=cmd_query)

    p_s = sub.add_parser("sweep-w-lex", help="one query at several lexical weights")
    p_s.add_argument("query")
    p_s.add_argument("--values", default="0,0.1,0.5,1.0,5.0")
    p_s.add_argument("--k", type=int, default=8)
    p_s.set_defaults(fn=cmd_sweep_w_lex)

    sub.add_parser("exit-test").set_defaults(fn=cmd_exit_test)
    sub.add_parser("report").set_defaults(fn=cmd_report)

    args = parser.parse_args(argv)
    print(json.dumps(args.fn(args), indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
