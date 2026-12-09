"""Draw the README's diagrams, in both themes, from one description.

    python docs/assets/readme/make_diagrams.py

Writes <name>-light.svg and <name>-dark.svg beside this file. The colours are
the shipped tokens from web/src/tokens/tokens.css, so a diagram sits next to a
CI screenshot without looking like it came from another product. Hand-written
SVG rather than a charting library: no dependency, and every label is text a
reader can select and a diff can show.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent

THEMES = {
    "dark": dict(
        bg="#08090A", surface="#0F1011", surface2="#141516", elevated="#191A1B",
        border="#26282B", border2="#34373B",
        t1="#F7F8F8", t2="#8A8F98", t3="#7E838D",
        accent="#5E8BFF", accent_wash="#5E8BFF1F", accent_ink="#FFFFFF",
        ok="#3FB950", warn="#D29922", danger="#F2555A",
        ok_wash="#3FB95021", warn_wash="#D2992224", danger_wash="#F2555A21",
    ),
    "light": dict(
        bg="#FFFFFF", surface="#FCFCFC", surface2="#F7F7F8", elevated="#FFFFFF",
        border="#E4E5E7", border2="#D2D4D8",
        t1="#0B0C0D", t2="#5C6168", t3="#6B7178",
        accent="#2D62E8", accent_wash="#2D62E81A", accent_ink="#FFFFFF",
        ok="#1A7F37", warn="#9A6700", danger="#CF222E",
        ok_wash="#1A7F371A", warn_wash="#9A67001F", danger_wash="#CF222E1A",
    ),
}

SANS = "'Schibsted Grotesk', -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
SERIF = "Newsreader, 'Iowan Old Style', 'Palatino Linotype', Georgia, 'Times New Roman', serif"
MONO = "'Commit Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"


# --------------------------------------------------------------------------- primitives

def t(x, y, s, *, size=14, fill="t1", font="sans", weight=400, anchor="start",
      italic=False, ls=None, c=None):
    fam = {"sans": SANS, "serif": SERIF, "mono": MONO}[font]
    style = ' font-style="italic"' if italic else ""
    spacing = f' letter-spacing="{ls}"' if ls is not None else ""
    return (f'<text x="{x}" y="{y}" font-family="{escape(fam)}" font-size="{size}" '
            f'font-weight="{weight}" fill="{c[fill]}" '
            f'text-anchor="{anchor}"{style}{spacing}>{escape(s)}</text>')


def rect(x, y, w, h, *, fill="none", stroke="none", r=8, sw=1, dash=None):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{d}/>')


def line(x1, y1, x2, y2, stroke, sw=1, dash=None):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{stroke}" '
            f'stroke-width="{sw}" stroke-linecap="round"{d}/>')


def path(d, stroke, sw=1.5, fill="none", dash=None, marker=None):
    ds = f' stroke-dasharray="{dash}"' if dash else ""
    m = f' marker-end="url(#{marker})"' if marker else ""
    return (f'<path d="{d}" stroke="{stroke}" stroke-width="{sw}" fill="{fill}" '
            f'stroke-linecap="round" stroke-linejoin="round"{ds}{m}/>')


def dot(x, y, r, fill):
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}"/>'


def arrowheads(c):
    out = []
    for name, col in (("a-t3", c["t3"]), ("a-accent", c["accent"])):
        out.append(
            f'<marker id="{name}" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" '
            f'markerHeight="7" orient="auto-start-reverse"><path d="M1,1 L9,5 L1,9" '
            f'fill="none" stroke="{col}" stroke-width="1.6" stroke-linecap="round" '
            f'stroke-linejoin="round"/></marker>')
    return "<defs>" + "".join(out) + "</defs>"


def pill(x, y, label, c, *, fg="t2", bg="surface2", stroke="border", size=12, pad=10, h=24):
    # Monospace, so the width is exact rather than guessed.
    w = round(len(label) * size * 0.61 + pad * 2)
    return (rect(x, y, w, h, fill=c[bg], stroke=c[stroke], r=h / 2)
            + t(x + w / 2, y + h / 2 + size * 0.35, label, size=size, fill=fg, font="mono",
                anchor="middle", c=c)), w


def frame(w, h, c, body, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)}">'
            f'<title>{escape(title)}</title>{arrowheads(c)}'
            + rect(0.5, 0.5, w - 1, h - 1, fill=c["bg"], stroke=c["border"], r=14)
            + body + "</svg>\n")


def eyebrow(x, y, s, c):
    return t(x, y, s.upper(), size=12, fill="t3", font="mono", ls=1.6, c=c)


def heading(s, c, sub=None):
    out = [eyebrow(56, 58, s[0], c), t(56, 92, s[1], size=24, font="serif", c=c)]
    if sub:
        out.append(t(56, 120, sub, size=14, fill="t2", c=c))
    return out


# --------------------------------------------------------------------------- 1 · hero

def hero(c):
    W, H = 1280, 620
    b = []

    # Left: the claim.
    x0 = 72
    b.append(eyebrow(x0, 100, "cold outreach · indian startup founders", c))
    b.append(rect(x0, 128, 52, 52, fill=c["accent"], r=11))
    b.append(t(x0 + 26, 165, "I", size=30, fill="accent_ink", weight=700, anchor="middle", c=c))
    b.append(t(x0 + 72, 168, "InReach", size=50, weight=700, ls=-1.2, c=c))

    b.append(t(x0, 252, "A cold email that can prove", size=36, font="serif", c=c))
    b.append(t(x0, 298, "every sentence it writes.", size=36, font="serif", italic=True, c=c))

    for i, s in enumerate((
        "Every claim is bound to a stored fact, every fact to",
        "a source URL and the span it came from — and what",
        "cannot be bound is not written.",
    )):
        b.append(t(x0, 352 + i * 27, s, size=17, fill="t2", c=c))

    px = x0
    for label in ("8 gates · refuse, never rewrite", "append-only ledger", "SEND_ENABLED=false"):
        g, w = pill(px, 456, label, c, size=12)
        b.append(g)
        px += w + 10
    b.append(t(x0, 528, "FastAPI · Postgres 16 + pgvector · React 19 · one POST /tick",
               size=13, fill="t3", font="mono", c=c))

    # Right: a letter on the desk, with its receipts.
    cx, cy, cw, ch = 664, 64, 548, 496
    b.append(rect(cx, cy, cw, ch, fill=c["surface"], stroke=c["border"], r=12))
    b.append(f'<circle cx="{cx + 37}" cy="{cy + 37}" r="17" fill="{c["surface2"]}" stroke="{c["border"]}"/>')
    b.append(t(cx + 37, cy + 41.5, "AR", size=12, fill="t2", weight=600, anchor="middle", c=c))
    b.append(t(cx + 66, cy + 34, "Aditi Rao", size=15, weight=600, c=c))
    b.append(t(cx + 66, cy + 52, "CTO & co-founder · Jodo", size=12.5, fill="t3", c=c))
    g, w = pill(0, 0, "review", c, size=11.5, h=22)
    b.append(f'<g transform="translate({cx + cw - 22 - w},{cy + 25})">{g}</g>')
    b.append(line(cx, cy + 76, cx + cw, cy + 76, c["border"]))

    # The draft, in the serif it is reviewed in. Each claim is underlined in the
    # accent and footnoted with the evidence row it is bound to.
    lx = cx + 50
    b.append(rect(cx + 14, cy + 96, cw - 28, 70, fill=c["accent_wash"], r=6))
    b.append(rect(cx + 14, cy + 96, 3, 70, fill=c["accent"], r=1.5))
    ys = [cy + 122, cy + 152, cy + 196, cy + 226, cy + 270]
    lines = [
        ("1", [("Hi Aditi — saw you ", False), ("moved billing off", True)]),
        ("", [("Stripe to Razorpay in March.", True), ("1", "fn")]),
        ("2", [("You are ", False), ("hiring a backend engineer", True), ("2", "fn"), (" —", False)]),
        ("", [("I write Go and Postgres.", False)]),
        ("3", [("Worth fifteen minutes this week?", False)]),
    ]
    for (n, parts), y in zip(lines, ys):
        if n:
            b.append(t(cx + 34, y, n, size=11, fill="t3", font="mono", anchor="middle", c=c))
        spans, drop = [], ""
        for s, kind in parts:
            if kind == "fn":
                spans.append(f'<tspan fill="{c["accent"]}" font-family="{escape(MONO)}" '
                             f'font-size="12" font-weight="700" dy="-8"> {s}</tspan>')
                drop = ' dy="8"'
                continue
            if kind:
                spans.append(f'<tspan{drop} text-decoration="underline" '
                             f'style="text-decoration-color:{c["accent"]};text-underline-offset:5px">'
                             f'{escape(s)}</tspan>')
            else:
                spans.append(f"<tspan{drop}>{escape(s)}</tspan>")
            drop = ""
        b.append(f'<text x="{lx}" y="{y}" font-family="{escape(SERIF)}" font-size="19" '
                 f'fill="{c["t1"]}" xml:space="preserve">{"".join(spans)}</text>')

    # Evidence.
    ey = cy + 300
    b.append(line(cx, ey, cx + cw, ey, c["border"]))
    b.append(t(cx + 22, ey + 28, "Evidence", size=13, weight=600, c=c))
    b.append(t(cx + cw - 22, ey + 28, "2 of 3 facts used", size=12, fill="t3", font="mono",
               anchor="end", c=c))
    ev = [
        ("1", "Moved billing from Stripe to Razorpay", "changelog · 2026-03-09 · 1d old"),
        ("2", "Hiring a backend engineer, posted 6d ago", "careers · 2026-03-04 · 6d old"),
    ]
    for i, (n, head, meta) in enumerate(ev):
        y = ey + 56 + i * 46
        b.append(t(cx + 30, y, n, size=12, fill="accent", font="mono", weight=700, c=c))
        b.append(t(cx + 48, y, head, size=13.5, c=c))
        b.append(t(cx + 48, y + 19, meta, size=11.5, fill="t3", font="mono", c=c))

    # The gate strip.
    gy = cy + ch - 30
    b.append(line(cx, gy - 26, cx + cw, gy - 26, c["border"]))
    b.append(t(cx + 22, gy + 4.5, "Checks", size=13, weight=600, c=c))
    gx = cx + 96
    for code, col in (("G1", "ok"), ("G2", "ok"), ("G3", "t3"), ("G4", "t3"), ("G5", "ok"),
                      ("G6", "ok"), ("G7", "ok"), ("G8", "warn")):
        b.append(rect(gx, gy - 11, 47, 22, fill=c["surface2"], stroke=c["border"], r=5))
        b.append(dot(gx + 12, gy, 3.5, c[col]))
        b.append(t(gx + 20, gy + 4, code, size=11.5, fill="t2", font="mono", c=c))
        gx += 53

    b.append(t(cx + cw, H - 30, "fixture data — the letter the review screen is tested with",
               size=11.5, fill="t3", font="mono", anchor="end", c=c))
    return frame(W, H, c, "".join(b), "InReach — a cold email that can prove every sentence it writes")


# --------------------------------------------------------------------------- 2 · anatomy

def anatomy(c):
    W, H = 1280, 560
    b = heading(("the anatomy of one sentence",
                 "A sentence is written only if something it can point to exists."), c)

    # Column 1: the sentence and its claim span.
    x, y, w, h = 56, 128, 340, 300
    b.append(rect(x, y, w, h, fill=c["surface"], stroke=c["border"], r=10))
    b.append(t(x + 20, y + 32, "draft_sentence", size=12.5, fill="t3", font="mono", c=c))
    b.append(t(x + w - 20, y + 32, "ordinal 1", size=12, fill="t3", font="mono", anchor="end", c=c))
    b.append(rect(x + 12, y + 96, w - 24, 72, fill=c["accent_wash"], r=6))
    for i, s in enumerate(("Hi Aditi — saw you", "moved billing off Stripe", "to Razorpay in March.")):
        b.append(t(x + 20, y + 84 + i * 34, s, size=21, font="serif", c=c))
    b.append(t(x + 20, y + 214, "draft_binding", size=12.5, fill="t3", font="mono", c=c))
    for i, (k, v) in enumerate((("span_start", "19"), ("span_end", "64"), ("fact_id", "9f3c…a41e"))):
        yy = y + 240 + i * 20
        b.append(t(x + 20, yy, k, size=12.5, fill="t2", font="mono", c=c))
        b.append(t(x + 130, yy, v, size=12.5, fill="accent" if k == "fact_id" else "t1",
                   font="mono", c=c))

    def link(xa, label, col, marker):
        b.append(path(f"M{xa + 8},{y + 150} L{xa + 62},{y + 150}", c[col], marker=marker))
        b.append(t(xa + 35, y + 138, label, size=11.5, fill="t3", font="mono", anchor="middle", c=c))

    link(x + w, "binds", "accent", "a-accent")

    # Column 2: the ledger row.
    x2, w2 = 470, 430
    b.append(rect(x2, y, w2, h, fill=c["surface"], stroke=c["border"], r=10))
    b.append(t(x2 + 20, y + 32, "fact", size=12.5, fill="t3", font="mono", c=c))
    g, pw = pill(0, 0, "append-only", c, size=11.5, h=22, fg="ok", bg="ok_wash", stroke="ok_wash")
    b.append(f'<g transform="translate({x2 + w2 - 20 - pw},{y + 16})">{g}</g>')
    fields = [
        ("fact_id", "sha256(predicate|subject|object|source)", "accent"),
        ("subject_id", "company · Jodo", "t1"),
        ("predicate", "changed_billing_provider", "t1"),
        ("object_json", '{"from": "Stripe", "to": "Razorpay"}', "t1"),
        ("valid_from", "2026-03-09", "t1"),
        ("source_id", "→ changelog, fetched politely", "t1"),
        ("evidence_span", "“…moved billing from Stripe to…”", "t1"),
        ("evidence_hash", "sha256 of that span", "t1"),
        ("retracted_at", "null — the only column ever set", "warn"),
    ]
    for i, (k, v, col) in enumerate(fields):
        yy = y + 66 + i * 26
        if i % 2 == 0:
            b.append(rect(x2 + 10, yy - 17, w2 - 20, 25, fill=c["surface2"], r=4))
        b.append(t(x2 + 20, yy, k, size=12.5, fill="t2", font="mono", c=c))
        b.append(t(x2 + 140, yy, v, size=12.5, fill=col, font="mono", c=c))

    link(x2 + w2, "is read by", "t3", "a-t3")

    # Column 3: what reads it, and what happens without it.
    x3, w3 = 974, 250
    for i, (head, l1, l2) in enumerate((
        ("G5 · fact currency", "re-read from the ledger", "at approve time"),
        ("G6 · entailment", "does the fact support", "the sentence?"),
        ("G7 · swap test", "would this read the same", "to anyone else?"),
    )):
        yy = y + i * 82
        b.append(rect(x3, yy, w3, 70, fill=c["surface"], stroke=c["border"], r=10))
        b.append(dot(x3 + 20, yy + 25, 4, c["ok"]))
        b.append(t(x3 + 34, yy + 30, head, size=14, weight=600, c=c))
        b.append(t(x3 + 34, yy + 50, l1, size=12.5, fill="t2", c=c))
        b.append(t(x3 + 34, yy + 65, l2, size=12.5, fill="t2", c=c))
    yy = y + 246
    b.append(rect(x3, yy, w3, 54, fill=c["danger_wash"], stroke=c["danger_wash"], r=10))
    b.append(t(x3 + 18, yy + 23, "no binding", size=14, weight=600, fill="danger", c=c))
    b.append(t(x3 + 18, yy + 42, "→ the sentence is not written", size=12.5, fill="t2", c=c))

    fy = 470
    b.append(line(56, fy, W - 56, fy, c["border"]))
    b.append(t(56, fy + 36, "·  fact_id is a content hash, so the same fact re-ingested is the same row",
               size=13, fill="t3", font="mono", c=c))
    b.append(t(56, fy + 60, "·  an entity merge is resolved at read time — no fact is ever re-pointed, so a split is free",
               size=13, fill="t3", font="mono", c=c))
    return frame(W, H, c, "".join(b),
                 "The anatomy of one sentence: draft_sentence, draft_binding, fact, and the gates that read it")


# --------------------------------------------------------------------------- 3 · pipeline

def pipeline(c):
    W, H = 1280, 520
    b = heading(("what happens to one founder", "Six stages. None of them calls the next."), c)

    stages = [
        ("Ingest", ["DPIIT · YC · MCA", "company RSS"], ["company", "fact"]),
        ("Resolve", ["entity resolution,", "email waterfall"], ["er_decision", "email_candidate"]),
        ("Rank", ["your profile; hybrid", "retrieval, rerank, MMR"], ["candidate_score"]),
        ("Generate", ["compose from facts,", "then gates G1–G8"], ["draft", "gate_result"]),
        ("Review", ["a person approves,", "holds or regenerates"], ["outbox"]),
        ("Send · reply", ["window, warmup, cap;", "replies classified"], ["message", "thread"]),
    ]
    n, gap, top, bh = len(stages), 22, 132, 196
    bw = (W - 112 - gap * (n - 1)) / n
    for i, (name, desc, tables) in enumerate(stages):
        x = 56 + i * (bw + gap)
        human = name == "Review"
        b.append(rect(x, top, bw, bh, fill=c["accent_wash"] if human else c["surface"],
                      stroke=c["accent"] if human else c["border"], r=10))
        b.append(f'<circle cx="{x + 30}" cy="{top + 30}" r="13" '
                 f'fill="{c["accent"] if human else c["surface2"]}" '
                 f'stroke="{c["accent"] if human else c["border2"]}"/>')
        b.append(t(x + 30, top + 34.5, str(i + 1), size=12.5, weight=700, anchor="middle",
                   fill="accent_ink" if human else "t2", font="mono", c=c))
        b.append(t(x + 52, top + 35.5, name, size=16.5, weight=600, c=c))
        for j, d in enumerate(desc):
            b.append(t(x + 18, top + 74 + j * 20, d, size=13, fill="t2", c=c))
        b.append(line(x + 18, top + 120, x + bw - 18, top + 120, c["border2"], dash="2 4"))
        b.append(t(x + 18, top + 143, "WRITES", size=10.5, fill="t3", font="mono", ls=1.4, c=c))
        for j, tb in enumerate(tables):
            b.append(t(x + 18, top + 164 + j * 18, tb, size=12.5,
                       fill="t1" if human else "accent", font="mono", c=c))
        if i < n - 1:
            ax = x + bw + 3
            b.append(path(f"M{ax},{top + bh / 2} L{ax + gap - 6},{top + bh / 2}", c["t3"], marker="a-t3"))

    # The reply loop, back to the ledger.
    x_last = 56 + (n - 1) * (bw + gap) + bw / 2
    x_first = 56 + bw / 2
    ly, ry = top + bh, top + bh + 56
    b.append(path(f"M{x_last},{ly + 4} L{x_last},{ry - 14} Q{x_last},{ry} {x_last - 14},{ry} "
                  f"L{x_first + 14},{ry} Q{x_first},{ry} {x_first},{ry - 14} L{x_first},{ly + 10}",
                  c["accent"], dash="5 5", marker="a-accent"))
    label = "a referral in a reply becomes facts, then a new warranted draft"
    lw = len(label) * 13 * 0.56 + 28
    b.append(rect(W / 2 - lw / 2, ry - 13, lw, 26, fill=c["bg"], r=4))
    b.append(t(W / 2, ry + 4.5, label, size=13, fill="accent", font="mono", anchor="middle", c=c))

    # The queue underneath every stage.
    qy = 424
    b.append(rect(56, qy, W - 112, 64, fill=c["surface2"], stroke=c["border"], r=10))
    b.append(t(80, qy + 28, "work_item", size=14, weight=700, font="mono", c=c))
    b.append(t(80, qy + 49, "FOR UPDATE SKIP LOCKED · lease · attempts · budget", size=12.5,
               fill="t3", font="mono", c=c))
    b.append(t(W - 80, qy + 28, "every stage writes rows; nothing is held in memory between stages",
               size=13, fill="t2", anchor="end", c=c))
    b.append(t(W - 80, qy + 49, "one scheduled POST /tick claims them, and returns inside its budget",
               size=13, fill="t2", anchor="end", c=c))
    return frame(W, H, c, "".join(b),
                 "The InReach pipeline: ingest, resolve, rank, generate, review, send and reply")


# --------------------------------------------------------------------------- 4 · gates

def gates(c):
    W, H = 1280, 720
    b = heading(("the gate stack", "A gate may refuse. No gate may rewrite."), c,
                "What each gate does in a default checkout, as GET /health reports it.")

    rows = [
        ("G1", "Structural", "length, shape, a real ask", "decides", "ok", ""),
        ("G2", "Phrase blocklist", "blocklist@v7 — the tells", "decides", "ok", ""),
        ("G3", "Burstiness", "measured inverted, §8.10", "telemetry", "t3", "recorded, never deciding"),
        ("G4", "Specificity", "same finding as G3", "telemetry", "t3", "recorded, never deciding"),
        ("G5", "Fact currency", "re-read at approve time", "decides", "ok", ""),
        ("G6", "Entailment", "does the fact support it?", "word coverage", "warn",
         "NLI once ENTAILMENT_PROVIDER=nli"),
        ("G7", "Swap test", "would it fit anyone else?", "decides", "ok", ""),
        ("G8", "Perplexity", "the strongest single signal", "abstains", "warn",
         "until PERPLEXITY_PROVIDER is set"),
    ]
    x, top, rw, rh = 150, 176, 776, 50
    b.append(rect(96, top - 4, 18, len(rows) * rh + 8, fill=c["surface2"], stroke=c["border"], r=9))
    b.append(t(105, top - 16, "draft", size=12, fill="t2", font="mono", anchor="middle", c=c))
    for i, (code, name, ask, verdict, col, note) in enumerate(rows):
        y = top + i * rh
        b.append(rect(x, y + 4, rw, rh - 8, fill=c["surface"], stroke=c["border"], r=8))
        b.append(line(114, y + rh / 2, x, y + rh / 2, c["border2"]))
        b.append(dot(105, y + rh / 2, 4, c[col]))
        b.append(t(x + 18, y + 30.5, code, size=14, weight=700, fill="t2", font="mono", c=c))
        b.append(t(x + 60, y + 30.5, name, size=15, weight=600, c=c))
        b.append(t(x + 210, y + 30.5, ask, size=13.5, fill="t2", c=c))
        wash = {"ok": "ok_wash", "warn": "warn_wash", "t3": "surface2"}[col]
        g, pw = pill(x + 430, y + 13, verdict, c, size=11.5, h=24, fg=col, bg=wash, stroke=wash)
        b.append(g)
        if note:
            b.append(t(x + 430 + pw + 12, y + 30, note, size=11.5, fill="t3", font="mono", c=c))

    # The exit, and a legend beside it.
    ey = top + len(rows) * rh + 4
    b.append(path(f"M105,{ey} L105,{ey + 34}", c["t3"], marker="a-t3"))
    b.append(rect(56, ey + 40, 300, 54, fill=c["ok_wash"], stroke=c["ok_wash"], r=10))
    b.append(t(76, ey + 63, "every deciding gate passes", size=14, weight=600, fill="ok", c=c))
    b.append(t(76, ey + 82, "→ the review queue, with every number", size=12.5, fill="t2", c=c))
    lx = 392
    for col, label in (("ok", "decides"), ("warn", "weaker than documented, and says so"),
                       ("t3", "telemetry only")):
        b.append(dot(lx, ey + 67, 4, c[col]))
        b.append(t(lx + 12, ey + 71.5, label, size=12.5, fill="t2", c=c))
        lx += 12 + len(label) * 6.9 + 30

    # Right column: the rule.
    rx, rw2 = 960, 264
    b.append(rect(rx, top + 4, rw2, 392, fill=c["surface"], stroke=c["border"], r=10))
    b.append(t(rx + 22, top + 38, "On any rejection", size=15, weight=600, c=c))
    for i, (h1, s1, s2) in enumerate((
        ("regenerate", "from the same facts —", "never edited into compliance"),
        ("or hold", "for a person, with the", "failing gate's number"),
    )):
        yy = top + 76 + i * 78
        b.append(rect(rx + 22, yy - 16, 3, 54, fill=c["danger"], r=1.5))
        b.append(t(rx + 38, yy, h1, size=14, weight=600, fill="danger", c=c))
        b.append(t(rx + 38, yy + 20, s1, size=12.5, fill="t2", c=c))
        b.append(t(rx + 38, yy + 37, s2, size=12.5, fill="t2", c=c))
    b.append(line(rx + 22, top + 236, rx + rw2 - 22, top + 236, c["border"]))
    for i, s in enumerate(("A letter softened until", "it passed is a letter", "nobody checked.")):
        b.append(t(rx + 22, top + 272 + i * 28, s, size=19, font="serif", italic=True, c=c))
    return frame(W, H, c, "".join(b), "The eight generation gates and what each does by default")


# --------------------------------------------------------------------------- 5 · numbers

def numbers(c):
    W, H = 1280, 300
    b = []
    tiles = [
        ("11", "milestones closed", "M0–M10, each with an exit report"),
        ("1,426", "backend tests", "against a real Postgres, no DB mocks"),
        ("105", "client tests", "plus a five-rule design gate"),
        ("38", "tables", "12 forward-only migrations, frozen"),
        ("8", "generation gates", "a gate may refuse; none may rewrite"),
        ("6 / 9", "screens built", "both themes, zero axe violations"),
        ("4", "public sources", "DPIIT · YC · MCA · company RSS"),
        ("0", "emails ever sent", "SEND_ENABLED is off by default"),
    ]
    cols, gap, pad = 4, 14, 24
    tw = (W - pad * 2 - gap * (cols - 1)) / cols
    th = (H - pad * 2 - gap) / 2
    for i, (num, label, sub) in enumerate(tiles):
        r, k = divmod(i, cols)
        x, y = pad + k * (tw + gap), pad + r * (th + gap)
        last = num == "0"
        b.append(rect(x, y, tw, th, fill=c["accent_wash"] if last else c["surface"],
                      stroke=c["accent"] if last else c["border"], r=10))
        b.append(t(x + 22, y + 56, num, size=40, weight=700, ls=-1,
                   fill="accent" if last else "t1", c=c))
        b.append(t(x + 22, y + 84, label, size=15, weight=600, c=c))
        b.append(t(x + 22, y + 106, sub, size=12.5, fill="t3", c=c))
    return frame(W, H, c, "".join(b), "InReach at a glance: eight numbers")


# --------------------------------------------------------------------------- 6 · milestones

STATES = {
    "pass": ("ok", "passes"),
    "limit": ("ok", "passes, with a limit stated"),
    "unrun": ("warn", "a clause unrun, not passed"),
    "false": ("danger", "reports “pass”: false"),
    "open": ("t3", "in progress"),
}


def marker(x, y, r, st, c):
    col = c[STATES[st][0]]
    if st in ("pass", "false"):
        return dot(x, y, r, col)
    if st == "open":
        return (f'<circle cx="{x}" cy="{y}" r="{r}" fill="{c["bg"]}" stroke="{col}" '
                f'stroke-width="1.8" stroke-dasharray="3 3"/>')
    ring = f'<circle cx="{x}" cy="{y}" r="{r}" fill="{c["bg"]}" stroke="{col}" stroke-width="1.8"/>'
    if st == "limit":
        return ring + f'<path d="M{x},{y - r} A{r},{r} 0 0 1 {x},{y + r} Z" fill="{col}"/>'
    return ring + dot(x, y, r * 0.32, col)


def milestones(c):
    W, H = 1280, 360
    b = heading(("eleven milestones closed, one open",
                 "Each exit report leads with what it could not establish."), c)
    ms = [
        ("M0", "Foundations", "", "pass"), ("M1", "Data", "", "limit"),
        ("M2", "Founder", "emails", "limit"), ("M3", "Retrieval", "", "unrun"),
        ("M4", "Account", "layer", "limit"), ("M5", "Profile", "intake", "pass"),
        ("M6", "Generation", "", "unrun"), ("M7", "Review", "interface", "unrun"),
        ("M8", "Delivery", "", "false"), ("M9", "Replies", "", "pass"),
        ("M10", "Operate", "", "limit"), ("M11", "Perimeter", "& deploy", "open"),
    ]
    x0, x1, y = 104, W - 104, 172
    step = (x1 - x0) / (len(ms) - 1)
    b.append(line(x0, y, x1 - step, y, c["border2"], sw=2))
    b.append(line(x1 - step, y, x1, y, c["border2"], sw=2, dash="3 5"))
    for i, (code, name, sub, st) in enumerate(ms):
        x = x0 + i * step
        b.append(marker(x, y, 10, st, c))
        b.append(t(x, y - 24, code, size=13, weight=700, font="mono", anchor="middle", c=c))
        b.append(t(x, y + 36, name, size=13, fill="t2", anchor="middle", c=c))
        if sub:
            b.append(t(x, y + 54, sub, size=13, fill="t2", anchor="middle", c=c))

    ly = 300
    b.append(line(56, ly - 36, W - 56, ly - 36, c["border"]))
    lx = 56
    for st, (_, label) in STATES.items():
        b.append(marker(lx + 8, ly, 7, st, c))
        b.append(t(lx + 24, ly + 4.5, label, size=13, fill="t2", c=c))
        lx += 24 + len(label) * 6.6 + 36
    return frame(W, H, c, "".join(b), "Milestones M0 to M11 and how each exit test ended")


# --------------------------------------------------------------------------- 7 · the film

def film(c):
    # A linked poster rather than a YouTube thumbnail: GitHub cannot embed a
    # player, and a poster drawn from the tokens stays on-brand in both themes.
    W, H = 1280, 300
    b = []
    b.append(rect(24, 24, 420, 252, fill=c["surface2"], stroke=c["border"], r=10))
    # The opening line of the film, as a still behind the play button.
    for i, s in enumerate(("Hi Aditi — saw you", "moved billing off Stripe", "to Razorpay in March.")):
        b.append(t(56, 78 + i * 30, s, size=20, font="serif", fill="t3", c=c))
    b.append(line(56, 113, 269, 113, c["accent"], sw=1.6))
    b.append(line(56, 143, 244, 143, c["accent"], sw=1.6))
    b.append(f'<circle cx="234" cy="212" r="32" fill="{c["accent"]}"/>')
    b.append(f'<path d="M226,197 L249,212 L226,227 Z" fill="{c["accent_ink"]}"/>')
    g, w = pill(0, 0, "1:21", c, size=12, h=24, bg="bg")
    b.append(f'<g transform="translate({444 - 16 - w},{276 - 16 - 24})">{g}</g>')

    x = 492
    b.append(eyebrow(x, 76, "the launch film · 81 seconds", c))
    b.append(t(x, 122, "The sentence that proves itself.", size=34, font="serif", c=c))
    for i, s in enumerate((
        "One cold email, from a wall of identical ones to a letter where every",
        "line has a source and a person approved it before anything was sent.",
    )):
        b.append(t(x, 162 + i * 25, s, size=16, fill="t2", c=c))
    g, w = pill(x, 222, "▶  Watch on YouTube", c, size=13, h=32, fg="accent_ink", bg="accent",
                stroke="accent", pad=16)
    b.append(g)
    b.append(t(x + w + 18, 243, "narrated · built from the product's own screens", size=12.5,
               fill="t3", font="mono", c=c))
    return frame(W, H, c, "".join(b), "Watch the InReach launch film on YouTube, 81 seconds")


# --------------------------------------------------------------------------- 8 · the tick

def tick(c):
    # Drawn rather than left to Mermaid: GitHub's renderer refuses this one
    # ("Unable to render rich display") although stock Mermaid 9–11 draws it.
    W, H = 1280, 520
    b = heading(("one rule holds it together",
                 "One entry point. Nothing calls the next stage directly."), c)
    top = 150

    # Scheduler.
    sx, sw, sh = 56, 214, 112
    sy = top + 70
    b.append(rect(sx, sy, sw, sh, fill=c["surface"], stroke=c["border"], r=10))
    b.append(t(sx + 20, sy + 32, "Scheduler", size=16, weight=600, c=c))
    b.append(t(sx + 20, sy + 58, "GitHub Actions cron in", size=13, fill="t2", c=c))
    b.append(t(sx + 20, sy + 76, "production; the compose", size=13, fill="t2", c=c))
    b.append(t(sx + 20, sy + 94, "ticker locally", size=13, fill="t2", c=c))

    # Control plane.
    px, pw = 424, 196
    b.append(rect(px, sy, pw, sh, fill=c["accent_wash"], stroke=c["accent"], r=10))
    b.append(t(px + 20, sy + 32, "Control plane", size=16, weight=600, c=c))
    b.append(t(px + 20, sy + 60, "claims due work, runs it,", size=13, fill="t2", c=c))
    b.append(t(px + 20, sy + 80, "and stops at its budget", size=13, fill="t2", c=c))

    # Scheduler -> control plane, and the guaranteed return.
    b.append(path(f"M{sx + sw + 6},{sy + 38} L{px - 8},{sy + 38}", c["accent"], marker="a-accent"))
    b.append(t((sx + sw + px) / 2, sy + 28, "POST /tick", size=11.5, fill="accent",
               font="mono", anchor="middle", c=c))
    b.append(path(f"M{px - 6},{sy + 80} L{sx + sw + 8},{sy + 80}", c["t3"], dash="4 4", marker="a-t3"))
    b.append(t((sx + sw + px) / 2, sy + 100, "returns inside", size=11.5, fill="t3",
               font="mono", anchor="middle", c=c))
    b.append(t((sx + sw + px) / 2, sy + 115, "budget_ms", size=11.5, fill="t3",
               font="mono", anchor="middle", c=c))

    # work_item, drawn as the table it is.
    wx, ww = 704, 236
    wy, wh = sy - 6, sh + 12
    e = 12
    b.append(f'<path d="M{wx},{wy + e} L{wx},{wy + wh - e} A{ww / 2},{e} 0 0 0 {wx + ww},{wy + wh - e} '
             f'L{wx + ww},{wy + e}" fill="{c["surface2"]}" stroke="{c["border2"]}"/>')
    b.append(f'<ellipse cx="{wx + ww / 2}" cy="{wy + e}" rx="{ww / 2}" ry="{e}" '
             f'fill="{c["surface"]}" stroke="{c["border2"]}"/>')
    b.append(t(wx + ww / 2, wy + 52, "work_item", size=16, weight=700, font="mono",
               anchor="middle", c=c))
    b.append(t(wx + ww / 2, wy + 76, "FOR UPDATE SKIP LOCKED", size=12, fill="t2", font="mono",
               anchor="middle", c=c))
    b.append(t(wx + ww / 2, wy + 96, "lease · attempts · budget", size=12, fill="t3", font="mono",
               anchor="middle", c=c))
    b.append(path(f"M{px + pw + 6},{sy + sh / 2} L{wx - 8},{sy + sh / 2}", c["t3"], marker="a-t3"))
    b.append(t((px + pw + wx) / 2, sy + sh / 2 - 10, "claims", size=11.5, fill="t3",
               font="mono", anchor="middle", c=c))

    # The handlers, fanned out from the queue.
    hx, hw, hh, gap = 1012, 212, 40, 12
    handlers = ("ingest · resolve", "embed · score", "generate · gate",
                "send · poll · reply", "retain · erase · alert")
    hy0 = sy + sh / 2 - (len(handlers) * hh + (len(handlers) - 1) * gap) / 2
    for i, name in enumerate(handlers):
        hy = hy0 + i * (hh + gap)
        b.append(rect(hx, hy, hw, hh, fill=c["surface"], stroke=c["border"], r=8))
        b.append(t(hx + 16, hy + 25.5, name, size=13.5, c=c))
        b.append(path(f"M{wx + ww + 4},{sy + sh / 2} C{wx + ww + 36},{sy + sh / 2} "
                      f"{hx - 36},{hy + hh / 2} {hx - 6},{hy + hh / 2}", c["border2"], sw=1.3,
                      marker="a-t3"))

    # Their output goes back into the queue, never to the next handler.
    by = hy0 + len(handlers) * (hh + gap) + 8
    b.append(path(f"M{hx + hw / 2},{hy0 + len(handlers) * (hh + gap) - gap + 4} L{hx + hw / 2},{by} "
                  f"L{wx + ww / 2 + 10},{by} Q{wx + ww / 2},{by} {wx + ww / 2},{by - 10} "
                  f"L{wx + ww / 2},{wy + wh + 8}", c["accent"], dash="5 5", marker="a-accent"))
    b.append(rect((wx + ww / 2 + hx + hw / 2) / 2 - 80, by - 12, 160, 24, fill=c["bg"], r=4))
    b.append(t((wx + ww / 2 + hx + hw / 2) / 2, by + 4.5, "new rows, not calls", size=12.5,
               fill="accent", font="mono", anchor="middle", c=c))

    b.append(t(56, H - 30, "So a tick returns inside its budget whether the queue is empty or holds "
               "a hundred thousand rows, and production needs no always-on worker.",
               size=13.5, fill="t2", c=c))
    return frame(W, H, c, "".join(b),
                 "One rule: a scheduler calls POST /tick, which claims work_item rows for five handlers "
                 "whose output is new rows, never a direct call")


DIAGRAMS = {
    "film": film, "tick": tick,
    "hero": hero, "numbers": numbers, "anatomy": anatomy,
    "pipeline": pipeline, "gates": gates, "milestones": milestones,
}


def main() -> None:
    for name, fn in DIAGRAMS.items():
        for theme, c in THEMES.items():
            (HERE / f"{name}-{theme}.svg").write_text(fn(c), encoding="utf-8")
            print(f"wrote {name}-{theme}.svg")


if __name__ == "__main__":
    main()
