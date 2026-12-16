"""M11's exit test — the perimeter and the image, checked against a running one.

    python -m tools.m11 exit-test                 # build, boot, probe, report
    python -m tools.m11 exit-test --test-db URL   # ... and run the M11 suites
    python -m tools.m11 exit-test --web           # ... and the S0/S1/S8 gates
    python -m tools.m11 exit-test --keep          # leave the container up

Run from `api/`, with the compose database up (`docker compose up -d db
migrate`). The report goes to `eval/results/m11_<timestamp>.json`.

The milestone's row in §10.2 reads: CORS for the credentialed case · rate
limits · CSRF double submit · the lifetime cap · a lockfile and an image that
boots · S0, S1 and S8. Four things on the record before any of it runs.

**It tests a fresh image, not the one already running.** Every M11 claim so far
was checked against whichever container the developer happened to have up, and
that container was built from whatever the tree said at the time. This builds
`api/Dockerfile` from the commit it is run on, boots it beside the compose
database under its own name and port, and probes that. The evidence is
therefore about the commit in the report and nothing older. It also means the
probes cannot spend the rate-limit budget of the stack someone is using: the
limiter is in memory (`margin.perimeter`), so a new process has its own.

**It signs in, and it deletes the account it signed in as.** The CSRF check is
about cookie-authenticated mutations, so it needs a cookie, so it needs a
session. The drill asks for a sign-in link for an address on `.invalid`
(RFC 2606: nothing can deliver to it), which the compose settings return in the
response body (`AUTH_LINK_IN_RESPONSE=true`; a test forbids that anywhere
reachable). The positive half of the CSRF check is `DELETE /me` with the right
token, so the last thing the drill's account does is erase itself through the
route a person would use. If the drill fails before that, the report lists the
address so it can be removed by hand.

**The lifetime cap is checked twice, and only one of them is strong.** The
strong one is `tests/test_m11_lifetime_cap.py` — the guard refusing a third
letter, platform-wide, and a reply lifting it — which needs a disposable
database and runs when `--test-db` is given. The other reads every person this
deployment has ever written to and asserts none has had more than two letters
without replying. On a deployment that has sent nothing (§0.4) that is
vacuously true, and the report says how many people it covered rather than
letting "0 violations" stand alone.

**It does not deploy anything.** "An image that boots" is a claim about the
image. Whether it boots on a real host, behind a real proxy, with
`COOKIE_SECURE=true` and a real mailer, is the claim `docs/24-deployment.md`
says has not been made, and the report carries it as `unrun`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

API = Path(__file__).resolve().parents[1]
ROOT = API.parent
RESULTS = ROOT / "eval" / "results"

IMAGE = "inreach-api:m11-exit"
CONTAINER = "inreach-m11-exit"

#: An origin no deployment lists. `.invalid` so it can never be one.
FOREIGN_ORIGIN = "https://not-listed.invalid"

#: Headers the SPA sends that are not CORS-safelisted (`perimeter.ALLOW_HEADERS`).
SPA_HEADERS = ("content-type", "idempotency-key", "x-csrf-token")


# ════════════════════════════════════════════════════════════════════════
# plumbing
# ════════════════════════════════════════════════════════════════════════


def _run(
    cmd: list[str],
    *,
    cwd: Path = ROOT,
    timeout: float = 900,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    # S603: every argv here is a literal list built in this file; nothing in
    # it comes from a request or a file the drill did not write.
    return subprocess.run(  # noqa: S603
        cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout, env=env, check=False,
    )


def _commit() -> dict[str, Any]:
    head = _run(["git", "rev-parse", "HEAD"]).stdout.strip()
    dirty = bool(_run(["git", "status", "--porcelain", "--untracked-files=no"]).stdout.strip())
    return {"commit": head, "tracked_changes_uncommitted": dirty}


def _clause(result: str, **evidence: Any) -> dict[str, Any]:
    if result not in ("pass", "fail", "unrun"):
        raise ValueError(result)
    return {"result": result, **evidence}


def _compose_api() -> tuple[dict[str, str], str]:
    """The API service's environment as compose would give it, and its network.

    Read from `docker compose config` so the drill boots the image the way
    compose does — every value interpolated from `.env` — without the drill
    holding a second copy of the wiring that could drift from the first.
    """
    out = _run(["docker", "compose", "config", "--format", "json"])
    if out.returncode != 0:
        raise SystemExit(f"docker compose config failed:\n{out.stderr}")
    cfg = json.loads(out.stdout)
    env = {k: "" if v is None else str(v) for k, v in cfg["services"]["api"]["environment"].items()}
    network = cfg["networks"]["default"]["name"]
    return env, network


def _cookies(response: httpx.Response) -> dict[str, dict[str, Any]]:
    """`Set-Cookie` headers, parsed only as far as the attributes that matter."""
    found: dict[str, dict[str, Any]] = {}
    for raw in response.headers.get_list("set-cookie"):
        parts = [p.strip() for p in raw.split(";")]
        name = parts[0].split("=", 1)[0]
        attrs = {
            p.split("=", 1)[0].lower(): (p.split("=", 1)[1] if "=" in p else True)
            for p in parts[1:]
        }
        found[name] = {
            "httponly": "httponly" in attrs,
            "secure": "secure" in attrs,
            "samesite": str(attrs.get("samesite", "")).lower() or None,
        }
    return found


def _json(r: httpx.Response) -> dict[str, Any]:
    try:
        body = r.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


# ════════════════════════════════════════════════════════════════════════
# a lockfile and an image that boots
# ════════════════════════════════════════════════════════════════════════


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.split("[", 1)[0]).lower()


def _lock_pins() -> dict[str, str]:
    pins: dict[str, str] = {}
    for raw in (API / "requirements.lock.txt").read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].split(";", 1)[0].strip()
        if "==" in line:
            name, version = line.split("==", 1)
            pins[_canonical(name)] = version.strip()
    return pins


#: Run inside the image: who it runs as, what is installed, and whether every
#: module of the package imports. Prints one JSON line.
_INSIDE = r"""
import importlib, importlib.metadata as md, json, os, pkgutil, re
import margin
dists = {re.sub(r"[-_.]+", "-", d.metadata["Name"]).lower(): d.version for d in md.distributions()}
failed, count = [], 0
for m in pkgutil.walk_packages(margin.__path__, "margin."):
    count += 1
    try:
        importlib.import_module(m.name)
    except Exception as exc:
        failed.append(f"{m.name}: {type(exc).__name__}: {exc}")
print(json.dumps({"uid": os.getuid(), "dists": dists, "modules": count, "import_failures": failed}))
"""


def image_clause(port: int, *, keep: bool) -> tuple[dict[str, Any], str | None]:
    """Build, inspect, boot. Returns the clause and the base URL it booted on."""
    started = time.monotonic()
    # Tagged twice: `inreach-api:local` is the name the suite's own image test
    # looks for (`test_m11_deployment.py`), so with `--test-db` it runs against
    # this build instead of skipping.
    build = _run(
        ["docker", "build", "-f", "api/Dockerfile", "-t", IMAGE, "-t", "inreach-api:local", "."],
        timeout=1800,
    )
    if build.returncode != 0:
        return _clause("fail", stage="build", log_tail=build.stderr[-4000:]), None
    built_in = round(time.monotonic() - started, 1)
    info = json.loads(_run(["docker", "image", "inspect", IMAGE]).stdout)[0]

    inside = _run(
        ["docker", "run", "--rm", "--entrypoint", "python", IMAGE, "-c", _INSIDE], timeout=300
    )
    if inside.returncode != 0:
        return _clause("fail", stage="inspect", log_tail=inside.stderr[-4000:]), None
    probe = json.loads(inside.stdout.strip().splitlines()[-1])
    pins = _lock_pins()
    installed = probe["dists"]
    wrong = {
        n: {"lock": v, "image": installed.get(n)}
        for n, v in pins.items()
        if installed.get(n) != v
    }
    # The package itself and the venv's own installers are the only things
    # allowed in the image without a pin. Anything else floated in.
    unpinned = sorted(set(installed) - set(pins) - {"margin-api", "pip", "setuptools", "wheel"})

    env, network = _compose_api()
    env.update({
        "PUBLIC_BASE_URL": f"http://localhost:{port}",
        # The compose values, restated so the report does not depend on them:
        # the drill must be able to sign in (link in the body) over plain HTTP.
        "AUTH_LINK_IN_RESPONSE": "true",
        "COOKIE_SECURE": "false",
    })
    env.pop("SEND_ENABLED", None)
    _run(["docker", "rm", "-f", CONTAINER])
    fd, env_file = tempfile.mkstemp(prefix="m11-", suffix=".env")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for k, v in env.items():
                fh.write(f"{k}={v}\n")
        boot = _run([
            "docker", "run", "-d", "--name", CONTAINER, "--network", network,
            "--env-file", env_file, "-p", f"{port}:8000", IMAGE,
        ])
    finally:
        Path(env_file).unlink()
    if boot.returncode != 0:
        return _clause("fail", stage="run", log_tail=boot.stderr[-4000:]), None

    base = f"http://localhost:{port}"
    health: dict[str, Any] | None = None
    status = None
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{base}/health", timeout=5)
            status, health = r.status_code, r.json()
            break
        except (httpx.HTTPError, ValueError):
            time.sleep(1)
    booted_in = round(time.monotonic() - started - built_in, 1)
    if health is None:
        logs = _run(["docker", "logs", "--tail", "60", CONTAINER]).stderr
        if not keep:
            _run(["docker", "rm", "-f", CONTAINER])
        return _clause("fail", stage="boot", log_tail=logs[-4000:]), None

    ok = (
        not wrong
        and not unpinned
        and not probe["import_failures"]
        and probe["uid"] != 0
        and health.get("send_enabled") is False
        and status in (200, 503)
    )
    return _clause(
        "pass" if ok else "fail",
        image=IMAGE,
        image_id=info["Id"],
        image_bytes=info["Size"],
        built_seconds=built_in,
        seconds_from_build_to_first_health=booted_in,
        runs_as_uid=probe["uid"],
        lockfile={
            "pins": len(pins),
            "installed_at_a_different_version": wrong,
            "installed_but_not_pinned": unpinned,
        },
        modules_imported=probe["modules"],
        import_failures=probe["import_failures"],
        health={
            "http": status,
            "status": health.get("status"),
            "send_enabled": health.get("send_enabled"),
            "perimeter": health.get("perimeter"),
        },
    ), base


# ════════════════════════════════════════════════════════════════════════
# CORS, CSRF, rate limits — over HTTP, in that order
# ════════════════════════════════════════════════════════════════════════


def cors_clause(base: str, origin: str) -> dict[str, Any]:
    pre = httpx.options(f"{base}/auth/magic-link", headers={
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": ",".join(SPA_HEADERS),
    })
    allowed_headers = {
        h.strip().lower() for h in pre.headers.get("access-control-allow-headers", "").split(",")
    }
    foreign = httpx.options(f"{base}/auth/magic-link", headers={
        "Origin": FOREIGN_ORIGIN, "Access-Control-Request-Method": "POST",
    })
    simple = httpx.get(f"{base}/health", headers={"Origin": origin})
    exposed = simple.headers.get("access-control-expose-headers", "").lower()
    checks = {
        "preflight_ok": pre.status_code == 200,
        "origin_echoed_not_wildcard": pre.headers.get("access-control-allow-origin") == origin,
        "credentials_allowed": pre.headers.get("access-control-allow-credentials") == "true",
        "spa_headers_allowed": set(SPA_HEADERS) <= allowed_headers,
        "vary_origin": "origin" in pre.headers.get("vary", "").lower(),
        "unlisted_origin_gets_no_allow_origin": "access-control-allow-origin" not in foreign.headers,
        "trace_id_exposed": "x-trace-id" in exposed,
    }
    return _clause(
        "pass" if all(checks.values()) else "fail",
        origin=origin,
        checks=checks,
        preflight_status=pre.status_code,
        unlisted_preflight_status=foreign.status_code,
    )


def sign_in(client: httpx.Client, base: str, email: str) -> dict[str, Any]:
    r = client.post(f"{base}/auth/magic-link", json={"email": email, "timezone": "UTC"})
    body = _json(r)
    if r.status_code != 202 or "link" not in body:
        return {"ok": False, "status": r.status_code, "body": r.text[:500]}
    cb = client.get(body["link"], headers={"Accept": "application/json"}, follow_redirects=False)
    return {"ok": cb.status_code == 200, "status": cb.status_code, "cookies": _cookies(cb)}


def csrf_clause(client: httpx.Client, base: str, signed: dict[str, Any]) -> dict[str, Any]:
    cookies = signed.get("cookies", {})
    session = cookies.get("margin_session", {})
    csrf_name = next((n for n in cookies if n.endswith("_csrf")), None)
    token = client.cookies.get(csrf_name) if csrf_name else None
    key = {"Idempotency-Key": f"m11-exit-{time.time_ns()}"}

    missing = client.delete(f"{base}/me", headers=key)
    wrong = client.delete(f"{base}/me", headers={**key, "X-CSRF-Token": "not-the-token"})
    still_in = client.get(f"{base}/me")
    right = client.delete(f"{base}/me", headers={**key, "X-CSRF-Token": token or ""})
    after = client.get(f"{base}/me")
    checks = {
        "session_cookie_httponly": session.get("httponly") is True,
        "session_cookie_samesite_lax": session.get("samesite") == "lax",
        "csrf_cookie_readable_by_the_spa": bool(csrf_name) and cookies[csrf_name]["httponly"] is False,
        "mutation_without_token_403": missing.status_code == 403,
        "mutation_with_wrong_token_403": wrong.status_code == 403,
        "safe_method_needs_no_token": still_in.status_code == 200,
        "mutation_with_token_succeeds": right.status_code == 200 and _json(right).get("deleted") is True,
        "the_drill_account_is_gone": after.status_code == 401,
    }
    return _clause(
        "pass" if all(checks.values()) else "fail",
        checks=checks,
        refusal_title=_json(missing).get("title"),
        cookie_secure=session.get("secure"),
        note=(
            "COOKIE_SECURE is false here because the drill is plain HTTP; "
            "a reachable deployment sets it true (docs/24)."
        ),
    )


def rate_limit_clause(base: str, stamp: str) -> dict[str, Any]:
    """Spend the two sign-in budgets on purpose.

    The process has already spent one `magic_link_ip` event on the drill's own
    sign-in. Four requests for one address then spend `magic_link_email`
    (3/hour) — the fourth must be refused by *that* bucket — and leave the
    caller's IP at five of five, so a request for a third address must be
    refused by `magic_link_ip` (5/15 min) even though that address has never
    been seen.
    """
    target = f"m11-limit-{stamp}@inreach.invalid"
    seen: list[dict[str, Any]] = []
    for _ in range(4):
        r = httpx.post(f"{base}/auth/magic-link", json={"email": target, "timezone": "UTC"})
        seen.append({
            "status": r.status_code,
            "title": _json(r).get("title"),
            "retry_after": r.headers.get("retry-after"),
        })
    fresh = httpx.post(
        f"{base}/auth/magic-link",
        json={"email": f"m11-fresh-{stamp}@inreach.invalid", "timezone": "UTC"},
    )
    by_ip = {
        "status": fresh.status_code,
        "title": _json(fresh).get("title"),
        "retry_after": fresh.headers.get("retry-after"),
    }
    checks = {
        "three_per_address_allowed": [s["status"] for s in seen[:3]] == [202, 202, 202],
        "fourth_for_one_address_429": seen[3]["status"] == 429 and seen[3]["title"] == "Too many requests",
        "address_bucket_retry_after_one_hour": seen[3]["retry_after"] == "3600",
        "new_address_from_spent_ip_429": by_ip["status"] == 429 and by_ip["title"] == "Too many requests",
        "ip_bucket_retry_after_fifteen_minutes": by_ip["retry_after"] == "900",
    }
    return _clause(
        "pass" if all(checks.values()) else "fail",
        checks=checks,
        by_address=seen,
        by_ip=by_ip,
        limit=(
            "in memory, per process: two workers would each allow the full "
            "budget, and a restart forgets it (margin.perimeter)"
        ),
    )


# ════════════════════════════════════════════════════════════════════════
# the lifetime cap
# ════════════════════════════════════════════════════════════════════════


#: Run inside the drill's container, against the deployment's own database.
#: Read-only.
_CAP = r"""
import json
from sqlalchemy import text
from margin.db import session
from margin.deliver import guard
with session() as s:
    people = [str(r[0]) for r in s.execute(text(
        "SELECT DISTINCT d.person_id FROM outbox o JOIN draft d ON d.draft_id = o.draft_id"
        " WHERE d.person_id IS NOT NULL"))]
    lives = [guard.lifetime_contacts(s, p) for p in people]
over = [l.as_dict() for l in lives if l.contacts > guard.LIFETIME_CAP and not l.replied]
print(json.dumps({
    "cap": guard.LIFETIME_CAP,
    "people_ever_written_to": len(lives),
    "most_letters_to_one_person": max((l.contacts for l in lives), default=0),
    "over_the_cap_without_a_reply": over,
}))
"""


def _pytest(files: list[str], test_db: str) -> dict[str, Any]:
    env = {**os.environ, "DATABASE_URL": test_db, "MARGIN_DOCKER_TESTS": "1"}
    venv = API / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    py = str(venv) if venv.exists() else sys.executable
    out = _run(
        [py, "-m", "pytest", "-q", "-p", "no:cacheprovider", *files],
        cwd=API, env=env, timeout=1800,
    )
    lines = [ln for ln in out.stdout.strip().splitlines() if ln.strip()]
    return {"files": files, "exit": out.returncode, "summary": lines[-1] if lines else ""}


def cap_clause(test_db: str | None) -> dict[str, Any]:
    live = _run(["docker", "exec", CONTAINER, "python", "-c", _CAP], timeout=120)
    if live.returncode != 0:
        return _clause("fail", stage="live", log_tail=live.stderr[-3000:])
    observed = json.loads(live.stdout.strip().splitlines()[-1])
    if not test_db:
        return _clause(
            "unrun",
            live=observed,
            why="the guard's refusal is tested against a disposable database; pass --test-db",
        )
    suite = _pytest(["tests/test_m11_lifetime_cap.py"], test_db)
    live_ok = not observed["over_the_cap_without_a_reply"]
    return _clause("pass" if live_ok and suite["exit"] == 0 else "fail", live=observed, suite=suite)


# ════════════════════════════════════════════════════════════════════════
# S0, S1 and S8
# ════════════════════════════════════════════════════════════════════════


def screens_clause(run_web: bool) -> dict[str, Any]:
    """The three screens' gates: component tests, axe, baselines, the phone.

    `vitest` carries the forms, the upload, axe and the CSRF echo; Playwright
    carries the screenshots in both themes and the 375px reachability check.
    The baselines are per platform (`web/playwright.config.ts`), so this runs
    the ones recorded for the machine it is on.
    """
    if not run_web:
        return _clause(
            "unrun", why="pass --web to run the client's gates here; CI runs them on every push"
        )
    npm = shutil.which("npm") or "npm"
    npx = shutil.which("npx") or "npx"
    unit = _run([npm, "test", "--", "--reporter=dot"], cwd=ROOT / "web", timeout=1800)
    visual = _run([npx, "playwright", "test", "--reporter=line"], cwd=ROOT / "web", timeout=1800)

    def tail(p: subprocess.CompletedProcess[str]) -> str:
        # The runners' own summary lines, not whatever a library printed
        # last: axe writes stack traces to stderr on a passing run.
        text = re.sub(r"\x1b\[[0-9;]*m", "", p.stdout + "\n" + p.stderr)
        summary = [
            ln.strip() for ln in text.splitlines()
            if re.match(r"\s*(Test Files|Tests|\d+ (passed|failed|skipped|flaky))\b", ln)
        ]
        return "\n".join(summary) or "\n".join(text.strip().splitlines()[-6:])

    baselines = ROOT / "web" / "visual" / "baselines"
    stories = sorted(
        f"{f.parent.name}/{f.stem}"
        for f in baselines.glob("*/*.png")
        if re.match(r"s[018]-", f.name) and f.stem.endswith(sys.platform)
    )
    return _clause(
        "pass" if unit.returncode == 0 and visual.returncode == 0 else "fail",
        vitest={"exit": unit.returncode, "tail": tail(unit)},
        playwright={"exit": visual.returncode, "tail": tail(visual)},
        s0_s1_s8_baselines_on_this_platform=stories,
    )


# ════════════════════════════════════════════════════════════════════════
# the exit test
# ════════════════════════════════════════════════════════════════════════


def exit_test(args: argparse.Namespace) -> int:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    report: dict[str, Any] = {
        "milestone": "M11",
        "criterion": (
            "CORS for the credentialed case · rate limits · CSRF double submit · "
            "the lifetime cap · a lockfile and an image that boots · S0, S1 and S8"
        ),
        "generated_at": stamp,
        **_commit(),
        "clauses": {},
    }
    clauses: dict[str, dict[str, Any]] = report["clauses"]
    drill_address = f"m11-exit-{stamp.lower()}@inreach.invalid"
    try:
        print("building and booting the image ...", flush=True)
        clauses["a lockfile and an image that boots"], base = image_clause(args.port, keep=args.keep)
        if base is None:
            raise RuntimeError("the image did not boot; nothing else can be probed")
        env, _ = _compose_api()
        origin = env.get("CORS_ORIGINS", "").split(",")[0].strip() or "http://localhost:5173"

        print("CORS ...", flush=True)
        clauses["CORS for the credentialed case"] = cors_clause(base, origin)

        print("signing in, then CSRF ...", flush=True)
        with httpx.Client() as client:
            signed = sign_in(client, base, drill_address)
            if signed["ok"]:
                clauses["CSRF double submit"] = csrf_clause(client, base, signed)
            else:
                clauses["CSRF double submit"] = _clause("fail", stage="sign-in", **signed)
        if clauses["CSRF double submit"].get("checks", {}).get("the_drill_account_is_gone"):
            drill_address = ""

        print("rate limits ...", flush=True)
        clauses["rate limits"] = rate_limit_clause(base, stamp.lower())

        print("the lifetime cap ...", flush=True)
        clauses["the lifetime cap"] = cap_clause(args.test_db)

        if args.test_db:
            print("the M11 suites ...", flush=True)
            report["suites"] = _pytest(
                [
                    "tests/test_m11_perimeter.py",
                    "tests/test_m11_packaging.py",
                    "tests/test_m11_deployment.py",
                    "tests/test_m12_return_to_client.py",
                ],
                args.test_db,
            )

        print("S0, S1 and S8 ...", flush=True)
        clauses["S0, S1 and S8"] = screens_clause(args.web)
    except RuntimeError as exc:
        report["aborted"] = str(exc)
    finally:
        if not args.keep:
            _run(["docker", "rm", "-f", CONTAINER])
        if drill_address and "CSRF double submit" in clauses:
            report["clean_up_by_hand"] = drill_address

    report["unrun"] = [
        "a deployment on real infrastructure: behind a real proxy, over TLS with "
        "COOKIE_SECURE=true and TRUST_PROXY_HEADER set, with a real mailer instead "
        "of AUTH_LINK_IN_RESPONSE (docs/24-deployment.md)",
    ]
    results = [c["result"] for c in clauses.values()]
    suites_ok = report.get("suites", {}).get("exit") == 0
    report["pass"] = len(results) == 6 and all(r == "pass" for r in results) and suites_ok
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"m11_{stamp}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for name, c in clauses.items():
        print(f"  {c['result']:<5}  {name}")
    print(f"pass: {report['pass']}  ->  {path.relative_to(ROOT)}")
    return 0 if report["pass"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.m11", description=(__doc__ or "").split("\n\n")[0]
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("exit-test", help="§10.2's M11 criteria, against a freshly built image")
    p.add_argument("--port", type=int, default=8091, help="host port for the drill's container")
    p.add_argument("--test-db", help="a disposable database for the M11 suites (ops/pg.sh url)")
    p.add_argument("--web", action="store_true", help="also run the client's gates (vitest, Playwright)")
    p.add_argument("--keep", action="store_true", help="leave the container running afterwards")
    args = parser.parse_args(argv)
    return exit_test(args)


if __name__ == "__main__":
    raise SystemExit(main())
