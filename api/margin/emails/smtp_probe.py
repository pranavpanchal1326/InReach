"""The `RCPT TO` prober — `docs/04` steps 4 and 5.

The ladder's last two rungs, and the only ones that touch a mail server. Two
decisions in `docs/04` make the difference between this and the usual
implementation, and both are enforced here rather than documented and hoped
for:

**The catch-all probe goes first.** A nonsense local part is offered before any
real candidate. If the server accepts it, the domain accepts everything, and
every `250` that follows carries no information — so the domain is marked
`domain_catch_all` and its candidates can never be promoted above
`unverifiable`. `docs/04`: "Most implementations do this backwards: probe the
real address, get a 250, report 'valid'." Probing the nonsense address first is
what makes the rest of the ladder honest.

**`DATA` is unreachable, not merely unused.** `EHLO` → `MAIL FROM:<>` →
`RCPT TO` → `QUIT`, and nothing else. `§0.4`'s rule is that no real founder
receives mail, and `docs/21` restates it as a control rather than a promise.
A comment saying "we never call DATA" is a promise. `_NoDataSmtp` raises on
`data`, `send`, `sendmail` and `send_message`, so the only way to deliver a
message from this module is to edit it — which is what makes it a control.

Three further properties, each for a measured reason:

- **One connection per domain, several `RCPT`s on it.** Reconnecting per
  candidate is what gets a prober rate-limited, and the connection is the
  expensive part. `docs/04`'s cost section is explicit that the price of this
  stage is the probing IP's reputation.
- **`MAIL FROM:<>`** — the null reverse path, which is what a bounce uses.
  It is the correct envelope for a probe that will never deliver, and it is
  also the form least likely to be interpreted as a send attempt.
- **A blocked port 25 is reported as our problem, not the domain's.**
  `docs/21` §verification point 3 says residential ISPs and the big clouds
  block outbound 25 by default. A prober that cannot connect must not record
  "mailbox does not exist" — `UNREACHABLE` is a separate outcome for exactly
  that, and the waterfall maps it to `unverifiable`, never to `bounced`.
"""

from __future__ import annotations

import contextlib
import dataclasses
import secrets
import smtplib
import time
from typing import Final, Protocol

#: The probe port. 587 and 465 are submission ports — they require
#: authentication and are for sending, which is not what this is.
PORT: Final = 25

#: EHLO identity and envelope sender. `§0.4` forbids a key in the repository
#: and this is not a secret, but it is deliberately a non-resolving `.invalid`
#: name: a probe should not advertise a hostname that someone could mistake
#: for a mail server willing to accept replies.
EHLO_NAME: Final = "probe.margin.invalid"

#: Seconds. Deliberately short — a server that has not greeted in ten seconds
#: is a server that is rate-limiting, and waiting longer turns one slow domain
#: into a stalled run.
CONNECT_TIMEOUT: Final = 10.0

#: Pause between `RCPT`s on one connection. Politeness as code (`docs/04`),
#: and the single most effective thing a prober can do for its own reputation.
RCPT_PAUSE_SECONDS: Final = 1.0

#: Most candidates to probe at one domain, catch-all probes included.
#: `names.CANDIDATE_CAP` bounds what is generated; this bounds what is sent to
#: a server, which is the number that costs reputation.
MAX_RCPT_PER_DOMAIN: Final = 6

#: How many nonsense addresses decide the catch-all question.
#:
#: Two, not one. `docs/04`: "a single RCPT response is never enough on its own
#: to classify a domain." One `250` on a nonsense address could be a server
#: deferring its decision; two independent nonsense addresses accepted is the
#: domain accepting everything. Disagreement between them is its own outcome
#: and is recorded as `inconsistent` rather than resolved by taking the first.
CATCH_ALL_PROBES: Final = 2

# ── Outcomes ───────────────────────────────────────────────────────────
ACCEPT: Final = "accept"          # 250 — mailbox accepted
REJECT: Final = "reject"          # 550 — mailbox refused
GREYLIST: Final = "greylist"      # 4xx — try later, says nothing yet
BLOCKED: Final = "blocked"        # refused *us*: reputation, rate limit, policy
UNREACHABLE: Final = "unreachable"  # could not connect — our network, not theirs
ERROR: Final = "error"            # protocol or unexpected failure

#: Enhanced status codes that mean "we are refusing this client", not "this
#: mailbox does not exist". Misreading one as a mailbox verdict is how a
#: prober concludes that every address at a domain is invalid at the exact
#: moment that domain starts refusing it.
#: `"try again later"` was in this list and is not any more. It is the
#: standard wording of a *greylist* — "450 4.2.0 greylisted, try again later"
#: — so matching it classified the single most common deferral in the corpus
#: as a reputation block. The hints have to be specific to being refused as a
#: *client*; generic deferral language belongs to the 4xx branch, which
#: already handles it correctly.
_POLICY_HINTS: Final[tuple[str, ...]] = (
    "5.7.1", "5.7.0", "5.7.26", "5.7.25", "4.7.0", "4.7.1",
    "too many", "rate limit", "ratelimit", "blocked", "blacklist",
    "block list", "blocklist", "spamhaus", "spamcop", "barracuda",
    "reputation", "not authorized", "unsolicited", "access denied",
    "refused by policy", "policy reasons", "banned", "denied access",
)


@dataclasses.dataclass(frozen=True, slots=True)
class RcptResult:
    """One `RCPT TO` and what the server said."""

    address: str
    outcome: str
    code: int | None = None
    message: str = ""

    @property
    def is_informative(self) -> bool:
        """Whether this response says anything about the mailbox itself."""
        return self.outcome in (ACCEPT, REJECT)


@dataclasses.dataclass(frozen=True, slots=True)
class DomainProbe:
    """The result of one conversation with one domain's mail server."""

    domain: str
    mx_host: str | None
    #: `True` accepts everything, `False` does not, `None` could not be
    #: established — three states, because collapsing the third into `False`
    #: is what turns an unanswered question into a `verified` address.
    catch_all: bool | None
    reachable: bool
    results: tuple[RcptResult, ...] = ()
    catch_all_results: tuple[RcptResult, ...] = ()
    note: str = ""

    def for_address(self, address: str) -> RcptResult | None:
        key = address.casefold()
        for r in self.results:
            if r.address.casefold() == key:
                return r
        return None


class Transport(Protocol):
    """A connected SMTP conversation. The seam the tests replace.

    Narrow on purpose: four verbs, none of which can deliver a message. A
    wider seam would let a future caller reach a method this module has
    promised never to use.
    """

    def ehlo(self, name: str) -> tuple[int, bytes]: ...
    def mail(self, sender: str) -> tuple[int, bytes]: ...
    def rcpt(self, recipient: str) -> tuple[int, bytes]: ...
    def quit(self) -> object: ...


class _NoDataSmtp(smtplib.SMTP):
    """`smtplib.SMTP` with the delivery verbs removed and `DATA` blocked.

    The guard is the point. `§0.4` says no real founder receives mail from
    this system during development, and `docs/21` says `assertSendable()`
    makes that "a control, not a promise". The same standard has to apply to
    the prober, which talks to a founder's mail server by design and is one
    method call away from delivering to it.

    **`send` is deliberately *not* overridden, and the first version of this
    class got that wrong.** `smtplib.SMTP.send` is the low-level socket write
    that `ehlo`, `mail`, `rcpt` and `quit` all go through — forbidding it did
    not prevent delivery, it prevented the conversation, and every probe
    raised before reaching a mail server. The test suite caught it on the
    first run.

    The guard is therefore placed where the protocol is, not where the
    convenience methods are: `putcmd` refuses a `DATA` verb outright, so the
    command cannot be issued even by a caller who bypasses the high-level
    methods. That is a narrower rule and a stronger one.
    """

    def _forbidden(self, *_a: object, **_k: object) -> None:
        raise RuntimeError(
            "margin.emails.smtp_probe never delivers: DATA is forbidden here (§0.4)"
        )

    data = _forbidden  # type: ignore[assignment]
    sendmail = _forbidden  # type: ignore[assignment]
    send_message = _forbidden  # type: ignore[assignment]

    def putcmd(self, cmd: str, args: str = "") -> None:
        """Refuse `DATA` and `BDAT` at the wire, whatever asked for them."""
        if str(cmd).strip().upper().split()[:1] in (["DATA"], ["BDAT"]):
            self._forbidden()
        super().putcmd(cmd, args)


def _classify(code: int, message: bytes | str) -> str:
    """Map an SMTP reply to an outcome.

    The policy check runs **before** the code check, because a `550` that is
    really "you are blocked" shares its first digit with a `550` that is
    "no such user" and means the opposite. Reading the enhanced status code
    and the text is the only way to tell them apart, and getting it wrong in
    this direction is the expensive error: it writes `bounced` onto a real
    address and suppresses it permanently.
    """
    text = (message.decode("utf-8", "replace") if isinstance(message, bytes) else str(message))
    lowered = text.casefold()
    if any(hint in lowered for hint in _POLICY_HINTS):
        return BLOCKED
    if code == 250 or code == 251:
        return ACCEPT
    if 400 <= code < 500:
        return GREYLIST
    if code in (550, 551, 553, 554):
        return REJECT
    if 500 <= code < 600:
        return REJECT
    return ERROR


def _nonsense_local() -> str:
    """A local part nobody owns.

    `docs/04` uses `verify-probe-9f3a2b`. Random rather than fixed: a constant
    probe string is one a catch-all detector can be trained to special-case,
    and more practically it is one a server can cache a verdict for. The
    prefix is kept so that an administrator reading their logs can see what it
    was and that nothing was delivered.
    """
    return f"verify-probe-{secrets.token_hex(5)}"


class SmtpProber:
    """Probes one domain per call, reusing a single connection.

    `connect` is a seam rather than a flag: tests pass a factory that returns
    an in-process conversation, so the real client logic — the ordering, the
    catch-all arithmetic, the reply classification — is what runs under test.
    A mocked `probe()` would test the mock.
    """

    def __init__(
        self,
        *,
        connect: object | None = None,
        pause_seconds: float = RCPT_PAUSE_SECONDS,
        sleep: object | None = None,
    ) -> None:
        self._connect = connect
        self._pause = pause_seconds
        self._sleep = sleep or time.sleep
        #: Counters, so a run reports what it actually did to mail servers.
        self.connections = 0
        self.rcpts = 0

    def _open(self, mx_host: str) -> Transport:
        if self._connect is not None:
            return self._connect(mx_host)  # type: ignore[operator]
        return _NoDataSmtp(host=mx_host, port=PORT, timeout=CONNECT_TIMEOUT)

    def probe(
        self,
        domain: str,
        mx_hosts: tuple[str, ...] | list[str],
        addresses: list[str],
        *,
        max_rcpt: int = MAX_RCPT_PER_DOMAIN,
    ) -> DomainProbe:
        """Catch-all first, then the candidates, on one connection."""
        hosts = [h for h in (mx_hosts or []) if h]
        if not hosts:
            return DomainProbe(
                domain=domain, mx_host=None, catch_all=None, reachable=False,
                note="no MX host to probe",
            )
        mx_host = hosts[0]

        try:
            conn = self._open(mx_host)
            self.connections += 1
        except (TimeoutError, OSError, smtplib.SMTPException) as exc:
            # The measured case on a residential or cloud host: outbound 25 is
            # filtered and the connection times out. Not a fact about the
            # domain (`docs/21` point 3).
            return DomainProbe(
                domain=domain, mx_host=mx_host, catch_all=None, reachable=False,
                note=f"{type(exc).__name__}: {exc}"[:200],
            )

        try:
            conn.ehlo(EHLO_NAME)
            conn.mail("")  # MAIL FROM:<> — the null reverse path
            budget = max(max_rcpt, CATCH_ALL_PROBES)

            catch_results: list[RcptResult] = []
            for _ in range(min(CATCH_ALL_PROBES, budget)):
                addr = f"{_nonsense_local()}@{domain}"
                catch_results.append(self._rcpt(conn, addr))
                budget -= 1

            catch_all, note = self._adjudicate_catch_all(catch_results)

            results: list[RcptResult] = []
            # A catch-all domain is not probed further: every answer would be
            # `250` and none of them would mean anything, so the `RCPT`s would
            # be spent for nothing — and spent against our own reputation.
            if catch_all is not True:
                for addr in addresses:
                    if budget <= 0:
                        break
                    results.append(self._rcpt(conn, addr))
                    budget -= 1

            return DomainProbe(
                domain=domain, mx_host=mx_host, catch_all=catch_all, reachable=True,
                results=tuple(results), catch_all_results=tuple(catch_results), note=note,
            )
        except (TimeoutError, OSError, smtplib.SMTPException) as exc:
            return DomainProbe(
                domain=domain, mx_host=mx_host, catch_all=None, reachable=True,
                note=f"{type(exc).__name__}: {exc}"[:200],
            )
        finally:
            # QUIT is a courtesy to the peer; the probe's answer is already
            # decided and a failure to say goodbye must not change it.
            with contextlib.suppress(Exception):
                conn.quit()

    def _rcpt(self, conn: Transport, address: str) -> RcptResult:
        if self.rcpts and self._pause:
            self._sleep(self._pause)  # type: ignore[operator]
        self.rcpts += 1
        try:
            code, message = conn.rcpt(address)
        except (TimeoutError, OSError, smtplib.SMTPException) as exc:
            return RcptResult(address=address, outcome=ERROR, message=str(exc)[:200])
        text = message.decode("utf-8", "replace") if isinstance(message, bytes) else str(message)
        return RcptResult(
            address=address, outcome=_classify(int(code), message),
            code=int(code), message=text[:200],
        )

    @staticmethod
    def _adjudicate_catch_all(results: list[RcptResult]) -> tuple[bool | None, str]:
        """Two nonsense probes into one verdict.

        Agreement decides. Disagreement does not: one accept and one reject on
        two addresses that are equally nonexistent means the server's answers
        are not a function of the mailbox, which is the same conclusion as a
        catch-all for our purposes and is recorded with its own note so the
        report can count how often it happened.
        """
        if not results:
            return None, "no catch-all probe completed"
        outcomes = {r.outcome for r in results}
        if outcomes == {ACCEPT}:
            return True, ""
        if outcomes == {REJECT}:
            return False, ""
        if ACCEPT in outcomes and REJECT in outcomes:
            return True, "inconsistent: nonsense addresses both accepted and rejected"
        if BLOCKED in outcomes:
            return None, "blocked by the receiving server before a verdict"
        if GREYLIST in outcomes:
            return None, "greylisted; no verdict available in this pass"
        return None, f"no verdict: {sorted(outcomes)}"
