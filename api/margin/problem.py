"""RFC 9457 problem documents, in one place.

Appendix C: "Errors are RFC 9457 problem documents." That was a function
inside `margin.app` while `app` was the only module with routes. M4 adds a
router, and a second copy of this would be a second error format — which is
exactly the kind of drift that makes an API contract a description rather than
a specification.

`type` is a document identifier, not a URL that has to resolve. A dereferenceable
type URI is a nice thing to have and a terrible thing to half-have: a link that
404s is worse than no link.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

PROBLEM = "application/problem+json"


def problem(
    request: Request, *, code: int, title: str, detail: str | None = None
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": f"about:margin/{title.lower().replace(' ', '-')}",
        "title": title,
        "status": code,
        "instance": str(request.url.path),
        "trace_id": getattr(request.state, "trace_id", None),
    }
    if detail:
        body["detail"] = detail
    return JSONResponse(body, status_code=code, media_type=PROBLEM)
