"""§11.10's four documents, and the one thing each has to say.

Appendix F **G24**: *"The legal documents do not exist. §11.10 names four. None
is written. This blocks any real user, and nothing else blocks on it."*

A test cannot tell whether a privacy notice is any good. It can tell the thing
that actually goes wrong, which is a file created to satisfy a checklist that
says nothing about the clause it was created for — so each document carries a
`required` phrase drawn from §11.10's own "what it must say" column, and all
four are checked. The other three properties here are about the surface rather
than the prose: four and only four, a missing file reported as missing rather
than silently dropped, and the pages public, because a login in front of the
page that tells a stranger how to be erased would void the promise the page
makes.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from margin.app import app
from margin.ops import legal


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


def test_section_11_10_names_four_documents_and_there_are_four():
    assert len(legal.DOCUMENTS) == 4
    assert {d.slug for d in legal.DOCUMENTS} == {
        "terms",
        "privacy",
        "acceptable-use",
        "data-processing",
    }


def test_every_document_is_published_in_this_checkout():
    """G24 closed, asserted from the filesystem rather than from a changelog."""
    index = legal.index()
    missing = [row["slug"] for row in index["documents"] if not row["published"]]
    assert missing == [], f"not published: {missing}"
    assert index["complete"] is True


def _flat(text: str) -> str:
    """One line, lowercased. The documents are wrapped Markdown, so a required
    phrase legitimately straddles a line break — and a test that depended on
    the wrap column would be a test of the wrap column."""
    return " ".join(text.split()).lower()


@pytest.mark.parametrize("doc", legal.DOCUMENTS, ids=lambda d: d.slug)
def test_each_document_says_the_thing_section_11_10_requires(doc: legal.Document):
    body = legal.read(doc.slug)
    assert body is not None
    assert _flat(doc.required) in _flat(body), (
        f"{doc.filename} does not contain {doc.required!r}, which is the clause "
        f"§11.10 says it exists to state: {doc.must_say}"
    )


@pytest.mark.parametrize("doc", legal.DOCUMENTS, ids=lambda d: d.slug)
def test_each_document_is_dated_and_long_enough_to_be_a_document(doc: legal.Document):
    """A version and an effective date, because a policy with neither cannot be
    cited against the deployment that was live when it applied."""
    body = legal.read(doc.slug) or ""
    assert "**Version**" in body and "**Effective**" in body
    assert len(body) > 1000, doc.filename


def test_the_recipients_document_names_the_erasure_route_it_promises():
    """§11.10's fourth is the one most products skip: the people with the
    strongest claim against this system never signed up for it."""
    body = _flat(legal.read("data-processing") or "")
    assert "/person/{id}" in body
    assert "without an account" in body
    # Both routes the module's docstring argues for: the capability in the
    # letter, and a request to a human at the published address.
    assert "token" in body and "grievance" in body


def test_the_privacy_notice_names_the_act_it_is_a_notice_under():
    body = _flat(legal.read("privacy") or "")
    assert "digital personal data protection act, 2023" in body
    assert "erasure" in body


def test_an_index_entry_carries_a_content_hash_so_a_divergence_is_visible():
    """The audit trail is git; this is how an operator spots that what is
    deployed is not what was reviewed."""
    for row in legal.index()["documents"]:
        assert row["sha256"] and len(row["sha256"]) == 64
        assert row["bytes"] > 0
        assert row["url"] == f"/legal/{row['slug']}"


# ── the public surface ──────────────────────────────────────────────────


def test_the_index_is_public_and_lists_all_four(client):
    response = client.get("/legal")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 4 and body["complete"] is True


@pytest.mark.parametrize("slug", [d.slug for d in legal.DOCUMENTS])
def test_each_document_is_served_as_markdown_without_a_session(client, slug: str):
    response = client.get(f"/legal/{slug}")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.text.lstrip().startswith("#")


def test_an_unknown_slug_is_a_404_that_names_the_four(client):
    response = client.get("/legal/nonexistent")
    assert response.status_code == 404
    detail = response.json()["detail"]
    for doc in legal.DOCUMENTS:
        assert doc.slug in detail


def test_a_deployment_missing_a_document_answers_503_rather_than_200(
    client, tmp_path, monkeypatch
):
    """"Three of four" is G24 again, arrived at from the other direction, and a
    probe should see it rather than a founder who followed a link."""
    from margin import config

    (tmp_path / "terms.md").write_text("# Terms\n", encoding="utf-8")
    monkeypatch.setenv("MARGIN_LEGAL_DIR", str(tmp_path))
    config.settings.cache_clear()
    try:
        response = client.get("/legal")
        assert response.status_code == 503
        body = response.json()
        assert body["complete"] is False
        published = {r["slug"]: r["published"] for r in body["documents"]}
        assert published == {
            "terms": True,
            "privacy": False,
            "acceptable-use": False,
            "data-processing": False,
        }
        assert client.get("/legal/privacy").status_code == 404
    finally:
        config.settings.cache_clear()
