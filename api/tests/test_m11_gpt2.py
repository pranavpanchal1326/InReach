"""M11 — G8's numpy scorer is GPT-2 small, not something shaped like it.

`margin.generate.gpt2` exists so G8 can run in an image without torch. The
claim it makes is strong: the same tokens and the same perplexity as the torch
path §8.11 measured the 26.01 floor with, so the floor transfers unchanged. A
weaker claim would need its own measurement, so these tests hold it to that.

Two kinds of test, and the split is deliberate:

- **Without the weights** (CI): the parts that can be wrong on their own. BPE
  merges by rank, the byte alphabet is reversible, the safetensors reader
  refuses a dtype it would silently convert, `fetch` refuses a file whose
  digest differs, and the forward pass is causal with a loss equal to the
  textbook definition on a tiny random network.
- **With the weights** (any machine with the pinned checkpoint): token ids and
  perplexity on fixed texts, against values computed with `transformers` at
  revision 607a30d. One text is adversarial on purpose: double spaces, a tab,
  accents, CJK, an emoji, underscores, a number with separators, contractions.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
from pathlib import Path

import numpy as np
import pytest

from margin.generate import gates
from margin.generate import gpt2 as g2

pytestmark = pytest.mark.no_db


# ── tokeniser ─────────────────────────────────────────────────────────


def test_the_byte_alphabet_is_a_bijection_onto_printable_characters() -> None:
    alphabet = g2._byte_alphabet()
    assert sorted(alphabet) == list(range(256))
    assert len(set(alphabet.values())) == 256
    assert all(c.isprintable() and not c.isspace() for c in alphabet.values())
    assert alphabet[ord(" ")] == "Ġ", "GPT-2 spells a leading space as Ġ"


def test_bpe_merges_by_rank_not_by_position() -> None:
    """`l o w` with merges [(o, w), (l, o)]: rank 0 wins although (l, o)
    comes first in the word, so the result is `l` + `ow`, not `lo` + `w`."""
    vocab = {"l": 0, "o": 1, "w": 2, "ow": 3, "lo": 4, "Ġ": 5, "Ġl": 6}
    tok = g2.Tokeniser(vocab, [("o", "w"), ("l", "o")])
    assert tok.encode("low") == [0, 3]
    assert tok.encode("lo") == [4]


def test_non_ascii_text_is_encoded_through_its_utf8_bytes() -> None:
    alphabet = g2._byte_alphabet()
    chars = [alphabet[b] for b in "é".encode()]
    tok = g2.Tokeniser({chars[0]: 0, chars[1]: 1}, [])
    assert tok.encode("é") == [0, 1]


# ── safetensors ───────────────────────────────────────────────────────


def _safetensors(path: Path, tensors: dict[str, np.ndarray], *, dtype: str = "F32") -> None:
    header: dict[str, object] = {"__metadata__": {"format": "pt"}}
    blobs, offset = [], 0
    for name, array in tensors.items():
        raw = np.ascontiguousarray(array, dtype=np.float32).tobytes()
        header[name] = {
            "dtype": dtype,
            "shape": list(array.shape),
            "data_offsets": [offset, offset + len(raw)],
        }
        blobs.append(raw)
        offset += len(raw)
    encoded = json.dumps(header).encode()
    encoded += b" " * ((3 - len(encoded)) % 4)  # an odd offset, as the real file has
    path.write_bytes(len(encoded).to_bytes(8, "little") + encoded + b"".join(blobs))


def test_safetensors_tensors_come_back_aligned_exact_and_read_only(tmp_path: Path) -> None:
    a = np.arange(6, dtype=np.float32).reshape(2, 3)
    b = np.linspace(-1, 1, 4, dtype=np.float32)
    _safetensors(tmp_path / "m.safetensors", {"transformer.a": a, "b": b})
    out = g2._load_safetensors(tmp_path / "m.safetensors")
    assert set(out) == {"a", "b"}, "the `transformer.` prefix is dropped"
    np.testing.assert_array_equal(out["a"], a)
    np.testing.assert_array_equal(out["b"], b)
    assert out["a"].flags.aligned, "unaligned views halve the speed of every matmul"
    assert not out["a"].flags.writeable


def test_a_dtype_other_than_f32_is_refused_not_converted(tmp_path: Path) -> None:
    _safetensors(tmp_path / "m.safetensors", {"a": np.zeros(2)}, dtype="F16")
    with pytest.raises(RuntimeError, match="expected F32"):
        g2._load_safetensors(tmp_path / "m.safetensors")


# ── the network, on a tiny random GPT-2 ───────────────────────────────

D, VOCAB, POSITIONS = 24, 11, 16


def _tiny() -> g2.NumpyGptTwo:
    rng = np.random.default_rng(7)

    def r(*shape: int) -> np.ndarray:
        return (rng.standard_normal(shape) * 0.2).astype(np.float32)

    w = {"wte.weight": r(VOCAB, D), "wpe.weight": r(POSITIONS, D)}
    for i in range(g2.N_LAYER):
        p = f"h.{i}."
        w |= {
            p + "ln_1.weight": 1 + r(D), p + "ln_1.bias": r(D),
            p + "attn.c_attn.weight": r(D, 3 * D), p + "attn.c_attn.bias": r(3 * D),
            p + "attn.c_proj.weight": r(D, D), p + "attn.c_proj.bias": r(D),
            p + "ln_2.weight": 1 + r(D), p + "ln_2.bias": r(D),
            p + "mlp.c_fc.weight": r(D, 4 * D), p + "mlp.c_fc.bias": r(4 * D),
            p + "mlp.c_proj.weight": r(4 * D, D), p + "mlp.c_proj.bias": r(D),
        }  # fmt: skip
    w |= {"ln_f.weight": 1 + r(D), "ln_f.bias": r(D)}
    model = g2.NumpyGptTwo.__new__(g2.NumpyGptTwo)
    model.w = w
    model.tokeniser = g2.Tokeniser({str(i): i for i in range(VOCAB)}, [])
    return model


def test_the_forward_pass_is_causal() -> None:
    """A position's logits must not see a later token, or the loss is cheating."""
    model = _tiny()
    a = model.logits([1, 2, 3, 4, 5])
    b = model.logits([1, 2, 3, 9, 0])
    np.testing.assert_allclose(a[:3], b[:3], rtol=1e-5, atol=1e-6)
    assert not np.allclose(a[3:], b[3:])


def test_perplexity_is_exp_of_the_mean_next_token_loss() -> None:
    """Recomputed the slow way, one position at a time, with no shared code."""
    model = _tiny()
    ids = [3, 1, 4, 1, 5, 9, 2, 6]
    logits = model.logits(ids).astype(np.float64)
    losses = []
    for t in range(len(ids) - 1):
        row = logits[t]
        losses.append(math.log(sum(math.exp(v) for v in row)) - row[ids[t + 1]])
    expected = math.exp(sum(losses) / len(losses))
    text = "".join(str(i) for i in ids)
    assert model.perplexity(text) == pytest.approx(expected, rel=1e-9)


def test_a_text_of_one_token_has_no_perplexity() -> None:
    assert _tiny().perplexity("3") == math.inf


# ── configuration and fetching ────────────────────────────────────────


def test_missing_weights_name_the_setting_and_the_fetch_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(g2.GPT2_DIR_ENV, str(tmp_path))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    with pytest.raises(RuntimeError, match=r"GPT2_DIR.*margin\.generate\.gpt2 fetch"):
        g2.NumpyGptTwo()


def test_fetch_refuses_a_file_whose_digest_is_not_the_pinned_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = b"the real merges"
    monkeypatch.setattr(g2, "FILES", {"merges.txt": hashlib.sha256(good).hexdigest()})
    monkeypatch.setattr(g2.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(b"tampered"))
    with pytest.raises(RuntimeError, match="is not the pinned"):
        g2.fetch(tmp_path)
    assert list(tmp_path.iterdir()) == [], "a refused download leaves nothing behind"

    monkeypatch.setattr(g2.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(good))
    g2.fetch(tmp_path)
    assert (tmp_path / "merges.txt").read_bytes() == good
    assert g2.verify(tmp_path) == {"merges.txt": True}


def test_fetch_asks_for_the_pinned_revision_and_skips_a_verified_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = b"vocab"
    monkeypatch.setattr(g2, "FILES", {"vocab.json": hashlib.sha256(body).hexdigest()})
    asked: list[str] = []

    def opener(url: str, timeout: float) -> io.BytesIO:
        asked.append(url)
        return io.BytesIO(body)

    monkeypatch.setattr(g2.urllib.request, "urlopen", opener)
    g2.fetch(tmp_path)
    g2.fetch(tmp_path)
    assert asked == [f"https://huggingface.co/{g2.REPOSITORY}/resolve/{g2.REVISION}/vocab.json"]


def test_gpt2_is_the_numpy_scorer_and_the_torch_path_stays_available() -> None:
    assert set(gates.PERPLEXITY_PROVIDERS) == {"gpt2", "gpt2-torch"}
    assert gates.PERPLEXITY_PROVIDERS["gpt2-torch"] is gates.GptTwoScorer


# ── against transformers, with the pinned checkpoint ──────────────────

#: (text, token ids, perplexity) from `transformers` with `gpt2` at revision
#: 607a30d783dfa663caf39e06633721c8d4cfcd7e, `labels=input_ids`.
REFERENCE = [
    (
        "Hi Meera,\n\nI saw Paylark is hiring a backend engineer for ledger-sync. I built a "
        "reconciliation service that handles 40k events a day.\n\nCould I walk you through "
        "it on a call?\n\nRohan",
        [17250, 2185, 8607, 11, 198, 198, 40, 2497, 7119, 75, 668, 318, 12965, 257, 30203,
         11949, 329, 37208, 12, 27261, 13, 314, 3170, 257, 27515, 2139, 326, 17105, 2319, 74,
         2995, 257, 1110, 13, 198, 198, 23722, 314, 2513, 345, 832, 340, 319, 257, 869, 30,
         198, 198, 49, 22436],
        101.79796600341797,
    ),
    (
        "I'd  like\n\n  to\ttalk!!  ...  café naïve 東京 🚀 _under_score_ 12,345.67% it's 2026's",
        [40, 1549, 220, 588, 628, 220, 284, 197, 16620, 3228, 220, 2644, 220, 40304, 41492,
         10545, 251, 109, 12859, 105, 12520, 248, 222, 4808, 4625, 62, 26675, 62, 1105, 11,
         27712, 13, 3134, 4, 340, 338, 1160, 2075, 338],
        2376.697265625,
    ),
    ("Hello world", [15496, 995], 6640.1318359375),
]  # fmt: skip

weights = pytest.mark.skipif(
    g2._resolve_dir(None) is None,
    reason="GPT-2's weights are not on this machine (python -m margin.generate.gpt2 fetch DIR)",
)


@pytest.fixture(scope="module")
def real() -> g2.NumpyGptTwo:
    return g2.NumpyGptTwo()


@weights
@pytest.mark.parametrize(("text", "ids", "_"), REFERENCE)
def test_tokens_are_the_ones_transformers_produces(
    real: g2.NumpyGptTwo, text: str, ids: list[int], _: float
) -> None:
    assert real.tokeniser.encode(text) == ids


@weights
@pytest.mark.parametrize(("text", "_", "perplexity"), REFERENCE)
def test_perplexity_is_the_one_transformers_produces(
    real: g2.NumpyGptTwo, text: str, _: list[int], perplexity: float
) -> None:
    assert real.perplexity(text) == pytest.approx(perplexity, rel=1e-4)


@weights
def test_the_pinned_files_are_the_ones_on_disk(real: g2.NumpyGptTwo) -> None:
    assert all(g2.verify(real.directory).values())
