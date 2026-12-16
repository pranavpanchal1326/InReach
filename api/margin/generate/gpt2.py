"""G8's scorer, `gpt2`, in numpy: the measured model without a 1 GB runtime.

§8.11 measured G8 with GPT-2 small (124M) through `transformers` and torch, and
`gates.GptTwoScorer` is that path. Neither library is in the API image — torch
alone is about a gigabyte — so G8 has abstained on every draft the product has
written, and the strongest gate in the project has never run where letters are
made.

GPT-2 small is a short, fully specified network: token and position
embeddings, twelve pre-norm transformer blocks, a final norm, and the
embedding matrix again as the output layer. This module is that forward pass
in numpy, reading the same `model.safetensors` the measurement used, and the
same byte-level BPE. **It is the same function, not an approximation of it**,
and that claim is a test, not a comment: `tests/test_m11_gpt2.py` pins
tokenisation and perplexity on fixed texts to values computed with
`transformers`. Measured on 2026-12-16 over 60 letters (36 attempts by
llama3.1:8b, 24 by the template composer) and three hand-made texts: token
ids identical on every one, perplexity within 1.4e-5 relative. The 26.01
floor therefore transfers without re-measurement.

## What it needs

Three files from the `gpt2` repository at the revision §8.11 used, in
`GPT2_DIR`:

    vocab.json  merges.txt  model.safetensors      (~550 MB, float32)

`python -m margin.generate.gpt2 fetch DIR` downloads them from the Hugging
Face hub at that pinned revision and refuses any file whose SHA-256 differs
from the one recorded here. The weights are read once per process, about
550 MB, and a letter scores in about half a second on one laptop CPU.

## The one approximation, stated

GPT-2's pre-tokeniser is written with Unicode classes (`\\p{L}`, `\\p{N}`) that
Python's `re` does not have. `[^\\W\\d_]` stands for a letter and `\\d` for a
number. They differ only for numeric characters outside `Nd` (`²`, `½`, Roman
numerals), which `re` files as letters; on such a character the token split
can differ from `transformers` by one boundary. No letter or human passage in
the comparison corpus contains one.
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import os
import re
import sys
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:  # pragma: no cover
    import numpy as np

#: Where the three files are looked for. An environment variable rather than a
#: setting for the reason `OLLAMA_URL` is one: it names a local resource.
GPT2_DIR_ENV: Final = "GPT2_DIR"

#: The `gpt2` revision §8.11's measurement loaded (the Hugging Face cache's
#: `refs/main` on the machine E2b ran on), and the files' digests at it.
REVISION: Final = "607a30d783dfa663caf39e06633721c8d4cfcd7e"
REPOSITORY: Final = "openai-community/gpt2"
FILES: Final[dict[str, str]] = {
    "vocab.json": "196139668be63f3b5d6574427317ae82f612a97c5d1cdaf36ed2256dbf636783",
    "merges.txt": "1ce1664773c50f3e0cc8842619a93edc4624525b728b188a9e0be33b7726adc5",
    "model.safetensors": "248dfc3911869ec493c76e65bf2fcf7f615828b0254c12b473182f0f81d3a707",
}

N_LAYER: Final = 12
N_HEAD: Final = 12
N_CTX: Final = 1024
LN_EPS: Final = 1e-5

_PRETOKENISE: Final = re.compile(
    r"""'s|'t|'re|'ve|'m|'ll|'d| ?[^\W\d_]+| ?\d+| ?(?:[^\s\w]|_)+|\s+(?!\S)|\s+"""
)


@functools.lru_cache(maxsize=1)
def _byte_alphabet() -> dict[int, str]:
    """GPT-2's reversible byte → printable-character map."""
    printable = (
        list(range(ord("!"), ord("~") + 1))
        + list(range(ord("¡"), ord("¬") + 1))
        + list(range(ord("®"), ord("ÿ") + 1))
    )
    chars = printable[:]
    n = 0
    for b in range(256):
        if b not in printable:
            printable.append(b)
            chars.append(256 + n)
            n += 1
    return dict(zip(printable, (chr(c) for c in chars), strict=True))


class Tokeniser:
    """GPT-2's byte-level BPE, from `vocab.json` and `merges.txt`."""

    def __init__(self, vocab: dict[str, int], merges: list[tuple[str, str]]) -> None:
        self.vocab = vocab
        self.ranks = {pair: i for i, pair in enumerate(merges)}
        self._alphabet = _byte_alphabet()
        self._cache: dict[str, list[str]] = {}

    @classmethod
    def from_dir(cls, directory: Path) -> Tokeniser:
        vocab = json.loads((directory / "vocab.json").read_text(encoding="utf-8"))
        lines = (directory / "merges.txt").read_text(encoding="utf-8").splitlines()
        merges = [
            (a, b)
            for line in lines
            if line and not line.startswith("#version")
            for a, b in [line.split(" ", 1)]
        ]
        return cls(vocab, merges)

    def _bpe(self, word: str) -> list[str]:
        cached = self._cache.get(word)
        if cached is not None:
            return cached
        parts = list(word)
        while len(parts) > 1:
            pairs = [(parts[i], parts[i + 1]) for i in range(len(parts) - 1)]
            best = min(pairs, key=lambda p: self.ranks.get(p, math.inf))
            if best not in self.ranks:
                break
            merged: list[str] = []
            i = 0
            while i < len(parts):
                if i < len(parts) - 1 and (parts[i], parts[i + 1]) == best:
                    merged.append(parts[i] + parts[i + 1])
                    i += 2
                else:
                    merged.append(parts[i])
                    i += 1
            parts = merged
        if len(self._cache) < 50_000:
            self._cache[word] = parts
        return parts

    def encode(self, text: str) -> list[int]:
        ids: list[int] = []
        for piece in _PRETOKENISE.findall(text):
            mapped = "".join(self._alphabet[b] for b in piece.encode("utf-8"))
            ids.extend(self.vocab[t] for t in self._bpe(mapped))
        return ids


def _load_safetensors(path: Path) -> dict[str, np.ndarray]:
    """Every tensor in a safetensors file, as read-only views of one buffer.

    The format is eight bytes of little-endian header length, a JSON header
    of `{name: {dtype, shape, data_offsets}}`, and the raw bytes. Only F32 is
    accepted, because that is what the pinned revision ships and a silent
    dtype conversion is a numerical change to a measured gate.

    The data block is read into memory rather than memory-mapped. The pinned
    file's header is 19 bytes past a 4-byte boundary, so mapped float32
    views are unaligned and every matmul takes numpy's slow path: measured
    at 1.2 s a letter mapped and 0.5 s read, for ~550 MB held once per
    process (`scorer()` is cached).
    """
    import numpy as np

    with path.open("rb") as fh:
        size = int.from_bytes(fh.read(8), "little")
        header = json.loads(fh.read(size))
    raw = np.fromfile(path, dtype=np.uint8, offset=8 + size)
    out: dict[str, np.ndarray] = {}
    for name, meta in header.items():
        if name == "__metadata__":
            continue
        if meta.get("dtype") != "F32":
            raise RuntimeError(f"{path.name}: {name} is {meta.get('dtype')}, expected F32")
        start, end = meta["data_offsets"]
        tensor = raw[start:end].view(np.float32).reshape(meta["shape"])
        tensor.flags.writeable = False
        out[name.removeprefix("transformer.")] = tensor
    return out


class NumpyGptTwo:
    """GPT-2 small's forward pass, and perplexity over a text.

    `name` is `gpt2` because it is that model: `gate_result.detail.provider`
    records the scorer a verdict was measured with, and the floor it is
    compared to was measured for this one.
    """

    name = "gpt2"

    def __init__(self, directory: str | os.PathLike[str] | None = None) -> None:
        try:
            import numpy  # noqa: F401
        except ImportError as exc:  # pragma: no cover - numpy is a dependency
            raise RuntimeError("PERPLEXITY_PROVIDER=gpt2 needs numpy") from exc
        found = _resolve_dir(directory)
        if found is None:
            raise RuntimeError(
                f"PERPLEXITY_PROVIDER=gpt2 needs GPT-2's weights in {GPT2_DIR_ENV}. "
                "Run `python -m margin.generate.gpt2 fetch DIR` and set "
                f"{GPT2_DIR_ENV}=DIR, or leave PERPLEXITY_PROVIDER empty and G8 "
                "abstains."
            )
        self.directory = found
        self.tokeniser = Tokeniser.from_dir(found)
        self.w = _load_safetensors(found / "model.safetensors")

    # ── the network ──────────────────────────────────────────────────

    @staticmethod
    def _norm(x: np.ndarray, g: np.ndarray, b: np.ndarray) -> np.ndarray:
        import numpy as np

        mean = x.mean(-1, keepdims=True)
        var = ((x - mean) ** 2).mean(-1, keepdims=True)
        return np.asarray((x - mean) / np.sqrt(var + LN_EPS) * g + b, dtype=np.float32)

    @staticmethod
    def _gelu(x: np.ndarray) -> np.ndarray:
        import numpy as np

        # GPT-2's tanh approximation ("gelu_new"), as the checkpoint was trained.
        return np.asarray(
            0.5 * x * (1.0 + np.tanh(math.sqrt(2.0 / math.pi) * (x + 0.044715 * x**3))),
            dtype=np.float32,
        )

    def logits(self, ids: list[int]) -> np.ndarray:
        import numpy as np

        w = self.w
        n = len(ids)
        x = w["wte.weight"][ids] + w["wpe.weight"][:n]
        mask = np.triu(np.full((n, n), -1e10, dtype=np.float32), k=1)
        head = x.shape[-1] // N_HEAD
        for layer in range(N_LAYER):
            p = f"h.{layer}."
            a = self._norm(x, w[p + "ln_1.weight"], w[p + "ln_1.bias"])
            qkv = a @ w[p + "attn.c_attn.weight"] + w[p + "attn.c_attn.bias"]
            q, k, v = (
                t.reshape(n, N_HEAD, head).transpose(1, 0, 2) for t in np.split(qkv, 3, axis=-1)
            )
            scores = q @ k.transpose(0, 2, 1) / math.sqrt(head) + mask
            scores = scores - scores.max(-1, keepdims=True)
            weights = np.exp(scores)
            weights /= weights.sum(-1, keepdims=True)
            attended = (weights @ v).transpose(1, 0, 2).reshape(n, -1)
            x = x + attended @ w[p + "attn.c_proj.weight"] + w[p + "attn.c_proj.bias"]
            m = self._norm(x, w[p + "ln_2.weight"], w[p + "ln_2.bias"])
            h = self._gelu(m @ w[p + "mlp.c_fc.weight"] + w[p + "mlp.c_fc.bias"])
            x = x + h @ w[p + "mlp.c_proj.weight"] + w[p + "mlp.c_proj.bias"]
        x = self._norm(x, w["ln_f.weight"], w["ln_f.bias"])
        return np.asarray(x @ w["wte.weight"].T, dtype=np.float32)

    def perplexity(self, text: str) -> float:
        """exp(mean next-token loss), exactly as `transformers` computes it with
        `labels=input_ids`: no BOS is prepended, so the first token is context
        and the loss is over the rest."""
        import numpy as np

        ids = self.tokeniser.encode(text)[:N_CTX]
        if len(ids) < 2:
            return float("inf")
        logits = self.logits(ids)[:-1].astype(np.float64)
        targets = np.asarray(ids[1:])
        peak = logits.max(-1, keepdims=True)
        log_z = np.log(np.exp(logits - peak).sum(-1)) + peak[:, 0]
        nll = log_z - logits[np.arange(len(targets)), targets]
        return float(np.exp(nll.mean()))


def _resolve_dir(directory: str | os.PathLike[str] | None) -> Path | None:
    """The first directory holding all three files: the argument, `GPT2_DIR`,
    then the Hugging Face cache's snapshot of the pinned revision."""
    candidates: list[Path] = []
    if directory:
        candidates.append(Path(directory))
    env = os.environ.get(GPT2_DIR_ENV, "").strip()
    if env:
        candidates.append(Path(env))
    hub = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
    candidates.append(hub / "models--gpt2" / "snapshots" / REVISION)
    for c in candidates:
        if all((c / f).is_file() for f in FILES):
            return c
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(dest: str | os.PathLike[str]) -> Path:
    """Download the three files at `REVISION` into `dest`, verifying each.

    A file already present with the right digest is kept. A download whose
    digest differs is deleted and refused: a scorer built from different
    weights is a different statistic wearing G8's measured threshold.
    """
    target = Path(dest)
    target.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        path = target / name
        if path.is_file() and _sha256(path) == expected:
            continue
        url = f"https://huggingface.co/{REPOSITORY}/resolve/{REVISION}/{name}"
        partial = path.with_suffix(path.suffix + ".part")
        with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as out:  # noqa: S310
            for chunk in iter(lambda: response.read(1 << 20), b""):
                out.write(chunk)
        got = _sha256(partial)
        if got != expected:
            partial.unlink(missing_ok=True)
            raise RuntimeError(f"{name}: sha256 {got} is not the pinned {expected}")
        partial.replace(path)
    return target


def verify(directory: str | os.PathLike[str]) -> dict[str, Any]:
    """Each file's digest against the pinned one."""
    root = Path(directory)
    return {name: (root / name).is_file() and _sha256(root / name) == h for name, h in FILES.items()}


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "fetch":
        print(fetch(argv[1]))
        return 0
    if len(argv) == 2 and argv[0] == "verify":
        result = verify(argv[1])
        print(json.dumps(result))
        return 0 if all(result.values()) else 1
    print("usage: python -m margin.generate.gpt2 fetch|verify DIR", file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
