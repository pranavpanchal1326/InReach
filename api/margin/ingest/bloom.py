"""The Bloom filter §7.4's MCA stream needs.

> The full master is far larger than a 500 MB Postgres tier. It is never landed
> whole: the ZIP is streamed, each row tested against the DPIIT CIN set held in
> memory as a Bloom filter, and only matches are inserted. Peak memory ~40 MB,
> peak disk 0.

Written out rather than pulled in, for the reason §7.4's own code comment gives
away: `if row["CIN"] in cins: # Bloom first, then exact`. A Bloom filter has
false positives, so the cheap test has to be followed by an exact one, and that
means the structure is really *two* containers with one `__contains__`. A
library that gives only the first half invites the caller to forget the second,
and a false-positive CIN is a company in the corpus that was never recognised —
precisely the kind of quiet wrongness this system's whole provenance chain
exists to prevent.

So `CinFilter` holds both and its `__contains__` is exact. The Bloom filter is
not there for correctness; it is there so that the 94 % of rows which are *not*
in the set are rejected by ten array lookups instead of by hashing a 21-byte
string into a Python set — which, at 2.3 million rows, is the difference
between a stream that finishes inside a tick's budget and one that does not.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterable


class Bloom:
    """A plain Bloom filter: `m` bits, `k` hashes, no deletions.

    `k` hash values come from one SHA-256 digest sliced into 32-bit words
    rather than from `k` separate hash calls. The digest gives 8 words, so
    `k <= 8` costs exactly one hash per lookup; above that a second digest is
    taken over the first. Kirsch–Mitzenmacher double hashing would do it in
    two, but slicing a cryptographic digest needs no argument about
    independence and the cost is the same.
    """

    __slots__ = ("bits", "k", "m", "n")

    def __init__(self, capacity: int, error_rate: float = 0.001) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        if not 0.0 < error_rate < 1.0:
            raise ValueError("error_rate must be in (0, 1)")
        # The textbook optimum: m = -n ln p / (ln 2)^2, k = (m/n) ln 2.
        self.m = max(8, int(math.ceil(-capacity * math.log(error_rate) / (math.log(2) ** 2))))
        self.m += (-self.m) % 8  # byte-align, so `bits` is a whole bytearray
        self.k = max(1, int(round((self.m / capacity) * math.log(2))))
        self.bits = bytearray(self.m // 8)
        self.n = 0

    def _positions(self, item: str) -> list[int]:
        digest = hashlib.sha256(item.encode("utf-8")).digest()
        out: list[int] = []
        while len(out) < self.k:
            for i in range(0, 32, 4):
                if len(out) == self.k:
                    break
                out.append(int.from_bytes(digest[i : i + 4], "big") % self.m)
            else:
                digest = hashlib.sha256(digest).digest()
        return out

    def add(self, item: str) -> None:
        for pos in self._positions(item):
            self.bits[pos >> 3] |= 1 << (pos & 7)
        self.n += 1

    def __contains__(self, item: str) -> bool:
        """`False` is certain. `True` is "probably", at `error_rate`."""
        return all(self.bits[p >> 3] & (1 << (p & 7)) for p in self._positions(item))

    @property
    def bytes_used(self) -> int:
        return len(self.bits)

    def __len__(self) -> int:
        return self.n


class CinFilter:
    """§7.4's "Bloom first, then exact", as one object.

    `__contains__` is exact. The Bloom filter is a fast rejecter in front of
    the set, never a substitute for it.
    """

    __slots__ = ("bloom", "exact", "probes", "bloom_rejected", "bloom_false_positives")

    def __init__(self, cins: Iterable[str], *, error_rate: float = 0.001) -> None:
        exact = {c.strip().upper() for c in cins if c and c.strip()}
        self.exact = exact
        self.bloom = Bloom(max(len(exact), 1), error_rate)
        for cin in exact:
            self.bloom.add(cin)
        #: Counters, so a run can report what the filter actually did rather
        #: than what its parameters predict. G13's rule — every figure is a
        #: budget until something measures it — applies to a false-positive
        #: rate as much as to a latency.
        self.probes = 0
        self.bloom_rejected = 0
        self.bloom_false_positives = 0

    def __contains__(self, cin: object) -> bool:
        self.probes += 1
        if not isinstance(cin, str):
            return False
        key = cin.strip().upper()
        if key not in self.bloom:
            self.bloom_rejected += 1
            return False
        if key in self.exact:
            return True
        self.bloom_false_positives += 1
        return False

    def __len__(self) -> int:
        return len(self.exact)

    def stats(self) -> dict[str, object]:
        measured = (
            self.bloom_false_positives / (self.probes - self.bloom_rejected)
            if self.probes > self.bloom_rejected
            else 0.0
        )
        return {
            "cins": len(self.exact),
            "bloom_bytes": self.bloom.bytes_used,
            "bloom_hashes": self.bloom.k,
            "probes": self.probes,
            "bloom_rejected": self.bloom_rejected,
            "bloom_false_positives": self.bloom_false_positives,
            "measured_fp_rate_among_passes": round(measured, 6),
        }
