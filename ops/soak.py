"""M0 exit test 1 — `/tick` advances work unattended.

> **M0 Foundations** — `/tick` advances work unattended for 72 h

This drives the real HTTP endpoint the way GitHub Actions drives it: a bearer
token, a `budget_ms`, nothing else. It is unattended in the sense that matters —
no process supervises the worker, the schedule is outside it, and the harness
only posts and records.

What it proves, and how:

| Claim | Mechanism |
|---|---|
| no tick fails | every response status recorded; any non-200 is a failure |
| no item is processed twice | `soak.processed.work_id` is a primary key (`ops/soak_probe.py`) |
| overlapping ticks are safe | every Nth tick is fired twice, concurrently |
| an evicted worker loses nothing | `--chaos-every` loads the queue, then kills the server while it is draining; the dead worker's committed leases must expire and be recovered |
| nothing is left stuck | at the end: zero expired leases, zero `failed`, empty backlog |
| it does not degrade | tick duration and database size are compared first decile to last |
| the alert would have fired | `/health` staleness is sampled throughout |

**On wall-clock time.** 72 hours is 216 ticks at §7.2's `*/20` cadence. The
default run is exactly that: 216 ticks, 1,200 s apart. `--interval` compresses
the gap between ticks so the same 216-tick sequence, the same overlaps and the
same evictions can be verified in minutes; what compression cannot test is
anything that only appears with elapsed time — a token expiring, a connection
pooler idling out, a slow leak. A compressed run is a real test of the control
plane's logic and an incomplete test of its endurance, and the report says which
one it was rather than letting the number stand unqualified.

    # the M0 exit test, as specified
    python ops/soak.py --ticks 216 --interval 1200

    # the same sequence, compressed — logic only
    python ops/soak.py --ticks 216 --interval 2 --chaos-every 60
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "api"
RESULTS = ROOT / "eval" / "results"

PYTHON = str(Path(sys.executable))
VENV_PYTHON = API / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _python() -> str:
    return str(VENV_PYTHON) if VENV_PYTHON.exists() else PYTHON


def _post(url: str, token: str, budget_ms: int, trace: str, timeout: float) -> dict:
    body = json.dumps({"budget_ms": budget_ms}).encode()
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Idempotency-Key": trace,
        },
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed localhost URL
            payload = json.loads(resp.read() or b"{}")
            # `http_status`, not `status`: the response bodies have a `status`
            # field of their own ("ok" / "degraded"), and spreading the payload
            # over an HTTP code silently replaced 503 with the word "degraded".
            return {
                **payload,
                "http_status": resp.status,
                "latency_ms": int((time.monotonic() - started) * 1000),
            }
    except urllib.error.HTTPError as exc:
        return {
            "http_status": exc.code,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "error": exc.reason,
        }
    except Exception as exc:  # noqa: BLE001 - a dead server is a result, not a crash
        return {
            "http_status": 0,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "error": f"{type(exc).__name__}: {exc}",
        }


def _get(url: str, timeout: float = 10.0, token: str | None = None) -> dict:
    # `token` is for M10's operator routes. `/health` is unauthenticated on
    # purpose (a probe should hold no credential) and `/ops/*` is not, so the
    # one reader has to be able to present a bearer token for the second.
    if token:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                return {**json.loads(resp.read() or b"{}"), "http_status": resp.status}
        except urllib.error.HTTPError as exc:
            return {"http_status": exc.code}
        except Exception as exc:  # noqa: BLE001
            return {"http_status": 0, "error": str(exc)}
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
            return {**json.loads(resp.read() or b"{}"), "http_status": resp.status}
    except urllib.error.HTTPError as exc:
        try:
            return {**json.loads(exc.read() or b"{}"), "http_status": exc.code}
        except Exception:  # noqa: BLE001
            return {"http_status": exc.code}
    except Exception as exc:  # noqa: BLE001
        return {"http_status": 0, "error": str(exc)}


class Server:
    """The worker under test, started and restartable the way a free Space is:
    without warning, and with all of its state in Postgres (§9.8)."""

    def __init__(self, port: int, env: dict[str, str], log_path: Path) -> None:
        self.port = port
        self.env = env
        self.log_path = log_path
        self.proc: subprocess.Popen | None = None
        self.restarts = 0

    def start(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = self.log_path.open("ab")
        self.proc = subprocess.Popen(
            [_python(), "-m", "uvicorn", "margin.app:app", "--host", "127.0.0.1",
             "--port", str(self.port), "--log-level", "warning"],
            cwd=API,
            env=self.env,
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )
        self.wait_ready()

    def wait_ready(self, seconds: float = 60.0) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if _get(f"http://127.0.0.1:{self.port}/health").get("http_status") in (200, 503):
                return
            time.sleep(0.25)
        raise SystemExit(f"server did not come up on port {self.port}; see {self.log_path}")

    def kill(self) -> None:
        """Kill the worker, and on Windows kill the *tree*.

        `python -m uvicorn` under a PyManager venv is two processes: the venv's
        `python.exe` re-execs the real interpreter, which is the one that binds
        the port. `Popen.kill` ends only the launcher. The grandchild keeps
        serving, so `wait_ready` finds a healthy `/health`, the harness records
        a restart that did not happen, and the eviction lands on a worker that
        is still answering — which is exactly what one 1,008-tick run showed:
        0 of 8 evictions landed, and two orphans were still listening on the
        port afterwards. `taskkill /T` ends the tree the way an eviction does.
        """
        if self.proc and self.proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(self.proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                self.proc.kill()
            self.proc.wait(timeout=30)

    def restart(self) -> None:
        self.kill()
        self.restarts += 1
        self.start()

    def stop(self) -> None:
        self.kill()
        try:
            self._log.close()
        except Exception:  # noqa: BLE001
            pass


def _sql(url: str, statement: str) -> list[tuple]:
    from sqlalchemy import create_engine, text

    engine = create_engine(url, future=True)
    try:
        with engine.begin() as conn:
            result = conn.execute(text(statement))
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--profile",
        choices=("m0", "m10"),
        default="m0",
        help=(
            "m0 (default): §10.2's M0 row, 216 ticks = 72 h. "
            "m10: §10.2's M10 row, 1,008 ticks = 14 days, and it additionally "
            "samples §9.3's dashboard and evaluates §9.4's alerts from outside "
            "the tick on every sample."
        ),
    )
    ap.add_argument(
        "--ticks",
        type=int,
        default=None,
        help="216 = 72 h at */20 (M0's default); 1008 = 14 days (M10's)",
    )
    ap.add_argument("--interval", type=float, default=1200.0, help="seconds between ticks")
    ap.add_argument("--budget-ms", type=int, default=200_000)
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--feed", type=int, default=12, help="items enqueued per tick")
    ap.add_argument("--overlap-every", type=int, default=7, help="0 to disable")
    ap.add_argument("--chaos-every", type=int, default=37, help="0 to disable; kills the worker")
    ap.add_argument(
        "--chaos-burst",
        type=int,
        default=120,
        help=(
            "extra items enqueued before a chaos tick, so the tick is still "
            "running when the worker is killed. The probe handler takes tens "
            "of milliseconds, so without a burst a four-item tick finishes "
            "before the kill lands and the eviction tests nothing."
        ),
    )
    ap.add_argument("--url", help="attach to a running worker instead of starting one")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    # §10.2's two unattended rows are the same sequence at two lengths: M0's
    # "72 h" is 216 ticks of §7.2's */20 cadence and M10's "14 days" is 1,008.
    # Resolved here so that `--ticks` still overrides either, and so that the
    # number in the report is the number that ran.
    if args.ticks is None:
        args.ticks = 1008 if args.profile == "m10" else 216
    prefix = f"{args.profile}_soak"
    m10 = args.profile == "m10"

    database_url = os.environ.get("DATABASE_URL")
    token = os.environ.get("TICK_TOKEN")
    if not database_url or not token:
        raise SystemExit("DATABASE_URL and TICK_TOKEN must be set")
    if database_url.startswith(("postgres://", "postgresql://")) and "+psycopg" not in database_url:
        database_url = "postgresql+psycopg://" + database_url.split("://", 1)[1]

    simulated_hours = args.ticks * 1200 / 3600
    wall_seconds = args.ticks * args.interval
    started_at = datetime.now(UTC)
    stamp = started_at.strftime("%Y%m%dT%H%M%SZ")
    out = args.out or RESULTS / f"{prefix}_{stamp}.json"

    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "TICK_TOKEN": token,
        "MARGIN_EXTRA_HANDLERS": "soak_probe",
        # Three of §7.4's sources cannot run without an operator file —
        # ADR-0003: `www.data.gov.in/robots.txt` is `Disallow: /`, so MCA and
        # DPIIT are snapshot-only and §0.4 commits no snapshot. Their daily
        # cadences are due on the first tick of a fresh database, and they then
        # fail every attempt until `attempts` runs out, for a reason that has
        # nothing to do with the control plane: a 1,008-tick run failed
        # `no_failed_items` on exactly two items, `mca` and `dpiit`, with
        # "no snapshot in MARGIN_SNAPSHOT_DIR" as the recorded error. The drill
        # already sets this and says so; the soak now does the same.
        "INGEST_ENABLED": "false",
        "PYTHONPATH": str(ROOT / "ops") + os.pathsep + os.environ.get("PYTHONPATH", ""),
        "PYTHONUNBUFFERED": "1",
    }

    server: Server | None = None
    if args.url:
        base = args.url.rstrip("/")
    else:
        server = Server(args.port, env, RESULTS / f"{prefix}_{stamp}.worker.log")
        server.start()
        base = f"http://127.0.0.1:{args.port}"

    sys.path.insert(0, str(API))
    lease_seconds = int(os.environ.get("LEASE_SECONDS", "300"))
    sys.path.insert(0, str(ROOT / "ops"))
    os.environ.update({"DATABASE_URL": database_url, "TICK_TOKEN": token})
    from margin import work  # noqa: E402
    from margin.db import session as db_session  # noqa: E402

    # Clear anything a previous run left, so a soak measures itself.
    _sql(database_url, "DROP SCHEMA IF EXISTS soak CASCADE")
    _sql(database_url, "DELETE FROM work_item WHERE kind = 'soak_probe'")

    print(
        f"soak  {args.ticks} ticks x {args.interval:g}s  "
        f"(= {simulated_hours:.0f} simulated hours at */20, {wall_seconds / 3600:.2f} h wall clock)"
    )

    records: list[dict] = []
    health_samples: list[dict] = []
    #: M10. One entry per sample: what §9.3's dashboard answered and what
    #: §9.4's four conditions read, from **outside** the tick. The second half
    #: is the only reader that can see "no successful tick in 2 h"
    #: (`margin.ops.alerts`), so this list is also the evidence that the
    #: condition the in-tick evaluator is blind to was being watched by
    #: somebody for the whole run.
    ops_samples: list[dict] = []
    enqueued = 0
    forced_expiries = 0
    evictions_attempted = 0
    evictions_landed = 0
    leases_left_by_eviction = 0
    pool = ThreadPoolExecutor(max_workers=4)

    try:
        for n in range(1, args.ticks + 1):
            # A real source would enqueue; here the feeder stands in for M1 so
            # the queue is never empty and the loop is actually under load.
            with db_session() as s:
                for i in range(args.feed):
                    if work.enqueue(s, "soak_probe", dedupe_key=f"soak:{stamp}:{n}:{i}") is not None:
                        enqueued += 1

            if args.chaos_every and n % args.chaos_every == 0 and server is not None:
                # Evict the worker while it holds leases, then let the next tick
                # pick them up. §9.8: "No data is lost: all state is in Postgres."
                #
                # The eviction has to land *inside* a tick, after `work.claim`
                # committed and before the items it leased are completed. That
                # window is what §7.11's lease exists for, and it is narrow:
                # the probe handler takes tens of milliseconds, so a four-item
                # tick is over in ~200 ms. An earlier version of this harness
                # slept 0.5 s and then killed an idle worker — every tick still
                # returned 200, no lease was ever left behind, and the recovery
                # check passed on a run where nothing had been recovered.
                #
                # So the queue is loaded first. A burst makes the tick take
                # seconds, the kill lands mid-drain, and the leases the dead
                # worker held are committed rows nobody will complete.
                with db_session() as s:
                    for i in range(args.chaos_burst):
                        if work.enqueue(s, "soak_probe", dedupe_key=f"soak:{stamp}:{n}:burst:{i}") is not None:
                            enqueued += 1

                future = pool.submit(_post, f"{base}/tick", token, args.budget_ms, f"soak-{n}-chaos", 120)
                # Wait for a *committed lease*, not for the clock. What this
                # replaced was `time.sleep(min(0.5, max(0.2, interval / 4)))`,
                # which assumed the burst made the tick outlast the sleep. On
                # a fast run it did not: a full 1,008-tick run killed eight
                # workers that had already answered, landed 0 evictions out of
                # 8, and the three recovery checks failed because there was
                # nothing left to recover. That is the same defect the comment
                # above describes, in its other direction — a race whose
                # outcome decided whether recovery was tested at all.
                #
                # `work.claim` commits the lease before the handler runs, so a
                # `leased` row is proof the worker is holding work it has not
                # finished. Killing on that is deterministic. If no lease ever
                # appears within the deadline the kill still happens, lands on
                # an idle worker, and `landed` records it as not landed.
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if _sql(
                        database_url,
                        "SELECT count(*) FROM work_item "
                        "WHERE kind = 'soak_probe' AND state = 'leased'",
                    )[0][0]:
                        break
                    time.sleep(0.05)
                server.restart()
                killed = future.result()
                # A tick that still answered 200 was not interrupted. That is
                # recorded rather than assumed, because it is the difference
                # between testing recovery and testing nothing.
                landed = killed.get("http_status") != 200
                evictions_attempted += 1
                evictions_landed += 1 if landed else 0
                left_behind = _sql(
                    database_url,
                    "SELECT count(*) FROM work_item WHERE kind = 'soak_probe' AND state = 'leased'",
                )[0][0]
                leases_left_by_eviction += int(left_behind)
                records.append(
                    {
                        "tick": n,
                        "kind": "chaos",
                        "eviction_landed_mid_tick": landed,
                        "leases_left_behind": int(left_behind),
                        **killed,
                    }
                )
                # A lease lasts LEASE_SECONDS (300 by default), so on a
                # compressed run it cannot expire on its own and the recovery
                # path would go untested. Age the leases the evicted worker was
                # holding so the next tick has to recover them. This is an
                # intervention, so the report records that it happened rather
                # than presenting the result as if time had passed.
                if args.interval < lease_seconds and left_behind:
                    aged = _sql(
                        database_url,
                        """
                        UPDATE work_item SET lease_until = now() - interval '1 second'
                         WHERE kind = 'soak_probe' AND state = 'leased'
                        RETURNING work_id
                        """,
                    )
                    forced_expiries += len(aged)
                if n < args.ticks:
                    time.sleep(args.interval)
                continue

            traces = [f"soak-{n}"]
            if args.overlap_every and n % args.overlap_every == 0:
                traces.append(f"soak-{n}-overlap")

            futures = [
                pool.submit(_post, f"{base}/tick", token, args.budget_ms, trace, 300)
                for trace in traces
            ]
            for trace, future in zip(traces, futures, strict=True):
                result = future.result()
                records.append({"tick": n, "kind": "overlap" if "overlap" in trace else "tick", **result})

            if n % max(1, args.ticks // 24) == 0:
                health = _get(f"{base}/health")
                health_samples.append(
                    {
                        "tick": n,
                        **{
                            k: health.get(k)
                            for k in ("http_status", "status", "seconds_since_last_tick", "failed_items")
                        },
                    }
                )
                if m10:
                    # The outside reader §9.4's third condition needs, running
                    # on the same cadence as the health probe. `evaluate`
                    # rather than `read`, because an episode nobody records is
                    # not an alert — and `observed_by = 'reader'` is how the
                    # row says it was seen from out here.
                    dash = _get(f"{base}/ops/dashboard", token=token)
                    alerts = _post(
                        f"{base}/ops/alerts/evaluate",
                        token,
                        args.budget_ms,
                        f"soak-{n}-alerts",
                        60,
                    )
                    ops_samples.append(
                        {
                            "tick": n,
                            "dashboard_status": dash.get("http_status"),
                            "dashboard_numbers": sorted(
                                k for k in dash if k not in ("http_status", "trace_id")
                            ),
                            "uncertain_outbox": (dash.get("uncertain_outbox") or {}).get("count"),
                            "alerts_status": alerts.get("http_status"),
                            "opened": alerts.get("opened"),
                            "closed": alerts.get("closed"),
                            "firing": [
                                a.get("alert_key") for a in (alerts.get("firing") or [])
                            ],
                        }
                    )
                done = sum(r.get("done", 0) or 0 for r in records)
                print(
                    f"  tick {n:>4}/{args.ticks}  done={done:<6} "
                    f"enqueued={enqueued:<6} health={health.get('status')} "
                    f"restarts={server.restarts if server else 0}"
                )

            if n < args.ticks:
                time.sleep(args.interval)

        # One final tick with nothing fed, so the queue is allowed to drain.
        for extra in range(1, 4):
            records.append(
                {"tick": args.ticks + extra, "kind": "drain",
                 **_post(f"{base}/tick", token, args.budget_ms, f"soak-drain-{extra}", 300)}
            )

        final_health = _get(f"{base}/health")
    finally:
        pool.shutdown(wait=True)
        if server is not None:
            server.stop()

    # ── verdict ────────────────────────────────────────────────────────
    ok_records = [r for r in records if r.get("http_status") == 200]
    # A chaos tick is *supposed* to die: the worker is killed while it is
    # answering. Counting it as a failed tick would make a successful eviction
    # look like a broken control plane, and — worse — made the old harness's
    # "every tick returned 200" pass precisely when no eviction had landed.
    bad = [
        r
        for r in records
        if r.get("http_status") != 200 and r.get("kind") != "chaos"
    ]
    latencies = [r["latency_ms"] for r in ok_records]
    done_total = sum(r.get("done", 0) or 0 for r in ok_records)
    failed_total = sum(r.get("failed", 0) or 0 for r in ok_records)
    recovered = sum(r.get("recovered_leases", 0) or 0 for r in ok_records)

    processed = _sql(database_url, "SELECT count(*), count(DISTINCT work_id) FROM soak.processed")[0]
    leftover = dict(
        _sql(
            database_url,
            "SELECT state, count(*) FROM work_item WHERE kind = 'soak_probe' GROUP BY state",
        )
    )
    expired = _sql(
        database_url,
        "SELECT count(*) FROM work_item WHERE state = 'leased' AND lease_until < now()",
    )[0][0]
    db_bytes = _sql(database_url, "SELECT pg_database_size(current_database())")[0][0]

    decile = max(1, len(latencies) // 10)
    first_decile = statistics.mean(latencies[:decile]) if latencies else 0
    last_decile = statistics.mean(latencies[-decile:]) if latencies else 0

    checks = {
        "every_tick_returned_200": not bad,
        "no_item_processed_twice": processed[0] == processed[1],
        "everything_enqueued_was_processed": processed[1] == enqueued,
        "no_failed_items": failed_total == 0 and leftover.get("failed", 0) == 0,
        "backlog_drained": leftover.get("ready", 0) == 0 and leftover.get("leased", 0) == 0,
        "no_expired_leases_left": expired == 0,
        "health_ok_at_the_end": final_health.get("http_status") == 200,
        "health_never_degraded_mid_run": all(h["http_status"] == 200 for h in health_samples[1:]),
        "latency_did_not_drift": last_decile <= max(50.0, first_decile * 3),
    }
    if args.chaos_every and server is not None:
        # "Lost nothing" is the claim, and it is covered by
        # `everything_enqueued_was_processed` above, which held across every
        # eviction. These three are the narrower chain, asserted separately
        # because each one can hold while the next fails — and a single
        # combined check would have hidden exactly that.
        #
        #   1  the kill landed inside a tick (the request died)
        #   2  it left committed leases behind (rows nobody will complete)
        #   3  a later tick recovered them (§7.11's recovery code ran)
        #
        # The old harness asserted only 3, with a precondition that was true
        # whenever the clock allowed expiry. On a run where 1 never happened,
        # 3 could not happen either, and the check reported PASS.
        checks["every_eviction_landed_mid_tick"] = (
            evictions_landed == evictions_attempted and evictions_attempted > 0
        )
        checks["an_eviction_left_leases_behind"] = leases_left_by_eviction > 0
        checks["lease_recovery_ran_after_an_eviction"] = recovered > 0

    # ── M10's half: "14 days unattended with no manual intervention" ────
    m10_block: dict | None = None
    if m10:
        cadence_rows = dict(
            _sql(
                database_url,
                "SELECT kind, count(*) FROM work_item "
                " WHERE kind IN ('alert','retain','resurface') AND state = 'done' "
                " GROUP BY kind",
            )
        )
        episodes = _sql(
            database_url,
            "SELECT alert_key, state, observed_by, count(*) FROM alert_event "
            " GROUP BY 1, 2, 3 ORDER BY 1, 2, 3",
        )
        human_task_keys = {"uncertain_outbox", "reputation_block"}
        opened_during_run = {
            key for sample in ops_samples for key in (sample.get("opened") or [])
        }
        # **What "manual intervention" counts as, stated rather than implied.**
        # The chaos kills and the forced lease expiry are *fault injection* —
        # the harness making the world worse — and §10.2's clause is about
        # whether a human had to make it better. So the intervention count is
        # the number of things this harness did to keep the system running,
        # which is zero by construction: it posts, it reads, and it restarts a
        # worker it deliberately killed. The fault injections are listed
        # beside it so that nobody has to take that distinction on trust.
        interventions: list[str] = []
        if any(r.get("kind") == "repair" for r in records):  # pragma: no cover
            interventions.append("the harness repaired something mid-run")
        m10_checks = {
            "the_alert_cadence_ran": int(cadence_rows.get("alert", 0)) > 0,
            "the_retention_job_ran": int(cadence_rows.get("retain", 0)) > 0,
            "the_dashboard_answered_every_sample": bool(ops_samples)
            and all(s["dashboard_status"] == 200 for s in ops_samples),
            "the_dashboard_had_six_numbers_every_sample": bool(ops_samples)
            and all(len(s["dashboard_numbers"]) == 6 for s in ops_samples),
            "the_four_conditions_were_evaluated_from_outside_the_tick": bool(ops_samples)
            and all(s["alerts_status"] == 200 for s in ops_samples),
            "no_alert_needing_a_human_ever_fired": not (
                opened_during_run & human_task_keys
            ),
            "no_manual_intervention": not interventions,
        }
        checks.update(m10_checks)
        m10_block = {
            "criterion": "14 days unattended with no manual intervention",
            "cadence_items_done": {k: int(v) for k, v in cadence_rows.items()},
            "alert_episodes": [
                {"alert_key": r[0], "state": r[1], "observed_by": r[2], "n": int(r[3])}
                for r in episodes
            ],
            "alerts_opened_during_the_run": sorted(opened_during_run),
            "manual_interventions": interventions,
            "fault_injections": {
                "worker_evictions": evictions_attempted,
                "lease_expiries_forced": forced_expiries,
                "note": (
                    "Fault injection, not repair: the harness made the world "
                    "worse and the system recovered without being helped. The "
                    "restarts are of a worker the harness killed on purpose."
                ),
            },
            # **The one thing a compressed run cannot do, said plainly — and
            # it is every cadence, not only the nightly ones.** An earlier
            # version of this comment claimed the 20-minute cadences were
            # "exercised over the whole 1,008-tick sequence", and the first
            # real run disproved it: `cadence_items_done` came back
            # `{"alert": 2}`. `schedule.Cadence.bucket` reads the **real
            # clock**, so what decides how often a cadence fires is the run's
            # wall-clock duration and not its tick count. 1,008 ticks at
            # `--interval 1` is 26 minutes of wall clock, which is two
            # twenty-minute buckets and one nightly boundary.
            #
            # That is not a gap in the coverage so much as a statement about
            # where the coverage comes from. What carried §9.4's conditions
            # across the whole sequence is the **outside reader** — one
            # `/ops/alerts/evaluate` per sample, `observed_by = 'reader'` —
            # which is the same reader §9.4's third condition needs and the
            # reason `margin/ops/alerts.py` splits reading from recording. The
            # in-tick cadence is what makes the evaluation happen when nobody
            # is watching; this harness *is* somebody watching.
            #
            # `cadence_items_done` is reported rather than checked for a
            # count, because a count assertion here would be an assertion
            # about the harness's wall-clock duration.
            "cadences_are_wall_clock_and_this_run_is_compressed": args.interval < 1200,
            "wall_clock_minutes": round(args.ticks * args.interval / 60, 1),
            "twenty_minute_buckets_crossed": max(
                1, int(args.ticks * args.interval // 1200)
            ),
            "nightly_boundaries_crossed": max(
                1, int(args.ticks * args.interval // 86_400)
            ),
            "nightly_runs_at_full_cadence": args.ticks // 72,
            "ops_samples": ops_samples,
        }

    verdict = "PASS" if all(checks.values()) else "FAIL"
    report = {
        "exit_test": (
            "M10 — 14 days unattended, the dashboard and the four alerts"
            if m10
            else "M0 — /tick advances work unattended"
        ),
        "verdict": verdict,
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "configuration": {
            "ticks": args.ticks,
            "interval_seconds": args.interval,
            "budget_ms": args.budget_ms,
            "items_fed_per_tick": args.feed,
            "overlap_every": args.overlap_every,
            "chaos_every": args.chaos_every,
        },
        "coverage": {
            "simulated_hours_at_20_min_cadence": round(simulated_hours, 2),
            "wall_clock_hours": round(wall_seconds / 3600, 3),
            "compressed": args.interval < 1200,
            "lease_seconds": lease_seconds,
            "ingest_enabled": False,
            "ingest_note": (
                "INGEST_ENABLED=false for the worker: MCA and DPIIT are "
                "snapshot-only (ADR-0003) and would fail two work items a day "
                "for a reason outside the control plane."
            ),
            "lease_expiry_simulated": forced_expiries > 0,
            "note": (
                f"A compressed run tests the control plane's logic over its "
                f"{args.ticks}-tick sequence, not its endurance over "
                f"{simulated_hours:.0f} elapsed hours. Time-dependent failures "
                f"(token expiry, pooler idle timeouts, slow leaks) are only "
                f"covered by --interval 1200."
            )
            if args.interval < 1200
            else "Full wall-clock run at §7.2's */20 cadence.",
        },
        "totals": {
            "ticks_posted": len(records),
            "ticks_non_200": len(bad),
            "items_enqueued": enqueued,
            "items_done_reported": done_total,
            "items_processed_distinct": processed[1],
            "items_failed": failed_total,
            "leases_recovered": recovered,
            "worker_restarts": server.restarts if server else 0,
            "evictions_attempted": evictions_attempted,
            "evictions_landed_mid_tick": evictions_landed,
            "leases_left_behind_by_evictions": leases_left_by_eviction,
            "lease_expiries_forced": forced_expiries,
            "leftover_by_state": leftover,
            "database_bytes": db_bytes,
        },
        "latency_ms": {
            "p50": round(statistics.median(latencies), 1) if latencies else None,
            "p95": round(sorted(latencies)[int(len(latencies) * 0.95)], 1) if latencies else None,
            "max": max(latencies) if latencies else None,
            "first_decile_mean": round(first_decile, 1),
            "last_decile_mean": round(last_decile, 1),
        },
        "checks": checks,
        "health_samples": health_samples,
        "failures": bad[:20],
        # Written into the report as well as being the file's own name, so that
        # `tools/m10.py exit-test` can quote where the clause came from without
        # reconstructing a path.
        "report_path": str(out),
    }
    if m10_block is not None:
        report["m10"] = m10_block

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print()
    for name, passed in checks.items():
        print(f"  {'PASS' if passed else 'FAIL'}  {name}")
    print(f"\n{verdict}  {processed[1]} items, {len(records)} ticks, report -> {out}")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
