"""The dependency manifest, checked against the code that needs it.

M11. `docs/23-release-readiness-gaps.md` P0.2 and P2.6.

This file exists because of one bug, and the bug is worth stating because the
shape of it is general. `margin.ingest.fetch` imports `httpx` at module scope.
`margin.app` reaches that module through the handler registry, so the API does
not import without it. `pyproject.toml` declared `httpx` under the `dev`
extra.

Nothing caught it for eleven milestones. Every install in this repository's
history — the suite's, CI's, a developer's — was `pip install -e ".[dev]"`,
which brings the dev extra, so `httpx` was always present and the suite was
always green. The declaration was wrong and the code ran anyway. It surfaced
the first time anything performed a *runtime* install: the first container
built from this repository exited with

    ModuleNotFoundError: No module named 'httpx'

before serving a request.

The lesson is not "remember to declare httpx". It is that a dependency
manifest is a claim about the code, and an unchecked claim drifts. `pytest`
cannot notice the drift by running the application, because the drift is
invisible to any environment that has the dev extra installed — which is every
environment the suite ever runs in. So these tests do not run the application.
They read the source, derive what an import of `margin` actually requires, and
compare that with what `pyproject.toml` promises.

The companion check is `test_m11_deployment.py`, which imports every module
inside the built image; that one is the ground truth and needs Docker. This one
needs nothing and runs in CI on every commit.
"""

from __future__ import annotations

import ast
import pathlib
import sys
import tomllib
from importlib.metadata import packages_distributions
from typing import Final

import pytest

# Every test here reads files. None of them touches the database, and the
# point of that is that a fresh clone with no Postgres can still run them.
pytestmark = pytest.mark.no_db

API: Final = pathlib.Path(__file__).resolve().parents[1]
PACKAGE: Final = API / "margin"
PYPROJECT: Final = API / "pyproject.toml"
LOCK: Final = API / "requirements.lock.txt"
DEV_LOCK: Final = API / "requirements.dev.txt"

# Imports that a module performs lazily — inside a function, or under
# `TYPE_CHECKING` — are deliberately not runtime requirements. §3's dense
# retrieval arm is the reason the distinction has to exist: `retrieval.embed`
# names the `embed` extra in its own error message precisely so that a 90 MB
# torch dependency is not installed to run a control plane that may never
# embed anything. A test that flattened lazy and eager imports together would
# demand torch in the production image and be wrong to.
OPTIONAL_BY_DESIGN: Final = frozenset(
    {"numpy", "torch", "transformers", "sentence_transformers"}
)


def _module_scope_imports(path: pathlib.Path) -> set[str]:
    """Top-level distribution-providing module names imported by one file.

    "Module scope" means: executed by the mere act of importing the file.
    Function bodies are not descended into. `if TYPE_CHECKING:` blocks are
    skipped, because that guard is false at runtime by construction — such an
    import is a typing dependency and belongs in the dev set.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()

    def walk(nodes: list[ast.stmt]) -> None:
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue  # lazy by construction
            if isinstance(node, ast.If) and _is_type_checking(node.test):
                continue  # never true at runtime
            if isinstance(node, ast.Import):
                found.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    found.add(node.module.split(".")[0])
            else:
                # try/except, with, if, for, class bodies: all of these do
                # execute at import, so a guarded `import` inside one is still
                # a runtime requirement.
                for field in ("body", "orelse", "finalbody"):
                    walk(getattr(node, field, []) or [])
                for handler in getattr(node, "handlers", []) or []:
                    walk(handler.body)

    walk(tree.body)
    return found


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False


def _runtime_third_party() -> set[str]:
    """Every third-party module `import margin.<anything>` would execute."""
    out: set[str] = set()
    for path in sorted(PACKAGE.rglob("*.py")):
        out |= _module_scope_imports(path)
    return {
        name
        for name in out
        if name != "margin" and name not in sys.stdlib_module_names
    }


def _declared() -> tuple[set[str], set[str]]:
    """(runtime requirement names, dev-extra requirement names), normalised."""
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    project = data["project"]

    def names(specs: list[str]) -> set[str]:
        out = set()
        for spec in specs:
            # "psycopg[binary]>=3.2" -> "psycopg"; PEP 503 normalisation, so
            # pydantic-settings and pydantic_settings compare equal.
            head = spec.split(";")[0].strip()
            for sep in (">=", "<=", "==", "!=", "~=", ">", "<", "["):
                head = head.split(sep)[0]
            out.add(head.strip().lower().replace("_", "-"))
        return out

    extras = project.get("optional-dependencies", {})
    dev = set()
    for group in extras.values():
        dev |= names(group)
    return names(project["dependencies"]), dev


def _distribution_for(module: str) -> set[str]:
    """Which installed distributions provide this importable module."""
    return {d.lower().replace("_", "-") for d in packages_distributions().get(module, [])}


# ── the claim, checked ──────────────────────────────────────────────────


def test_every_runtime_import_is_a_declared_runtime_dependency() -> None:
    """The bug itself, as an assertion.

    Before the fix this failed with `httpx`, naming the dev extra it was
    wrongly declared in.
    """
    runtime, dev = _declared()
    offenders: list[str] = []
    for module in sorted(_runtime_third_party()):
        if module in OPTIONAL_BY_DESIGN:
            continue
        providers = _distribution_for(module)
        if not providers:
            continue  # not installed here; a different test's problem
        if providers & runtime:
            continue
        where = "the dev extra" if providers & dev else "nowhere"
        offenders.append(
            f"{module} (provided by {sorted(providers)}) is imported at module "
            f"scope but declared in {where}"
        )
    assert not offenders, (
        "pyproject.toml's runtime dependencies do not cover what importing "
        "`margin` executes:\n  " + "\n  ".join(offenders)
    )


def test_httpx_is_a_runtime_dependency_and_not_a_dev_extra() -> None:
    """The specific regression, named, so a future edit cannot quietly undo it.

    The general test above would also catch this — but only while httpx stays
    installed and `packages_distributions` can see it. This one reads the
    manifest directly and holds regardless.
    """
    runtime, dev = _declared()
    assert "httpx" in runtime, (
        "httpx is a runtime dependency: margin/ingest/fetch.py imports it at "
        "module scope and margin.app reaches it through the handler registry. "
        "Declaring it dev-only produced a container that could not start."
    )
    assert "httpx" not in dev, "httpx must not be in both places; it is runtime"


def test_the_runtime_lock_pins_every_declared_runtime_dependency() -> None:
    """`requirements.lock.txt` is what the image installs, with --no-deps.

    `--no-deps` means the lock must be complete: pip will not fill a gap.
    A declared dependency missing from it is a container that dies at import.
    """
    runtime, _ = _declared()
    pinned = {
        line.split("==")[0].strip().lower().replace("_", "-")
        for line in LOCK.read_text(encoding="utf-8").splitlines()
        if "==" in line and not line.lstrip().startswith("#")
    }
    missing = sorted(runtime - pinned)
    assert not missing, (
        f"declared in pyproject.toml but not pinned in requirements.lock.txt: "
        f"{missing}. The Dockerfile installs this file with --no-deps, so a "
        f"gap here is a ModuleNotFoundError at container start."
    )


def test_every_pin_is_an_exact_version() -> None:
    """A lock with a range in it is not a lock."""
    loose: list[str] = []
    for name in ("requirements.lock.txt", "requirements.dev.txt"):
        for n, line in enumerate((API / name).read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "-r ")):
                continue
            if "==" not in stripped:
                loose.append(f"{name}:{n}: {stripped}")
    assert not loose, "unpinned requirement lines:\n  " + "\n  ".join(loose)


def test_the_image_installs_the_lock_without_resolving_it() -> None:
    """The lock is the resolution only if pip is not allowed to resolve it.

    This file's tests assumed `--no-deps` on the lock install, and the
    Dockerfile did not pass it: pip resolved the lock and filled every gap at
    the day's newest version. `opentelemetry-api` shipped unpinned that way
    until `tools/m11.py` compared the built image with the lock. `pip check`
    after a `--no-deps` install is what turns a gap into a failed build.
    """
    dockerfile = (API / "Dockerfile").read_text(encoding="utf-8")
    joined = " ".join(
        line.strip().rstrip("\\") for line in dockerfile.splitlines()
        if not line.lstrip().startswith("#")
    )
    installs = [
        part.strip() for part in joined.split("&&")
        if "pip install" in part and "requirements.lock.txt" in part
    ]
    assert installs, "the Dockerfile no longer installs requirements.lock.txt"
    assert all("--no-deps" in p for p in installs), installs
    assert "pip check" in joined, "a --no-deps install needs `pip check` to catch a gap"


def test_the_dev_file_does_not_restate_a_runtime_pin() -> None:
    """Two pins for one package is two things to forget to bump.

    `requirements.dev.txt` includes the runtime lock with `-r`, so anything
    repeated there is both redundant and a chance for the two to disagree —
    which is how pip ends up resolving a version nobody chose.
    """
    def pins(path: pathlib.Path) -> dict[str, str]:
        out = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith(("#", "-r ")) and "==" in stripped:
                pkg, _, ver = stripped.partition("==")
                out[pkg.strip().lower().replace("_", "-")] = ver.strip()
        return out

    overlap = sorted(set(pins(LOCK)) & set(pins(DEV_LOCK)))
    assert not overlap, (
        f"pinned in both requirements.lock.txt and requirements.dev.txt: "
        f"{overlap}. The dev file already includes the lock with -r."
    )


def test_the_test_suite_only_needs_declared_dev_dependencies() -> None:
    """The mirror of the first test, for `tests/`.

    An undeclared import here is a suite that passes on one machine because
    something else happened to install the package.
    """
    runtime, dev = _declared()
    tests = pathlib.Path(__file__).resolve().parent
    imported: set[str] = set()
    for path in sorted(tests.rglob("*.py")):
        imported |= _module_scope_imports(path)
    third = {
        m for m in imported
        if m != "margin" and m not in sys.stdlib_module_names
    }
    offenders = []
    for module in sorted(third):
        providers = _distribution_for(module)
        if providers and not (providers & (runtime | dev)):
            offenders.append(f"{module} (provided by {sorted(providers)})")
    assert not offenders, (
        "imported by tests/ but declared nowhere in pyproject.toml: "
        + ", ".join(offenders)
    )


@pytest.mark.parametrize(
    "module",
    sorted(OPTIONAL_BY_DESIGN),
)
def test_an_optional_provider_is_never_imported_at_module_scope(module: str) -> None:
    """§3's shipped default must stay installable without the heavy extras.

    `EMBED_PROVIDER=hashing` is the default and needs no torch. If one of
    these ever moves to module scope, `pip install margin-api` stops producing
    a working control plane — and the suite, which has them installed, would
    not notice. This is the guard for the inverse of the httpx bug.
    """
    at_scope = sorted(
        path.relative_to(API).as_posix()
        for path in PACKAGE.rglob("*.py")
        if module in _module_scope_imports(path)
    )
    assert not at_scope, (
        f"{module} is an optional extra but is imported at module scope in "
        f"{at_scope}. Import it inside the function that needs it and raise a "
        f"message naming the extra, as margin/retrieval/embed.py does."
    )
