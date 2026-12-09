"""`safe_fetch` — §7.4's "fetching is hostile-input handling".

§7.4 gives this function as nine lines of pseudocode and calls out the one hole
a naive implementation leaves:

> No redirect is followed without re-running every check. DNS is resolved once
> and the connection pinned to that address, which closes the rebinding hole
> that a naive `allow_private=False` check leaves open.

This is that function, with every check in §7.4 plus the four doc 04 adds
(conditional GET, per-host pacing, `Retry-After`, a generic user agent). The
checks and the reasons they exist:

| check | what it stops |
|---|---|
| scheme in {http, https} | `file://`, `gopher://`, `data:` |
| resolve once, connect to that IP, carry `Host` + SNI | DNS rebinding |
| every resolved address must be public | SSRF to link-local metadata, loopback, RFC1918 |
| `robots.txt` consulted, result recorded | §0.4's no-scraping-against-ToS constraint |
| `follow_redirects=False`, each hop re-checked | a redirect to `http://169.254.169.254/` |
| streamed body with a hard byte cap | a 4 GB response filling the disk |
| per-host token bucket, `Retry-After` obeyed | being a hammer |
| per-host daily page ceiling in `quota_ledger` | a bug becoming a hammer |

**Why the address check runs over *every* resolved address and not just the one
we connect to.** A host that resolves to one public and one private address is
not a host with a usable public address; it is a host trying something. Pinning
to the public one would work and would also mean the check cannot be relied on,
so the whole resolution has to be clean.

**What this does not do.** It does not retry. Retries belong to `work_item`
(§7.11), which already has attempts, backoff and a dead-letter state, and a
second retry loop inside the fetcher would multiply with the first one — five
work attempts times three fetch attempts is fifteen requests to a host that
asked us to stop.
"""

from __future__ import annotations

import dataclasses
import email.utils
import ipaddress
import logging
import socket
from typing import Any, Final
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy.orm import Session

from margin import quota
from margin.ingest import robots as robots_mod

log = logging.getLogger("margin.ingest.fetch")

#: §7.4's cap. Raised per call by a source that knows it is fetching a bulk
#: file; never raised by default.
MAX_BYTES: Final = 2_000_000

#: §7.4's `httpx.get(url, timeout=20, ...)`.
TIMEOUT: Final = 20.0

#: Request headers that are credentials, lower-cased. Dropped when a redirect
#: leaves the host the caller chose.
#:
#: This is not hypothetical and it is not a GitHub quirk. `safe_fetch` forwards
#: the caller's `headers` verbatim down a redirect chain, which is right for
#: `Accept` and wrong for anything that authenticates: a caller that decides
#: "this URL is on api.github.com, so the token may go" has decided about a
#: host that a `302` can change. One redirect is enough to put a bearer token
#: in a stranger's access log, and every check this module performs on a
#: redirect — the fresh DNS resolution, the IP pin, the robots lookup — is
#: about *reaching* the new host safely, not about what we hand it when we get
#: there.
#:
#: Cross-host only. A redirect within the same host is the ordinary case
#: (`/orgs/x` to a canonical path, `http` to `https`) and dropping the
#: credential there would break authenticated fetches for no gain.
CREDENTIAL_HEADERS: Final[frozenset[str]] = frozenset(
    {"authorization", "proxy-authorization", "cookie", "x-api-key", "api-key"}
)


def _headers_for_redirect(
    headers: dict[str, str] | None, from_host: str, to_host: str
) -> dict[str, str] | None:
    """The caller's headers, minus any credential, when the host changes."""
    if not headers or from_host.casefold() == to_host.casefold():
        return headers
    return {k: v for k, v in headers.items() if k.lower() not in CREDENTIAL_HEADERS}


#: A redirect chain longer than this is a loop or a crawl trap.
MAX_HOPS: Final = 4


class Unsafe(RuntimeError):
    """A fetch that must not happen. §7.4 raises this for every refusal.

    Carries `reason` as a short machine-readable token because it ends up in
    `work_item.last_error`, which §9.3's admin surface groups by error
    signature — and a group key with a URL in it has one member.
    """

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


class Throttled(RuntimeError):
    """The host asked us to come back later, or the daily ceiling is spent.

    Distinct from `Unsafe` because the caller's response is different: a
    throttled fetch is re-enqueued with `not_before`, and an unsafe one is
    never attempted again. doc 04: "Permanent (404, robots-disallowed, contract
    violation): fail immediately, no retries."
    """

    def __init__(self, reason: str, retry_after_seconds: float) -> None:
        super().__init__(f"{reason}; retry after {retry_after_seconds:.0f}s")
        self.reason = reason
        self.retry_after_seconds = retry_after_seconds


@dataclasses.dataclass(frozen=True, slots=True)
class Fetched:
    """What a fetch produced. `not_modified` is a success with no body."""

    url: str
    status: int
    body: bytes
    headers: dict[str, str]
    robots_ok: bool
    #: The address actually connected to, kept so a report can show that the
    #: pin held rather than asserting that it did.
    peer: str
    not_modified: bool = False

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def validators(self) -> dict[str, str]:
        """The cursor fields a conditional re-fetch needs (§7.4)."""
        out = {}
        for header, key in (("etag", "etag"), ("last-modified", "last_modified")):
            value = self.headers.get(header)
            if value:
                out[key] = value
        return out


def _resolve_public(host: str, port: int) -> str:
    """Resolve once, require every answer to be public, return one address.

    §7.4's `resolve_pinned`. The returned address is what the socket connects
    to, and the original host travels in the `Host` header and the TLS SNI, so
    a second resolution between the check and the connect cannot happen — there
    is no second resolution.
    """
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise Unsafe("dns", f"{host}: {exc}") from None
    if not infos:
        raise Unsafe("dns", host)
    addresses: list[str] = []
    for info in infos:
        # `sockaddr[0]` is the address for every family getaddrinfo returns;
        # the stub types the tuple loosely because its length varies.
        raw = str(info[4][0])
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:  # pragma: no cover - getaddrinfo returns literals
            raise Unsafe("dns", f"{host}: unparseable address {raw!r}") from None
        # Everything `ipaddress` can tell us about an address being special.
        # `is_global` alone would reject some legitimate addresses on older
        # Python versions, so the specific categories are named instead.
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise Unsafe("ssrf", f"{host} resolves to {raw}")
        addresses.append(raw)
    # Prefer IPv4: a free Space may have no IPv6 route, and a pinned IPv6
    # address on a v4-only host fails as a timeout rather than as a clear error.
    for raw in addresses:
        if ipaddress.ip_address(raw).version == 4:
            return raw
    return addresses[0]


def _retry_after_seconds(value: str | None) -> float:
    """`Retry-After` as seconds. doc 04: "Honour `Retry-After` on 429/503 exactly."

    The header is either a delta in seconds or an HTTP date; both forms are in
    the wild and a parser that handles only the first silently treats a date as
    zero and retries immediately, which is the opposite of honouring it.

    It always returns a number. A malformed header is still a `429`, and the
    one thing we must not do with one is treat it as permission to retry at
    once — which is what a `None` meaning "no delay given" turns into at the
    call site. So an unreadable value falls back to a minute.

    `parsedate_to_datetime` *raises* on a malformed date rather than returning
    `None`, which is why the exception is caught here: without it a host
    sending `Retry-After: soon` would turn a throttle into an unhandled
    exception, and the one moment a fetcher must not crash is the moment it is
    being asked to slow down.
    """
    if not value:
        return 60.0
    value = value.strip()
    if value.isdigit():
        return min(float(value), 24 * 3600)
    try:
        parsed = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return 60.0
    if parsed is None:
        return 60.0
    from datetime import UTC, datetime

    delta = (parsed.astimezone(UTC) - datetime.now(UTC)).total_seconds()
    # A date already in the past means "retry now"; the floor is zero, not a
    # negative wait, and the caller's own backoff takes over from there.
    return max(0.0, min(delta, 24 * 3600))


def robots_allows(session: Session, url: str, *, client: httpx.Client | None = None) -> bool:
    """Consult `robots.txt`, fetching and caching it if need be.

    Returns the verdict; the caller records it on `source.robots_ok`, which is
    `NOT NULL` precisely so that the record of the check is per fetch and
    cannot be skipped.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host:
        raise Unsafe("host")
    policy = robots_mod.load(session, host)
    if policy is None:
        policy = _fetch_robots(parts, client=client)
        robots_mod.store(session, policy)
    return policy.allows(parts.path or "/")


def _fetch_robots(parts: Any, *, client: httpx.Client | None = None) -> robots_mod.Policy:
    """Read one host's `robots.txt`. Never recurses into the robots check."""
    from datetime import UTC, datetime

    port = parts.port or (443 if parts.scheme == "https" else 80)
    host = (parts.hostname or "").lower()
    now = datetime.now(UTC)
    try:
        ip = _resolve_public(host, port)
    except Unsafe:
        # An unresolvable or non-public host disallows everything, and it does
        # so for 24 h. The alternative — retrying DNS on every URL — turns one
        # bad host into a resolver flood.
        return robots_mod.Policy(host=host, body="", fetched_at=now, unreadable=True)
    target = urlunsplit((parts.scheme, _authority(ip, parts.port), "/robots.txt", "", ""))
    owns_client = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=False)
    try:
        response = client.get(
            target,
            headers={"Host": _authority(host, parts.port), "User-Agent": robots_mod.USER_AGENT},
            extensions={"sni_hostname": host},
        )
        if response.status_code in (404, 410):
            return robots_mod.Policy(host=host, body="", fetched_at=now, absent=True)
        if response.status_code >= 400:
            return robots_mod.Policy(host=host, body="", fetched_at=now, unreadable=True)
        body = response.content[: robots_mod.MAX_ROBOTS_BYTES].decode("utf-8", "replace")
        return robots_mod.Policy(host=host, body=body, fetched_at=now)
    except httpx.HTTPError as exc:
        log.warning("robots.txt unreadable", extra={"host": host, "error": str(exc)})
        return robots_mod.Policy(host=host, body="", fetched_at=now, unreadable=True)
    finally:
        if owns_client:
            client.close()


def _authority(host_or_ip: str, port: int | None) -> str:
    bracketed = f"[{host_or_ip}]" if ":" in host_or_ip else host_or_ip
    return f"{bracketed}:{port}" if port else bracketed


def safe_fetch(
    session: Session,
    url: str,
    *,
    max_bytes: int = MAX_BYTES,
    validators: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    client: httpx.Client | None = None,
    charge_quota: bool = True,
    _hops: int = 0,
) -> Fetched:
    """Fetch a third-party URL, or refuse to.

    `validators` carries the previous fetch's `etag` / `last_modified` from the
    source's watermark, and is turned into `If-None-Match` / `If-Modified-Since`.
    §7.4: "Conditional requests are mandatory. A `304` costs nothing and is the
    normal case for weekly sources."
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise Unsafe("scheme", parts.scheme or "(none)")
    host = (parts.hostname or "").lower()
    if not host:
        raise Unsafe("host", url)
    port = parts.port or (443 if parts.scheme == "https" else 80)

    owns_client = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=False)
    try:
        if not robots_allows(session, url, client=client):
            # Recorded, not just refused: doc 04 wants the record to exist "so
            # an audit can show we checked", and the audit is the `source` row
            # the caller writes with `robots_ok = false`.
            raise Unsafe("robots", url)

        if charge_quota:
            resource = f"{quota.HOST_PREFIX}{host}"
            if not quota.consume(session, resource, 1):
                raise Throttled(f"daily page ceiling for {host}", 3600.0)
            # The ceiling is a shared counter and has to be committed before a
            # long fetch, or two workers both see room while both are fetching.
            session.commit()

        policy = robots_mod.load(session, host)
        robots_mod.pace(host, policy.delay_seconds if policy else robots_mod.DEFAULT_DELAY_SECONDS)

        ip = _resolve_public(host, port)
        pinned = urlunsplit(
            (parts.scheme, _authority(ip, parts.port), parts.path, parts.query, "")
        )
        request_headers = {
            "Host": _authority(host, parts.port),
            "User-Agent": robots_mod.USER_AGENT,
            "Accept-Encoding": "gzip",
            **(headers or {}),
        }
        for key, header in (("etag", "If-None-Match"), ("last_modified", "If-Modified-Since")):
            value = (validators or {}).get(key)
            if value:
                request_headers[header] = value

        body = bytearray()
        with client.stream(
            "GET", pinned, headers=request_headers, extensions={"sni_hostname": host}
        ) as response:
            status = response.status_code
            if status in (429, 503):
                raise Throttled(
                    f"{host} returned {status}",
                    _retry_after_seconds(response.headers.get("retry-after")),
                )
            if status in (301, 302, 303, 307, 308):
                location = response.headers.get("location")
                if not location or _hops >= MAX_HOPS:
                    raise Unsafe("redirect", location or "(none)")
                nxt = httpx.URL(pinned).join(location)
                # The join happened against the *pinned* URL, so the host is
                # the IP. Put the real host back before re-checking, otherwise
                # a relative redirect would be fetched without a robots check
                # for the name it actually belongs to.
                if nxt.host == ip:
                    nxt = nxt.copy_with(host=host)
                return safe_fetch(
                    session,
                    str(nxt),
                    max_bytes=max_bytes,
                    validators=None,  # a validator belongs to the URL it came from
                    # A credential belongs to the host it was issued for, and a
                    # redirect can name any host at all.
                    headers=_headers_for_redirect(headers, host, nxt.host or host),
                    client=client,
                    charge_quota=charge_quota,
                    _hops=_hops + 1,
                )
            if status == 304:
                return Fetched(
                    url=url,
                    status=304,
                    body=b"",
                    headers={k.lower(): v for k, v in response.headers.items()},
                    robots_ok=True,
                    peer=ip,
                    not_modified=True,
                )
            # Streamed, so the cap is enforced before the bytes are in memory
            # rather than after. A `Content-Length` check alone is advisory —
            # the header is the server's claim about the body, not the body.
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > max_bytes:
                    raise Unsafe("size", f"{host} exceeded {max_bytes} bytes")
            if status >= 400:
                raise Unsafe("status", f"{host} returned {status}")
            return Fetched(
                url=url,
                status=status,
                body=bytes(body),
                headers={k.lower(): v for k, v in response.headers.items()},
                robots_ok=True,
                peer=ip,
            )
    except httpx.HTTPError as exc:
        # A transport failure is transient and `work_item` owns the retry, so
        # it is raised as itself rather than wrapped in `Unsafe`, which the
        # caller treats as permanent.
        raise Throttled(f"{host}: {type(exc).__name__}", 120.0) from exc
    finally:
        if owns_client:
            client.close()
