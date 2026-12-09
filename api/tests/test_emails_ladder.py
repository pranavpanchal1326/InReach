"""M2 — DNS, provider classification and the `RCPT` prober.

The SMTP tests run against a **real server**: an in-process socket listener
that speaks enough SMTP for `smtplib` to complete a conversation with it.
That is deliberate and it follows §13's discipline — "fake the network, never
the database" — one level down. A mocked `probe()` would test the mock; what
needs testing here is the client's own ordering and arithmetic, which is where
`docs/04`'s catch-all-first rule either holds or does not.

The server also lets the expensive cases be pinned cheaply: a domain that
accepts everything, a domain that rejects nonsense and accepts one real
mailbox, a greylisting domain, a server that blocks the prober, and a port
nothing is listening on — the last being the measured condition on this
machine (`docs/21` point 3).
"""

from __future__ import annotations

import contextlib
import socket
import threading
from collections.abc import Callable, Iterator

import pytest

from margin.emails import dnsq, providers, smtp_probe

# ════════════════════════════════════════════════════════════════════════
# A real, tiny SMTP server
# ════════════════════════════════════════════════════════════════════════


class FakeSmtpServer:
    """Speaks the five verbs the prober uses, and records the conversation.

    `rcpt_policy` maps a recipient to a reply line, which is how one server
    impersonates a catch-all domain, a strict domain, a greylisting domain or
    one that has decided to refuse us.
    """

    def __init__(self, rcpt_policy: Callable[[str], str]) -> None:
        self.rcpt_policy = rcpt_policy
        #: Every recipient offered, in order. The catch-all-first rule is a
        #: claim about *order*, so the test needs the order.
        self.recipients: list[str] = []
        self.commands: list[str] = []
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                self._sock.settimeout(0.3)
                conn, _ = self._sock.accept()
            except (TimeoutError, OSError):
                continue
            threading.Thread(target=self._session, args=(conn,), daemon=True).start()

    def _session(self, conn: socket.socket) -> None:
        with conn:
            fh = conn.makefile("rb")
            conn.sendall(b"220 fake.test ESMTP ready\r\n")
            while True:
                line = fh.readline()
                if not line:
                    return
                text = line.decode("utf-8", "replace").strip()
                verb = text.split()[0].upper() if text else ""
                self.commands.append(text)
                if verb in ("EHLO", "HELO"):
                    conn.sendall(b"250-fake.test\r\n250 SIZE 10240000\r\n")
                elif verb == "MAIL":
                    conn.sendall(b"250 2.1.0 Ok\r\n")
                elif verb == "RCPT":
                    recipient = text.partition(":")[2].strip().strip("<>")
                    self.recipients.append(recipient)
                    conn.sendall(self.rcpt_policy(recipient).encode() + b"\r\n")
                elif verb == "QUIT":
                    conn.sendall(b"221 2.0.0 Bye\r\n")
                    return
                elif verb == "DATA":
                    # Never reached: the prober cannot issue DATA. Answering
                    # with a refusal means that if it ever were reached, the
                    # test would fail rather than silently accept a message.
                    conn.sendall(b"554 5.7.1 this server never accepts DATA\r\n")
                else:
                    conn.sendall(b"250 2.0.0 Ok\r\n")

    def close(self) -> None:
        self._stop.set()
        with contextlib.suppress(OSError):
            self._sock.close()


def _prober_against(server: FakeSmtpServer) -> smtp_probe.SmtpProber:
    """A prober that connects to the fake server instead of port 25.

    The seam is the connection factory, so everything above it — the probe
    ordering, the catch-all adjudication, the reply classification — is the
    real implementation.
    """

    def connect(_mx_host: str) -> smtp_probe.Transport:
        return smtp_probe._NoDataSmtp(  # noqa: SLF001 - the guarded client is the point
            host="127.0.0.1", port=server.port, timeout=5.0
        )

    return smtp_probe.SmtpProber(connect=connect, pause_seconds=0.0)


@pytest.fixture
def strict_server() -> Iterator[FakeSmtpServer]:
    """Rejects everything but one known mailbox — a verifiable domain."""

    def policy(recipient: str) -> str:
        if recipient.casefold() == "arjun@zyro.in":
            return "250 2.1.5 Ok"
        return "550 5.1.1 <" + recipient + ">: Recipient address rejected: User unknown"

    server = FakeSmtpServer(policy)
    yield server
    server.close()


@pytest.fixture
def catch_all_server() -> Iterator[FakeSmtpServer]:
    server = FakeSmtpServer(lambda _r: "250 2.1.5 Ok")
    yield server
    server.close()


# ════════════════════════════════════════════════════════════════════════
# The prober
# ════════════════════════════════════════════════════════════════════════


def test_the_nonsense_probe_goes_first(strict_server: FakeSmtpServer) -> None:
    """`docs/04`: "Most implementations do this backwards." The ordering is
    the control, so it is asserted on the server's own record."""
    probe = _prober_against(strict_server).probe(
        "zyro.in", ("mx.zyro.in",), ["arjun@zyro.in", "a.mehta@zyro.in"]
    )
    offered = strict_server.recipients
    assert len(offered) >= 3
    assert all(r.startswith("verify-probe-") for r in offered[: smtp_probe.CATCH_ALL_PROBES])
    assert "arjun@zyro.in" in offered[smtp_probe.CATCH_ALL_PROBES :]
    assert probe.catch_all is False


def test_two_nonsense_probes_decide_the_catch_all_question(
    strict_server: FakeSmtpServer,
) -> None:
    """`docs/04`: "a single RCPT response is never enough on its own"."""
    _prober_against(strict_server).probe("zyro.in", ("mx.zyro.in",), [])
    nonsense = [r for r in strict_server.recipients if r.startswith("verify-probe-")]
    assert len(nonsense) == smtp_probe.CATCH_ALL_PROBES == 2
    assert len(set(nonsense)) == 2, "the two probes must be different addresses"


def test_a_strict_domain_verifies_the_real_mailbox(strict_server: FakeSmtpServer) -> None:
    probe = _prober_against(strict_server).probe(
        "zyro.in", ("mx.zyro.in",), ["arjun@zyro.in", "nobody@zyro.in"]
    )
    assert probe.catch_all is False
    assert probe.reachable is True
    good = probe.for_address("arjun@zyro.in")
    bad = probe.for_address("nobody@zyro.in")
    assert good is not None and good.outcome == smtp_probe.ACCEPT and good.code == 250
    assert bad is not None and bad.outcome == smtp_probe.REJECT and bad.code == 550
    assert good.is_informative and bad.is_informative


def test_a_catch_all_domain_is_not_probed_further(catch_all_server: FakeSmtpServer) -> None:
    """Every answer would be 250 and none would mean anything, so the RCPTs
    would be spent against our own reputation for nothing."""
    probe = _prober_against(catch_all_server).probe(
        "zyro.in", ("mx.zyro.in",), ["arjun@zyro.in", "a.mehta@zyro.in", "priya@zyro.in"]
    )
    assert probe.catch_all is True
    assert probe.results == (), "no candidate should be probed on a catch-all domain"
    assert all(r.startswith("verify-probe-") for r in catch_all_server.recipients)


def test_one_connection_serves_every_rcpt(strict_server: FakeSmtpServer) -> None:
    """Reconnecting per candidate is what gets a prober rate-limited."""
    prober = _prober_against(strict_server)
    prober.probe("zyro.in", ("mx.zyro.in",), ["arjun@zyro.in", "a.mehta@zyro.in"])
    assert prober.connections == 1
    # `smtplib` sends its verbs lowercase, so the record is normalised rather
    # than matched literally.
    verbs = [c.split()[0].upper() for c in strict_server.commands if c.strip()]
    assert verbs.count("QUIT") == 1
    assert verbs.count("MAIL") == 1
    assert verbs.count("EHLO") == 1
    assert verbs.count("RCPT") == 4, "two nonsense probes, then two candidates"


def test_the_envelope_sender_is_the_null_reverse_path(
    strict_server: FakeSmtpServer,
) -> None:
    """`MAIL FROM:<>` is what a bounce uses — the correct envelope for a probe
    that will never deliver."""
    _prober_against(strict_server).probe("zyro.in", ("mx.zyro.in",), ["arjun@zyro.in"])
    mail_from = [c for c in strict_server.commands if c.upper().startswith("MAIL")]
    assert mail_from == ["mail FROM:<>"] or mail_from[0].lower().endswith("<>")


def test_data_is_never_sent(strict_server: FakeSmtpServer) -> None:
    _prober_against(strict_server).probe("zyro.in", ("mx.zyro.in",), ["arjun@zyro.in"])
    assert not any(c.upper().startswith("DATA") for c in strict_server.commands)


def test_the_prober_cannot_deliver_even_if_asked() -> None:
    """`§0.4` as a control rather than a promise: the delivery verbs raise.

    `send` is **not** in this list, and that is the corrected design rather
    than an omission: it is the low-level socket write every verb goes
    through, so forbidding it blocked the conversation instead of the
    delivery. The protocol-level guard below is what actually makes `DATA`
    unreachable, including for a caller that bypasses the helpers.
    """
    client = smtp_probe._NoDataSmtp.__new__(smtp_probe._NoDataSmtp)  # noqa: SLF001
    for verb in ("data", "sendmail", "send_message"):
        with pytest.raises(RuntimeError, match="never delivers"):
            getattr(client, verb)("x")
    for forbidden in ("DATA", "data", "BDAT 12"):
        with pytest.raises(RuntimeError, match="never delivers"):
            client.putcmd(forbidden)


def test_the_guard_does_not_break_the_conversation(strict_server: FakeSmtpServer) -> None:
    """The regression test for the bug above: the guard must leave every
    non-delivering verb working, or the prober raises before it probes."""
    probe = _prober_against(strict_server).probe(
        "zyro.in", ("mx.zyro.in",), ["arjun@zyro.in"]
    )
    assert probe.reachable is True
    assert probe.catch_all is False
    assert [c.split()[0].upper() for c in strict_server.commands if c.strip()][:2] == [
        "EHLO",
        "MAIL",
    ]


def test_an_unreachable_port_is_our_problem_not_the_domains() -> None:
    """The measured condition on this machine. `docs/21` point 3: a prober
    that cannot connect must never record "mailbox does not exist"."""
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()

    def connect(_mx: str) -> smtp_probe.Transport:
        return smtp_probe._NoDataSmtp(host="127.0.0.1", port=port, timeout=1.0)  # noqa: SLF001

    probe = smtp_probe.SmtpProber(connect=connect, pause_seconds=0.0).probe(
        "zyro.in", ("mx.zyro.in",), ["arjun@zyro.in"]
    )
    assert probe.reachable is False
    assert probe.catch_all is None
    assert probe.results == ()
    assert probe.note


def test_no_mx_host_means_no_conversation() -> None:
    prober = smtp_probe.SmtpProber(pause_seconds=0.0)
    probe = prober.probe("zyro.in", (), ["arjun@zyro.in"])
    assert probe.reachable is False and prober.connections == 0


def test_the_per_domain_rcpt_budget_is_enforced(strict_server: FakeSmtpServer) -> None:
    """`names.CANDIDATE_CAP` bounds what is generated; this bounds what a mail
    server is asked, which is the number that costs reputation."""
    addresses = [f"person{i}@zyro.in" for i in range(20)]
    probe = _prober_against(strict_server).probe(
        "zyro.in", ("mx.zyro.in",), addresses, max_rcpt=4
    )
    assert len(strict_server.recipients) == 4
    assert len(probe.results) == 4 - smtp_probe.CATCH_ALL_PROBES


@pytest.mark.parametrize(
    ("code", "message", "expected"),
    [
        (250, b"2.1.5 Ok", smtp_probe.ACCEPT),
        (251, b"2.1.5 User not local, will forward", smtp_probe.ACCEPT),
        (550, b"5.1.1 User unknown", smtp_probe.REJECT),
        (551, b"5.1.6 Mailbox moved", smtp_probe.REJECT),
        (450, b"4.2.0 greylisted, try again later", smtp_probe.GREYLIST),
        # A 4xx whose text says we are being refused is not a greylist.
        (421, b"4.7.0 Too many connections from your IP", smtp_probe.BLOCKED),
        # The expensive misreading: a 550 that means "you are blocked" shares
        # its first digit with "no such user" and means the opposite.
        (550, b"5.7.1 Client host blocked using Spamhaus", smtp_probe.BLOCKED),
        (554, b"5.7.1 Service unavailable; access denied", smtp_probe.BLOCKED),
        (552, b"5.2.2 Mailbox full", smtp_probe.REJECT),
    ],
)
def test_reply_classification(code: int, message: bytes, expected: str) -> None:
    assert smtp_probe._classify(code, message) == expected  # noqa: SLF001


def test_a_blocking_server_yields_no_catch_all_verdict() -> None:
    server = FakeSmtpServer(lambda _r: "421 4.7.0 Too many connections from your IP")
    try:
        probe = _prober_against(server).probe("zyro.in", ("mx.zyro.in",), ["arjun@zyro.in"])
        assert probe.reachable is True
        assert probe.catch_all is None, "being refused is not a catch-all finding"
        assert "blocked" in probe.note or "greylist" in probe.note
    finally:
        server.close()


def test_inconsistent_nonsense_answers_are_recorded_as_such() -> None:
    """One accept and one reject on two equally nonexistent addresses means
    the answers are not a function of the mailbox."""
    state = {"n": 0}

    def policy(_r: str) -> str:
        state["n"] += 1
        return "250 2.1.5 Ok" if state["n"] == 1 else "550 5.1.1 User unknown"

    server = FakeSmtpServer(policy)
    try:
        probe = _prober_against(server).probe("zyro.in", ("mx.zyro.in",), ["arjun@zyro.in"])
        assert probe.catch_all is True
        assert "inconsistent" in probe.note
    finally:
        server.close()


# ════════════════════════════════════════════════════════════════════════
# DNS
# ════════════════════════════════════════════════════════════════════════


def test_parse_mx_orders_by_preference_and_deduplicates() -> None:
    assert dnsq.parse_mx(["20 b.example.", "10 a.example.", "10 a.example."]) == (
        "a.example",
        "b.example",
    )


def test_null_mx_is_no_hosts() -> None:
    """RFC 7505: an explicit statement that the domain accepts no mail —
    better evidence than an absent record, because the owner said so."""
    assert dnsq.parse_mx(["0 ."]) == ()


def test_malformed_mx_records_are_skipped_not_fatal() -> None:
    assert dnsq.parse_mx(["not-a-number host.example", "10 good.example"]) == ("good.example",)


def test_parse_spf() -> None:
    present, includes = dnsq.parse_spf(
        ['"v=spf1 include:zoho.in include:_spf.google.com redirect=spf.example.net -all"',
         '"some-other-txt-record"']
    )
    assert present is True
    assert includes == ("zoho.in", "_spf.google.com", "spf.example.net")
    assert dnsq.parse_spf(['"google-site-verification=abc"']) == (False, ())


def test_dmarc_addresses_exclude_the_reporting_vendors() -> None:
    """Measured: the vendor list written from recall missed every host that
    fourteen real domains actually used."""
    records = [
        '"v=DMARC1; p=none; rua=mailto:founder@zyro.in,'
        "mailto:147a824a@mxtoolbox.dmarc-report.com,"
        "mailto:87b0b2df@rua.easydmarc.asia,"
        "mailto:x@vali.email,"
        'mailto:y@dmarc-reports.cloudflare.net!10m"'
    ]
    assert dnsq.parse_dmarc(records) == ("founder@zyro.in",)


def test_dmarc_ignores_a_non_dmarc_txt_record() -> None:
    assert dnsq.parse_dmarc(['"v=spf1 include:x.com -all"']) == ()


def test_lookup_caches_and_counts() -> None:
    resolver = dnsq.DictResolver(
        {
            ("zyro.in", "MX"): (dnsq.OK, ["10 mx.zoho.in."]),
            ("zyro.in", "TXT"): (dnsq.OK, ['"v=spf1 include:zoho.in -all"']),
            ("_dmarc.zyro.in", "TXT"): (dnsq.OK, ['"v=DMARC1; p=none"']),
        }
    )
    client = dnsq.MailDns(resolver)
    first = client.lookup("zyro.in")
    again = client.lookup("ZYRO.IN.")
    assert first is again, "the cache should be hit, and be case- and dot-insensitive"
    assert client.cache_hits == 1
    assert first.mx_hosts == ("mx.zoho.in",)
    assert first.spf_includes == ("zoho.in",)


def test_a_dead_domain_costs_one_query_not_three() -> None:
    """Two extra queries per dead domain is how a polite run becomes impolite."""
    resolver = dnsq.DictResolver({("dead.in", "MX"): (dnsq.NXDOMAIN, [])})
    client = dnsq.MailDns(resolver)
    result = client.lookup("dead.in")
    assert result.is_terminal is True
    assert client.queries == 1
    assert [t[1] for t in resolver.asked] == ["MX"]


def test_a_timeout_is_not_evidence_that_a_domain_is_dead() -> None:
    """A run that discarded on its own network trouble would report a coverage
    number that moved with the weather."""
    resolver = dnsq.DictResolver({("slow.in", "MX"): (dnsq.TIMEOUT, [])})
    result = dnsq.MailDns(resolver).lookup("slow.in")
    assert result.can_receive is False
    assert result.is_terminal is False


# ════════════════════════════════════════════════════════════════════════
# Providers
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("hosts", "domain", "provider_id", "signal"),
    [
        (["aspmx.l.google.com"], "zyro.in", "google_workspace", providers.SIGNAL_OPAQUE),
        (["smtp.google.com"], "zyro.in", "google_workspace", providers.SIGNAL_OPAQUE),
        (["mx.zoho.in", "mx2.zoho.in"], "zyro.in", "zoho", providers.SIGNAL_USABLE),
        (["mx1.titan.email"], "zyro.in", "titan", providers.SIGNAL_USABLE),
        (["zyro-in.mail.protection.outlook.com"], "zyro.in", "microsoft_365",
         providers.SIGNAL_OPAQUE),
        (["mail.zyro.in"], "zyro.in", "self_hosted", providers.SIGNAL_USABLE),
        ([], "zyro.in", "none", providers.SIGNAL_OPAQUE),
        (["mx.something-nobody-knows.example"], "zyro.in", "unknown",
         providers.SIGNAL_OPAQUE),
        (["mx.improvmx.com"], "zyro.in", "improvmx", providers.SIGNAL_FORWARDER),
    ],
)
def test_provider_classification(
    hosts: list[str], domain: str, provider_id: str, signal: str
) -> None:
    provider = providers.classify(hosts, domain=domain)
    assert (provider.id, provider.signal) == (provider_id, signal)


def test_a_gateway_in_front_of_a_mailbox_provider_stays_opaque() -> None:
    """Mimecast in front of Microsoft 365 is a standard enterprise shape, and
    the prober does not choose which host answers port 25."""
    provider = providers.classify(
        ["in-mx.mimecast.com", "zyro-in.mail.protection.outlook.com"], domain="zyro.in"
    )
    assert provider.signal == providers.SIGNAL_OPAQUE


def test_an_unrecognised_mx_defaults_to_carrying_no_information() -> None:
    """The default for an unchecked signal must be "carries no information" —
    assuming usable would promote candidates on a guess about a server."""
    assert providers.classify(["mx.weird.example"]).rcpt_is_informative is False


def test_a_gateway_anywhere_in_the_chain_makes_the_chain_opaque() -> None:
    provider = providers.classify(["mx.zoho.in", "in-mx.mimecast.com"], domain="zyro.in")
    assert provider.signal == providers.SIGNAL_OPAQUE


def test_every_emitted_provider_id_is_reportable() -> None:
    """A breakdown whose columns come from the run's own output silently loses
    the providers that scored zero."""
    ids = providers.all_provider_ids()
    assert "google_workspace" in ids and "zoho" in ids and "none" in ids
    assert len(ids) == len(set(ids))
