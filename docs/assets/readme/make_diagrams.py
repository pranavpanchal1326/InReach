"""Draw the README's diagrams, in both themes, from one description.

    python docs/assets/readme/make_diagrams.py

Writes <name>-light.svg and <name>-dark.svg beside this file.

**The colours are read, not copied.** Every value below comes from
`web/src/tokens/tokens.css` at the moment this runs: the sky the application
stands on, its glass, its three text levels, its one accent, its status hues.
The previous version of this script kept a hand-copied palette, and when the
application was re-skinned onto the marketing site's sky the diagrams went on
drawing the old one beside screenshots of the new. Parsing the file is what
stops that recurring: change a token, run this, and every diagram follows.

**Hand-written SVG rather than a charting library.** No dependency, and every
label is text a reader can select and a diff can show.

**Motion is CSS inside the SVG**, because GitHub shows a README image as an
`<img>`, which runs no script but does run the file's own stylesheet. Every
animated element is drawn in its finished state and animated *from* somewhere
else, so `prefers-reduced-motion: reduce` (which switches every animation off)
shows the finished diagram rather than a half-drawn one. Elements that only
mean something while moving, the packets that travel the arrows, carry the
class `motion` and are hidden whenever motion is off.

**The typefaces are named, not embedded.** BLUEPRINT §3.2's three families are
OFL 1.1, and this repository references rather than commits them (README,
Licence). An SVG shown as an image cannot fetch a web font, so a reader without
them installed sees each stack's fallback. The widths that matter, the
underlined claims in the hero and the anatomy, are pinned with `textLength`, so
an underline lands under its words whichever face draws them.
"""

from __future__ import annotations

import re
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TOKENS = ROOT / "web" / "src" / "tokens" / "tokens.css"


# --------------------------------------------------------------------------- tokens

def _declarations(body: str) -> dict[str, str]:
    return {m.group(1): " ".join(m.group(2).split())
            for m in re.finditer(r"--([\w-]+)\s*:\s*([^;]+);", body)}


def read_tokens() -> dict[str, dict[str, str]]:
    """Both themes' custom properties. Light inherits what it does not restate."""
    css = re.sub(r"/\*.*?\*/", "", TOKENS.read_text(encoding="utf-8"), flags=re.S)
    dark = re.search(r":root\s*\{(.*?)\}", css, re.S)
    light = re.search(r':root\[data-theme="light"\]\s*\{(.*?)\}', css, re.S)
    if not dark or not light:
        raise SystemExit(f"{TOKENS}: expected a :root block and a light-theme block")
    base = _declarations(dark.group(1))
    return {"dark": base, "light": {**base, **_declarations(light.group(1))}}


def hexa(value: str) -> str:
    """`#rrggbb` or `rgba(r, g, b, a)` as the `#RRGGBB[AA]` an SVG attribute takes."""
    v = value.strip()
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", v):
        return v.upper()
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)", v)
    if not m:
        raise ValueError(f"not a colour this script reads: {value!r}")
    r, g, b = (int(m.group(i)) for i in (1, 2, 3))
    a = float(m.group(4) or 1)
    return f"#{r:02X}{g:02X}{b:02X}" + ("" if a >= 1 else f"{round(a * 255):02X}")


def read_sky(value: str) -> dict:
    """`--sky`: one radial highlight over one vertical linear gradient."""
    rad = re.search(r"radial-gradient\(\s*([\d.]+)%\s+([\d.]+)%\s+at\s+([-\d.]+)%\s+([-\d.]+)%\s*,"
                    r"\s*(rgba?\([^)]*\))\s*,\s*transparent\s+([\d.]+)%\s*\)", value)
    stops = re.findall(r"(#[0-9A-Fa-f]{6})\s+([\d.]+)%", value)
    if not rad or len(stops) < 2:
        raise ValueError(f"--sky is not the shape this script reads: {value!r}")
    return dict(rx=float(rad[1]) / 100, ry=float(rad[2]) / 100,
                cx=float(rad[3]) / 100, cy=float(rad[4]) / 100,
                sun=hexa(rad[5]), fade=float(rad[6]) / 100,
                stops=[(float(p) / 100, h.upper()) for h, p in stops])


def stack(value: str, extra: str = "") -> str:
    families = [f.strip().replace('"', "'") for f in value.split(",")]
    generic = families.pop()
    return ", ".join(families + ([extra] if extra else []) + [generic])


TOKEN_NAMES = {
    "bg": "bg", "glass": "glass", "surface": "surface", "surface2": "surface-2",
    "elevated": "elevated", "hair": "border-subtle", "border": "border", "border2": "border-strong",
    "control": "border-control", "t1": "text-1", "t2": "text-2", "t3": "text-3",
    "accent": "accent", "accent_wash": "accent-quiet", "accent_line": "accent-line",
    "ok": "ok", "warn": "warn", "danger": "danger",
    "ok_wash": "ok-quiet", "warn_wash": "warn-quiet", "danger_wash": "danger-quiet",
}


def theme(name: str, tk: dict[str, str]) -> dict:
    light = name == "light"
    c: dict = {key: hexa(tk[token]) for key, token in TOKEN_NAMES.items()}
    c["accent_ink"] = "#FFFFFF" if light else c["bg"]
    # --shadow-glass's long soft fall, and its lit top edge.
    c["shadow"], c["shadow_a"] = ("#0B2250", 0.16) if light else ("#020610", 0.55)
    c["edge"] = "#FFFFFFE6" if light else "#FFFFFF14"
    c["sky"] = read_sky(tk["sky"])
    return c


TK = read_tokens()
THEMES = {name: theme(name, tk) for name, tk in TK.items()}
SANS = stack(TK["dark"]["font-sans"], "Helvetica, Arial")
MONO = stack(TK["dark"]["font-mono"], "Consolas, 'Liberation Mono'")
SERIF = stack(TK["dark"]["font-serif"])
EASE = TK["dark"]["ease"]


# --------------------------------------------------------------------------- motion

BASE_CSS = f"""
.s{{font-family:{SANS}}}.m{{font-family:{MONO}}}.r{{font-family:{SERIF}}}
.rise{{animation:rise .9s {EASE} both}}
@keyframes rise{{from{{opacity:0;transform:translateY(12px)}}}}
.fade{{animation:fade .9s {EASE} both}}
@keyframes fade{{from{{opacity:0}}}}
.draw{{stroke-dasharray:1;animation:draw 1s {EASE} both}}
@keyframes draw{{from{{stroke-dashoffset:1}}}}
.pop{{transform-box:fill-box;transform-origin:center;animation:pop .55s {EASE} both}}
@keyframes pop{{from{{opacity:0;transform:scale(.3)}}}}
.grow{{transform-box:fill-box;transform-origin:left center;animation:grow 1.1s {EASE} both}}
@keyframes grow{{from{{transform:scaleX(0)}}}}
.pk{{offset-rotate:0deg;animation:pk 3s linear infinite both}}
@keyframes pk{{0%{{offset-distance:0%;opacity:0}}10%{{opacity:1}}88%{{opacity:1}}100%{{offset-distance:100%;opacity:0}}}}
.march{{animation:march 1.4s linear infinite}}
@keyframes march{{to{{stroke-dashoffset:-20}}}}
.breathe{{animation:breathe 9s ease-in-out infinite alternate}}
@keyframes breathe{{from{{opacity:.5}}to{{opacity:1}}}}
.blink{{animation:blink 3.6s ease-out infinite both}}
@keyframes blink{{0%{{opacity:0}}6%{{opacity:1}}26%{{opacity:0}}100%{{opacity:0}}}}
@media (prefers-reduced-motion:reduce){{*{{animation:none!important}}.motion{{display:none}}}}
"""


def delay(s: float) -> str:
    return f"animation-delay:{n(s)}s"


# --------------------------------------------------------------------------- primitives

def n(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _attrs(cls: str, style: str) -> str:
    return (f' class="{cls}"' if cls else "") + (f' style="{style}"' if style else "")


def t(x, y, s, *, c, size=14, fill="t1", font="sans", weight=400, anchor="start",
      italic=False, ls=None, cls="", style="", length=None):
    klass = {"sans": "s", "mono": "m", "serif": "r"}[font] + (f" {cls}" if cls else "")
    a = [f'x="{n(x)}"', f'y="{n(y)}"', f'class="{klass}"', f'font-size="{n(size)}"',
         f'fill="{c[fill]}"']
    if weight != 400:
        a.append(f'font-weight="{weight}"')
    if anchor != "start":
        a.append(f'text-anchor="{anchor}"')
    if italic:
        a.append('font-style="italic"')
    if ls is not None:
        a.append(f'letter-spacing="{ls}"')
    if length:
        a.append(f'textLength="{n(length)}" lengthAdjust="spacing"')
    if style:
        a.append(f'style="{style}"')
    return f"<text {' '.join(a)}>{escape(s)}</text>"


def rect(x, y, w, h, *, fill="none", stroke="none", r=8, sw=1, dash=None, cls="", style="",
         extra=""):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<rect x="{n(x)}" y="{n(y)}" width="{n(w)}" height="{n(h)}" rx="{n(r)}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{n(sw)}"{d}{extra}{_attrs(cls, style)}/>')


def line(x1, y1, x2, y2, stroke, *, sw=1, dash=None, cls="", style="", draw=False):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    pl = ' pathLength="1"' if draw else ""
    return (f'<line x1="{n(x1)}" y1="{n(y1)}" x2="{n(x2)}" y2="{n(y2)}" stroke="{stroke}" '
            f'stroke-width="{n(sw)}" stroke-linecap="round"{d}{pl}{_attrs(cls, style)}/>')


def path(d, stroke, *, sw=1.5, fill="none", dash=None, marker=None, cls="", style="", draw=False):
    ds = f' stroke-dasharray="{dash}"' if dash else ""
    m = f' marker-end="url(#{marker})"' if marker else ""
    pl = ' pathLength="1"' if draw else ""
    return (f'<path d="{d}" stroke="{stroke}" stroke-width="{n(sw)}" fill="{fill}" '
            f'stroke-linecap="round" stroke-linejoin="round"{ds}{m}{pl}{_attrs(cls, style)}/>')


def dot(x, y, r, fill, *, cls="", style="", stroke=None, sw=1.6):
    s = f' stroke="{stroke}" stroke-width="{n(sw)}"' if stroke else ""
    return f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(r)}" fill="{fill}"{s}{_attrs(cls, style)}/>'


def g(body, *, cls="", style="", transform=None):
    # Never both a transform attribute and an animated class: a CSS transform
    # animation replaces the attribute, and the element would start from 0,0.
    if transform and cls:
        return f'<g{_attrs(cls, style)}><g transform="{transform}">{body}</g></g>'
    tr = f' transform="{transform}"' if transform else ""
    return f"<g{tr}{_attrs(cls, style)}>{body}</g>"


def packet(d, c, *, start=0.0, dur=3.0, r=4, fill="accent"):
    """A dot that travels `d` on a loop. Hidden when motion is off."""
    return (f'<circle r="{n(r)}" fill="{c[fill]}" class="pk motion" '
            f"style=\"offset-path:path('{d}');animation-duration:{n(dur)}s;animation-delay:{n(start)}s\"/>")


def glass(x, y, w, h, c, *, r=14, fill="glass", stroke="border", lift=True, sw=1, dash=None):
    """A panel on the sky: translucent fill, a hairline, a lit top edge, a soft fall."""
    f = ' filter="url(#lift)"' if lift else ""
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<rect x="{n(x)}" y="{n(y)}" width="{n(w)}" height="{n(h)}" rx="{n(r)}" '
            f'fill="{c[fill]}" stroke="{c[stroke]}" stroke-width="{n(sw)}"{d}{f}/>'
            + (line(x + r, y + 0.75, x + w - r, y + 0.75, c["edge"]) if not dash else ""))


def markers(c):
    out = []
    for name, col in (("a-t3", c["t3"]), ("a-accent", c["accent"]), ("a-warn", c["warn"]),
                      ("a-danger", c["danger"]), ("a-ok", c["ok"])):
        out.append(
            f'<marker id="{name}" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" '
            f'markerHeight="7" orient="auto-start-reverse"><path d="M1,1 L9,5 L1,9" '
            f'fill="none" stroke="{col}" stroke-width="1.6" stroke-linecap="round" '
            f'stroke-linejoin="round"/></marker>')
    return "".join(out)


# A text-width estimate, per character and in ems, for layout only. Where a
# width must be exact it is then *imposed* with textLength rather than trusted.
_W = {
    "serif": [(" .,:;'!|", .25), ("ijlI", .29), ("ftr()-’", .35), ("acesz", .45),
              ("bdghknopquvxy0123456789", .52), ("w", .73), ("m", .79), ("MW", .9),
              ("—", 1.0), ("ABCDEFGHJKLNOPQRSTUVXYZ", .66)],
    "sans": [(" .,:;'!|", .26), ("ijl", .24), ("ftrI()-", .33), ("acesz", .5),
             ("bdghknopquvxy0123456789", .56), ("w", .74), ("m", .84), ("MW", .84),
             ("—", .9), ("ABCDEFGHJKLNOPQRSTUVXYZ", .65)],
}


def width(s: str, size: float, font: str = "sans") -> float:
    if font == "mono":
        return len(s) * size * 0.6
    table = _W[font]
    total = 0.0
    for ch in s:
        for chars, w in table:
            if ch in chars:
                total += w
                break
        else:
            total += 0.55
    return total * size


def pill(x, y, label, c, *, fg="t2", bg="surface2", stroke="border", size=12, pad=10, h=24,
         cls="", style=""):
    w = round(len(label) * size * 0.61 + pad * 2)
    body = (rect(x, y, w, h, fill=c[bg], stroke=c[stroke], r=h / 2)
            + t(x + w / 2, y + h / 2 + size * 0.35, label, size=size, fill=fg, font="mono",
                anchor="middle", c=c))
    return (g(body, cls=cls, style=style) if cls else body), w


def frame(w, h, c, body, title, *, css="", breathe=False):
    s = c["sky"]
    stops = "".join(f'<stop offset="{n(o)}" stop-color="{col}"/>' for o, col in s["stops"])
    sun, sun_a = s["sun"][:7], (int(s["sun"][7:9], 16) / 255 if len(s["sun"]) == 9 else 1.0)
    sun_cls = ' class="breathe"' if breathe else ""
    defs = (
        f'<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">{stops}</linearGradient>'
        f'<radialGradient id="sun" gradientUnits="userSpaceOnUse" cx="0" cy="0" r="1" '
        f'gradientTransform="translate({n(s["cx"] * w)} {n(s["cy"] * h)}) '
        f'scale({n(s["rx"] * w)} {n(s["ry"] * h)})">'
        f'<stop offset="0" stop-color="{sun}" stop-opacity="{n(sun_a)}"/>'
        f'<stop offset="{n(s["fade"])}" stop-color="{sun}" stop-opacity="0"/></radialGradient>'
        f'<filter id="lift" x="-20%" y="-20%" width="140%" height="160%">'
        f'<feDropShadow dx="0" dy="16" stdDeviation="18" flood-color="{c["shadow"]}" '
        f'flood-opacity="{c["shadow_a"]}"/></filter>'
        + markers(c))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'role="img" aria-label="{escape(title)}"><title>{escape(title)}</title>'
        f"<defs>{defs}</defs><style>{BASE_CSS}{css}</style>"
        f'<rect width="{w}" height="{h}" rx="16" fill="url(#sky)"/>'
        f'<rect width="{w}" height="{h}" rx="16" fill="url(#sun)"{sun_cls}/>'
        f'<rect x=".5" y=".5" width="{w - 1}" height="{h - 1}" rx="15.5" fill="none" '
        f'stroke="{c["border"]}"/>'
        + body + "</svg>\n")


def eyebrow(x, y, s, c, **kw):
    return t(x, y, s.upper(), size=12, fill="t3", font="mono", ls=1.6, c=c, **kw)


def heading(s, c, sub=None):
    out = [g(eyebrow(56, 58, s[0], c) + t(56, 94, s[1], size=26, font="serif", c=c), cls="rise")]
    if sub:
        out.append(t(56, 122, sub, size=14, fill="t2", c=c, cls="rise", style=delay(.1)))
    return out


def mark(x, y, scale, c, *, start=0.0):
    """The InReach mark: a line that rises to a point. site/partials/nav.html."""
    body = (f'<path d="M2 14h13.5c3.4 0 4.6-8.6 8.4-8.6" fill="none" stroke="{c["accent"]}" '
            f'stroke-width="1.8" stroke-linecap="round" pathLength="1" class="draw" '
            f'style="animation-duration:1.1s;{delay(start)}"/>'
            f'<circle cx="25.2" cy="5.2" r="3" fill="{c["accent"]}" class="pop" '
            f'style="{delay(start + .9)}"/>')
    return f'<g transform="translate({n(x)} {n(y)}) scale({n(scale)})">{body}</g>'


def claim_line(x, y, segs, c, *, size=19, start=0.0, ul=None):
    """One line of letter prose, segment by segment, each pinned to its width.

    `segs` is a list of (text, kind): "plain", "bound" (underlined, drawn in at
    `ul[i]` seconds) or "fn" (a footnote marker). A leading space on a segment
    is a gap, not a glyph.
    """
    out, cx, ul_i = [], x, 0
    for s, kind in segs:
        gap = (len(s) - len(s.lstrip(" "))) * size * 0.25
        s = s.lstrip(" ")
        cx += gap
        if kind == "fn":
            out.append(t(cx + 1, y - 8, s, size=12, fill="accent", font="mono", weight=700, c=c,
                         cls="pop", style=delay(ul[ul_i - 1] + .5 if ul else start)))
            cx += width(s, 12, "mono") + 2
            continue
        w = width(s, size, "serif")
        out.append(t(cx, y, s, size=size, font="serif", c=c, length=w, cls="fade",
                     style=delay(start)))
        if kind == "bound":
            when = ul[ul_i] if ul else start
            out.append(line(cx, y + 6, cx + w, y + 6, c["accent"], sw=1.6, draw=True, cls="draw",
                            style=delay(when)))
            ul_i += 1
        cx += w
    return "".join(out)


# --------------------------------------------------------------------------- 1 · hero

def hero(c):
    W, H = 1280, 640
    b = []

    # Left: the claim.
    x0 = 72
    b.append(eyebrow(x0, 104, "cold outreach · indian startup founders", c, cls="rise"))
    b.append(mark(x0, 136, 2.4, c, start=.15))
    b.append(t(x0 + 86, 176, "InReach", size=60, font="serif", weight=500, ls=-0.6, c=c,
               cls="rise", style=delay(.3)))
    b.append(t(x0, 262, "A cold email that can prove", size=40, font="serif", c=c,
               cls="rise", style=delay(.45)))
    b.append(f'<text x="{x0}" y="310" class="r rise" font-size="40" font-style="italic" '
             f'fill="{c["t1"]}" style="{delay(.55)}"><tspan fill="{c["accent"]}">every sentence'
             f"</tspan> it writes.</text>")
    for i, s in enumerate((
        "Every claim is bound to a stored fact, every fact to",
        "a source URL and the span it came from. What cannot",
        "be bound is not written.",
    )):
        b.append(t(x0, 362 + i * 27, s, size=17, fill="t2", c=c, cls="rise",
                   style=delay(.7 + i * .05)))
    px = x0
    for i, label in enumerate(("8 gates · refuse, never rewrite", "append-only ledger",
                               "SEND_ENABLED=false")):
        p, w = pill(px, 462, label, c, size=12, cls="rise", style=delay(.95 + i * .08))
        b.append(p)
        px += w + 10
    b.append(t(x0, 534, "FastAPI · Postgres 16 + pgvector · React 19 · one POST /tick",
               size=13, fill="t3", font="mono", c=c, cls="rise", style=delay(1.2)))

    # Right: the letter, with its receipts.
    cx, cy, cw, ch = 668, 52, 548, 532
    card = [glass(cx, cy, cw, ch, c, r=16)]
    card.append(dot(cx + 38, cy + 38, 18, c["surface2"], stroke=c["border"], sw=1))
    card.append(t(cx + 38, cy + 42.5, "AR", size=12, fill="t2", weight=600, anchor="middle", c=c))
    card.append(t(cx + 68, cy + 35, "Aditi Rao", size=15.5, weight=600, c=c))
    card.append(t(cx + 68, cy + 53, "CTO & co-founder · Paylark", size=12.5, fill="t3", c=c))
    p, w = pill(0, 0, "address confirmed", c, size=11, h=22, fg="ok", bg="ok_wash",
                stroke="ok_wash")
    card.append(f'<g transform="translate({cx + cw - 22 - w},{cy + 27})">{p}</g>')
    card.append(line(cx, cy + 78, cx + cw, cy + 78, c["border"]))
    b.append(g("".join(card), cls="rise", style=delay(.2)))

    # The letter, in the serif it is reviewed in. Each claim is underlined as
    # it is bound, and footnoted to the fact it rests on.
    lx = cx + 54
    u1, u1b, u2 = 1.7, 1.95, 2.45
    rows = [
        (cy + 126, "1", [("Hi Aditi — saw you", "plain"), (" moved billing off", "bound")], [u1]),
        (cy + 157, "", [("Stripe to Razorpay in March", "bound"), (".", "plain"), ("1", "fn")],
         [u1b]),
        (cy + 203, "2", [("You are", "plain"), (" hiring a backend engineer", "bound"),
                         ("2", "fn"), (" —", "plain")], [u2]),
        (cy + 234, "", [("I write Go and Postgres.", "plain")], None),
        (cy + 280, "3", [("Would a short call next week work?", "plain")], None),
    ]
    for i, (y, num, segs, ul) in enumerate(rows):
        if num:
            b.append(t(cx + 32, y, num, size=11, fill="t3", font="mono", anchor="middle", c=c,
                       cls="fade", style=delay(.6 + i * .12)))
        b.append(claim_line(lx, y, segs, c, start=.6 + i * .12, ul=ul))

    # Facts it cites, lit as the claim that cites them is underlined.
    ey = cy + 312
    b.append(line(cx, ey, cx + cw, ey, c["border"]))
    b.append(t(cx + 24, ey + 30, "Facts it cites", size=13.5, weight=600, c=c))
    b.append(t(cx + cw - 24, ey + 30, "2 of 3", size=12, fill="t3", font="mono", anchor="end",
               c=c))
    facts = [
        ("1", "Moved billing from Stripe to Razorpay", "paylark.example · 9 Mar 2026 · changelog",
         .88, u1),
        ("2", "Hiring a backend engineer, posted 6d ago", "paylark.example · 4 Mar 2026 · careers",
         .8, u2),
    ]
    for i, (num, head, meta, conf, when) in enumerate(facts):
        y = ey + 44 + i * 56
        b.append(rect(cx + 14, y, cw - 28, 48, fill=c["accent_wash"], r=8, cls="fade",
                      style=delay(when)))
        b.append(rect(cx + 14, y + 8, 3, 32, fill=c["accent"], r=1.5, cls="fade",
                      style=delay(when)))
        b.append(t(cx + 32, y + 20, num, size=12, fill="accent", font="mono", weight=700, c=c))
        b.append(t(cx + 52, y + 20, head, size=13.5, c=c))
        b.append(t(cx + 52, y + 37, meta, size=11.5, fill="t3", font="mono", c=c))
        b.append(rect(cx + cw - 104, y + 22, 72, 3, fill=c["border2"], r=1.5))
        b.append(rect(cx + cw - 104, y + 22, 72 * conf, 3, fill=c["accent"], r=1.5, cls="grow",
                      style=delay(when + .2)))

    # The checks, as the fixture reports them: one refuses.
    gy = cy + ch - 34
    b.append(line(cx, gy - 30, cx + cw, gy - 30, c["border"]))
    b.append(t(cx + 24, gy + 5, "Checks", size=13.5, weight=600, c=c))
    p, w = pill(cx + 84, gy - 11, "1 failed", c, size=11, h=22, fg="danger", bg="danger_wash",
                stroke="danger_wash", cls="pop", style=delay(3.7))
    b.append(p)
    gx = cx + 164
    for i, (code, state) in enumerate((("G1", "ok"), ("G2", "ok"), ("G3", "t3"), ("G4", "t3"),
                                       ("G5", "ok"), ("G6", "danger"), ("G7", "ok"),
                                       ("G8", "skip"))):
        chip = rect(gx, gy - 11, 41, 22, fill=c["surface2"], stroke=c["border"], r=6)
        if state == "skip":
            chip += dot(gx + 11, gy, 3.2, "none", stroke=c["t3"], sw=1.3)
        else:
            chip += dot(gx + 11, gy, 3.6, c[state])
        chip += t(gx + 19, gy + 4, code, size=11, fill="t2", font="mono", c=c)
        b.append(g(chip, cls="pop", style=delay(2.75 + i * .11)))
        gx += 46

    b.append(t(cx + cw, H - 22, "the letter the review screen is tested with · fixture data",
               size=11.5, fill="t3", font="mono", anchor="end", c=c, cls="fade",
               style=delay(1.3)))
    return frame(W, H, c, "".join(b),
                 "InReach: a cold email that can prove every sentence it writes", breathe=True)


# --------------------------------------------------------------------------- 2 · anatomy

def anatomy(c):
    W, H = 1280, 560
    b = heading(("the anatomy of one sentence",
                 "A sentence is written only if something it can point to exists."), c)

    # Column 1: the sentence and its claim span.
    x, y, w, h = 56, 132, 340, 300
    b.append(g(glass(x, y, w, h, c, r=12), cls="rise", style=delay(.15)))
    b.append(t(x + 20, y + 32, "draft_sentence", size=12.5, fill="t3", font="mono", c=c))
    b.append(t(x + w - 20, y + 32, "ordinal 0", size=12, fill="t3", font="mono", anchor="end", c=c))
    b.append(rect(x + 12, y + 96, w - 24, 72, fill=c["accent_wash"], r=6, cls="fade",
                  style=delay(.9)))
    b.append(t(x + 20, y + 84, "Hi Aditi — saw you", size=21, font="serif", c=c,
               length=width("Hi Aditi — saw you", 21, "serif")))
    for i, s in enumerate(("moved billing off Stripe", "to Razorpay in March")):
        yy = y + 118 + i * 34
        wl = width(s, 21, "serif")
        b.append(t(x + 20, yy, s, size=21, font="serif", c=c, length=wl))
        b.append(line(x + 20, yy + 6, x + 20 + wl, yy + 6, c["accent"], sw=1.6, draw=True,
                      cls="draw", style=delay(.6 + i * .25)))
    b.append(t(x + 20 + width("to Razorpay in March", 21, "serif") + 1, y + 152, ".", size=21,
               font="serif", c=c))
    b.append(t(x + 20, y + 214, "draft_binding", size=12.5, fill="t3", font="mono", c=c))
    for i, (k, v) in enumerate((("span_start", "19"), ("span_end", "64"),
                                ("fact_id", "9f3c…a41e"))):
        yy = y + 240 + i * 20
        b.append(t(x + 20, yy, k, size=12.5, fill="t2", font="mono", c=c))
        b.append(t(x + 130, yy, v, size=12.5, fill="accent" if k == "fact_id" else "t1",
                   font="mono", c=c))

    def link(xa, label, col, marker, start):
        d = f"M{xa + 8},{y + 150} L{xa + 62},{y + 150}"
        b.append(path(d, c[col], marker=marker, dash="5 5", cls="march"))
        b.append(packet(d, c, start=start, dur=2.2, fill=col, r=3.5))
        b.append(t(xa + 35, y + 138, label, size=11.5, fill="t3", font="mono", anchor="middle",
                   c=c))

    link(x + w, "binds", "accent", "a-accent", 1.2)

    # Column 2: the ledger row.
    x2, w2 = 470, 430
    b.append(g(glass(x2, y, w2, h, c, r=12), cls="rise", style=delay(.3)))
    b.append(t(x2 + 20, y + 32, "fact", size=12.5, fill="t3", font="mono", c=c))
    p, pw = pill(0, 0, "append-only", c, size=11.5, h=22, fg="ok", bg="ok_wash", stroke="ok_wash")
    b.append(f'<g transform="translate({x2 + w2 - 20 - pw},{y + 16})">{p}</g>')
    fields = [
        ("fact_id", "sha256(predicate|subject|object|source)", "accent"),
        ("subject_id", "→ entity · Paylark", "t1"),
        ("predicate", "migrated_payments", "t1"),
        ("object_json", '{"from": "Stripe", "to": "Razorpay"}', "t1"),
        ("valid_from", "2026-03-09", "t1"),
        ("source_id", "→ paylark.example/changelog", "t1"),
        ("evidence_span", "“…moved billing from Stripe to…”", "t1"),
        ("evidence_hash", "sha256 of that span", "t1"),
        ("retracted_at", "null · the only column ever set", "warn"),
    ]
    for i, (k, v, col) in enumerate(fields):
        yy = y + 66 + i * 26
        row = ""
        if i % 2 == 0:
            row += rect(x2 + 10, yy - 17, w2 - 20, 25, fill=c["surface2"], r=4)
        row += t(x2 + 20, yy, k, size=12.5, fill="t2", font="mono", c=c)
        row += t(x2 + 140, yy, v, size=12.5, fill=col, font="mono", c=c)
        b.append(g(row, cls="fade", style=delay(.5 + i * .07)))

    link(x2 + w2, "is read by", "t3", "a-t3", 2.0)

    # Column 3: what reads it, and what happens without it.
    x3, w3 = 974, 250
    for i, (head, l1, l2) in enumerate((
        ("G5 · fact currency", "re-read from the ledger", "at approve time"),
        ("G6 · entailment", "does the fact support", "the sentence?"),
        ("G7 · swap test", "would this read the same", "to anyone else?"),
    )):
        yy = y + i * 82
        card = glass(x3, yy, w3, 70, c, r=12) + dot(x3 + 20, yy + 25, 4, c["ok"])
        card += t(x3 + 34, yy + 30, head, size=14, weight=600, c=c)
        card += t(x3 + 34, yy + 50, l1, size=12.5, fill="t2", c=c)
        card += t(x3 + 34, yy + 65, l2, size=12.5, fill="t2", c=c)
        b.append(g(card, cls="rise", style=delay(.6 + i * .12)))
    yy = y + 246
    b.append(g(rect(x3, yy, w3, 54, fill=c["danger_wash"], stroke=c["danger_wash"], r=12)
               + t(x3 + 18, yy + 23, "no binding", size=14, weight=600, fill="danger", c=c)
               + t(x3 + 18, yy + 42, "→ the sentence is not written", size=12.5, fill="t2", c=c),
               cls="rise", style=delay(1.0)))

    fy = 470
    b.append(line(56, fy, W - 56, fy, c["border"]))
    b.append(t(56, fy + 36, "·  fact_id is a content hash, so the same fact re-ingested is the same row",
               size=13, fill="t3", font="mono", c=c))
    b.append(t(56, fy + 60,
               "·  an entity merge is resolved when it is read · no fact is re-pointed, so a split is free",
               size=13, fill="t3", font="mono", c=c))
    return frame(W, H, c, "".join(b),
                 "The anatomy of one sentence: draft_sentence, draft_binding, fact, and the gates that read it")


# --------------------------------------------------------------------------- 3 · pipeline

def pipeline(c):
    W, H = 1280, 540
    b = heading(("what happens to one founder", "Six stages. None of them calls the next."), c)

    stages = [
        ("Ingest", ["DPIIT · YC · MCA", "company RSS"], ["company", "fact"]),
        ("Resolve", ["entity resolution,", "email waterfall"], ["er_decision", "email_candidate"]),
        ("Rank", ["your profile; hybrid", "retrieval, rerank, MMR"], ["candidate_score"]),
        ("Generate", ["compose from facts,", "then gates G1–G8"], ["draft", "gate_result"]),
        ("Review", ["a person approves,", "holds or rewrites"], ["outbox"]),
        ("Send · reply", ["window, warmup, cap;", "replies classified"], ["message", "thread"]),
    ]
    n_, gap, top, bh = len(stages), 22, 140, 196
    bw = (W - 112 - gap * (n_ - 1)) / n_
    cycle = 0.6 * n_
    for i, (name, desc, tables) in enumerate(stages):
        x = 56 + i * (bw + gap)
        human = name == "Review"
        card = glass(x, top, bw, bh, c, r=12, fill="accent_wash" if human else "glass",
                     stroke="accent" if human else "border", lift=not human)
        card += dot(x + 30, top + 30, 13, c["accent"] if human else c["surface2"],
                    stroke=c["accent"] if human else c["border2"], sw=1)
        card += t(x + 30, top + 34.5, str(i + 1), size=12.5, weight=700, anchor="middle",
                  fill="accent_ink" if human else "t2", font="mono", c=c)
        card += t(x + 52, top + 35.5, name, size=16.5, weight=600, c=c)
        for j, d in enumerate(desc):
            card += t(x + 18, top + 74 + j * 20, d, size=13, fill="t2", c=c)
        card += line(x + 18, top + 120, x + bw - 18, top + 120, c["border2"], dash="2 4")
        card += t(x + 18, top + 143, "WRITES", size=10.5, fill="t3", font="mono", ls=1.4, c=c)
        for j, tb in enumerate(tables):
            card += t(x + 18, top + 164 + j * 18, tb, size=12.5, fill="t1" if human else "accent",
                      font="mono", c=c)
        b.append(g(card, cls="rise", style=delay(.15 + i * .08)))
        # The relay: each stage lights in turn, as the row it wrote is claimed.
        b.append(rect(x - 1.5, top - 1.5, bw + 3, bh + 3, stroke=c["accent"], sw=1.6, r=13.5,
                      cls="blink motion",
                      style=f"animation-duration:{n(cycle)}s;{delay(1.2 + i * .6)}"))
        if i < n_ - 1:
            ax = x + bw + 3
            b.append(path(f"M{n(ax)},{top + bh / 2} L{n(ax + gap - 6)},{top + bh / 2}", c["t3"],
                          marker="a-t3"))

    # The reply loop, back to the ledger.
    x_last = 56 + (n_ - 1) * (bw + gap) + bw / 2
    x_first = 56 + bw / 2
    ly, ry = top + bh, top + bh + 56
    loop = (f"M{n(x_last)},{ly + 4} L{n(x_last)},{ry - 14} Q{n(x_last)},{ry} {n(x_last - 14)},{ry} "
            f"L{n(x_first + 14)},{ry} Q{n(x_first)},{ry} {n(x_first)},{ry - 14} L{n(x_first)},{ly + 10}")
    b.append(path(loop, c["accent"], dash="5 5", marker="a-accent", cls="march"))
    b.append(packet(loop, c, start=1.2 + 0.6 * (n_ - 1), dur=cycle))
    label = "a referral in a reply becomes facts, then a new warranted draft"
    lw = len(label) * 13 * 0.6 + 28
    b.append(rect(W / 2 - lw / 2, ry - 13, lw, 26, fill=c["surface"], stroke=c["border"], r=13))
    b.append(t(W / 2, ry + 4.5, label, size=13, fill="accent", font="mono", anchor="middle", c=c))

    # The queue underneath every stage.
    qy = 444
    q = glass(56, qy, W - 112, 64, c, r=12, fill="surface2")
    q += t(80, qy + 28, "work_item", size=14, weight=700, font="mono", c=c)
    q += t(80, qy + 49, "FOR UPDATE SKIP LOCKED · lease · attempts · budget", size=12.5,
           fill="t3", font="mono", c=c)
    q += t(W - 80, qy + 28, "every stage writes rows; nothing is held in memory between stages",
           size=13, fill="t2", anchor="end", c=c)
    q += t(W - 80, qy + 49, "one scheduled POST /tick claims them, and returns inside its budget",
           size=13, fill="t2", anchor="end", c=c)
    b.append(g(q, cls="rise", style=delay(.7)))
    return frame(W, H, c, "".join(b),
                 "The InReach pipeline: ingest, resolve, rank, generate, review, send and reply")


# --------------------------------------------------------------------------- 4 · gates

def gates(c):
    W, H = 1280, 720
    b = heading(("the gate stack", "A gate may refuse. No gate may rewrite."), c,
                "What each gate does in a default checkout, as GET /health reports it.")

    rows = [
        ("G1", "Structural", "length, shape, a real ask", "decides", "ok", ""),
        ("G2", "Phrase blocklist", "blocklist@v7 · the tells", "decides", "ok", ""),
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
    step, cycle = .55, .55 * len(rows) + 1.6
    b.append(rect(96, top - 4, 18, len(rows) * rh + 8, fill=c["surface2"], stroke=c["border"], r=9))
    b.append(t(105, top - 16, "draft", size=12, fill="t2", font="mono", anchor="middle", c=c))
    for i, (code, name, ask, verdict, col, note) in enumerate(rows):
        y = top + i * rh
        row = glass(x, y + 4, rw, rh - 8, c, r=10, lift=False)
        row += line(114, y + rh / 2, x, y + rh / 2, c["border2"])
        row += dot(105, y + rh / 2, 4, c[col])
        row += t(x + 18, y + 30.5, code, size=14, weight=700, fill="t2", font="mono", c=c)
        row += t(x + 60, y + 30.5, name, size=15, weight=600, c=c)
        row += t(x + 210, y + 30.5, ask, size=13.5, fill="t2", c=c)
        wash = {"ok": "ok_wash", "warn": "warn_wash", "t3": "surface2"}[col]
        p, pw = pill(x + 430, y + 13, verdict, c, size=11.5, h=24, fg=col, bg=wash, stroke=wash)
        row += p
        if note:
            row += t(x + 430 + pw + 12, y + 30, note, size=11.5, fill="t3", font="mono", c=c)
        b.append(g(row, cls="rise", style=delay(.2 + i * .06)))
        # Each gate reads the draft as it passes.
        b.append(rect(x - 1, y + 3, rw + 2, rh - 6, stroke=c[col], sw=1.6, r=11, cls="blink motion",
                      style=f"animation-duration:{n(cycle)}s;{delay(1.2 + i * step)}"))

    # The draft itself, travelling the rail.
    ey = top + len(rows) * rh + 4
    rail = f"M105,{top - 2} L105,{ey + 30}"
    b.append(f'<circle r="7" fill="{c["accent"]}" stroke="{c["bg"]}" stroke-width="2" '
             f"class=\"pk motion\" style=\"offset-path:path('{rail}');animation-duration:{n(cycle)}s;"
             f'animation-delay:1s;animation-timing-function:linear"/>')

    b.append(path(f"M105,{ey} L105,{ey + 34}", c["t3"], marker="a-t3"))
    b.append(g(rect(56, ey + 40, 300, 54, fill=c["ok_wash"], stroke=c["ok_wash"], r=12)
               + t(76, ey + 63, "every deciding gate passes", size=14, weight=600, fill="ok", c=c)
               + t(76, ey + 82, "→ the review queue, with every number", size=12.5, fill="t2", c=c),
               cls="rise", style=delay(.8)))
    lx = 392
    for col, label in (("ok", "decides"), ("warn", "weaker than documented, and says so"),
                       ("t3", "telemetry only")):
        b.append(dot(lx, ey + 67, 4, c[col]))
        b.append(t(lx + 12, ey + 71.5, label, size=12.5, fill="t2", c=c))
        lx += 12 + width(label, 12.5) + 30

    # Right column: the rule.
    rx, rw2 = 960, 264
    side = glass(rx, top + 4, rw2, 392, c, r=12)
    side += t(rx + 22, top + 38, "On any rejection", size=15, weight=600, c=c)
    for i, (h1, s1, s2) in enumerate((
        ("regenerate", "from the same facts,", "never edited into compliance"),
        ("or hold", "for a person, with the", "failing gate's number"),
    )):
        yy = top + 76 + i * 78
        side += rect(rx + 22, yy - 16, 3, 54, fill=c["danger"], r=1.5)
        side += t(rx + 38, yy, h1, size=14, weight=600, fill="danger", c=c)
        side += t(rx + 38, yy + 20, s1, size=12.5, fill="t2", c=c)
        side += t(rx + 38, yy + 37, s2, size=12.5, fill="t2", c=c)
    side += line(rx + 22, top + 236, rx + rw2 - 22, top + 236, c["border"])
    for i, s in enumerate(("A letter softened until", "it passed is a letter", "nobody checked.")):
        side += t(rx + 22, top + 272 + i * 28, s, size=19, font="serif", italic=True, c=c)
    b.append(g(side, cls="rise", style=delay(.5)))
    return frame(W, H, c, "".join(b), "The eight generation gates and what each does by default")


# --------------------------------------------------------------------------- 5 · numbers

NUMBERS = [
    ("12", "milestones closed", "M0–M11, each with an exit report"),
    ("1,493", "backend tests", "against a real Postgres, no DB mocks"),
    ("128", "client tests", "plus a five-rule design gate"),
    ("38", "tables", "13 forward-only migrations, frozen"),
    ("8", "generation gates", "a gate may refuse; none may rewrite"),
    ("7 / 9", "screens built", "both themes, zero axe violations"),
    ("4", "public sources", "DPIIT · YC · MCA · company RSS"),
    ("0", "emails ever sent", "SEND_ENABLED is off by default"),
]


def numbers(c):
    W, H = 1280, 300
    b = []
    cols, gap, pad = 4, 14, 24
    tw = (W - pad * 2 - gap * (cols - 1)) / cols
    th = (H - pad * 2 - gap) / 2
    for i, (num, label, sub) in enumerate(NUMBERS):
        r, k = divmod(i, cols)
        x, y = pad + k * (tw + gap), pad + r * (th + gap)
        last = num == "0"
        tile = glass(x, y, tw, th, c, r=12, fill="accent_wash" if last else "glass",
                     stroke="accent" if last else "border", lift=False)
        tile += t(x + 22, y + 56, num, size=40, weight=700, ls=-1, fill="accent" if last else "t1",
                  c=c)
        tile += t(x + 22, y + 84, label, size=15, weight=600, c=c)
        tile += t(x + 22, y + 106, sub, size=12.5, fill="t3", c=c)
        b.append(g(tile, cls="rise", style=delay(.05 + i * .07)))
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
        return (f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(r)}" fill="{c["bg"]}" stroke="{col}" '
                f'stroke-width="1.8" stroke-dasharray="3 3"/>')
    ring = f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(r)}" fill="{c["bg"]}" stroke="{col}" stroke-width="1.8"/>'
    if st == "limit":
        return ring + f'<path d="M{n(x)},{n(y - r)} A{n(r)},{n(r)} 0 0 1 {n(x)},{n(y + r)} Z" fill="{col}"/>'
    return ring + dot(x, y, r * 0.32, col)


def milestones(c):
    W, H = 1280, 360
    b = heading(("twelve milestones closed",
                 "Each exit report leads with what it could not establish."), c)
    ms = [
        ("M0", "Foundations", "", "pass"), ("M1", "Data", "", "limit"),
        ("M2", "Founder", "emails", "limit"), ("M3", "Retrieval", "", "unrun"),
        ("M4", "Account", "layer", "limit"), ("M5", "Profile", "intake", "pass"),
        ("M6", "Generation", "", "unrun"), ("M7", "Review", "interface", "unrun"),
        ("M8", "Delivery", "", "false"), ("M9", "Replies", "", "pass"),
        ("M10", "Operate", "", "limit"), ("M11", "Perimeter", "& deploy", "limit"),
    ]
    x0, x1, y = 104, W - 104, 176
    step = (x1 - x0) / (len(ms) - 1)
    # The last segment is dashed only while the last milestone is still open.
    solid_to = x1 - step if ms[-1][3] == "open" else x1
    b.append(line(x0, y, solid_to, y, c["border2"], sw=2, draw=True, cls="draw",
                  style="animation-duration:2.2s;" + delay(.2)))
    if solid_to < x1:
        b.append(line(solid_to, y, x1, y, c["border2"], sw=2, dash="3 5", cls="fade",
                      style=delay(2.2)))
    for i, (code, name, sub, st) in enumerate(ms):
        x = x0 + i * step
        b.append(g(marker(x, y, 10, st, c), cls="pop", style=delay(.25 + i * .18)))
        lab = t(x, y - 24, code, size=13, weight=700, font="mono", anchor="middle", c=c)
        lab += t(x, y + 36, name, size=13, fill="t2", anchor="middle", c=c)
        if sub:
            lab += t(x, y + 54, sub, size=13, fill="t2", anchor="middle", c=c)
        b.append(g(lab, cls="fade", style=delay(.3 + i * .18)))

    ly = 304
    b.append(line(56, ly - 36, W - 56, ly - 36, c["border"]))
    lx = 56
    for st, (_, label) in STATES.items():
        b.append(marker(lx + 8, ly, 7, st, c))
        b.append(t(lx + 24, ly + 4.5, label, size=13, fill="t2", c=c))
        lx += 24 + width(label, 13) + 36
    return frame(W, H, c, "".join(b), "Milestones M0 to M11 and how each exit test ended")


# --------------------------------------------------------------------------- 7 · the film

def film(c):
    # The still that stands in for the moving trailer when a reader has asked
    # for less motion, and the poster wherever an animated image cannot play.
    W, H = 1280, 300
    b = []
    b.append(glass(24, 24, 420, 252, c, r=12))
    for i, s in enumerate(("Hi Aditi — saw you", "moved billing off Stripe", "to Razorpay in March.")):
        b.append(t(56, 80 + i * 30, s, size=20, font="serif", fill="t2", c=c))
    b.append(line(56, 115, 268, 115, c["accent"], sw=1.6))
    b.append(line(56, 145, 244, 145, c["accent"], sw=1.6))
    b.append(dot(234, 212, 32, c["accent"]))
    b.append(f'<path d="M226,197 L249,212 L226,227 Z" fill="{c["accent_ink"]}"/>')
    p, w = pill(0, 0, "1:21", c, size=12, h=24, bg="glass")
    b.append(f'<g transform="translate({444 - 16 - w},{276 - 16 - 24})">{p}</g>')

    x = 492
    b.append(eyebrow(x, 76, "the launch film · 81 seconds", c))
    b.append(t(x, 122, "The sentence that proves itself.", size=34, font="serif", c=c))
    for i, s in enumerate((
        "One cold email, from a wall of identical ones to a letter where every",
        "line has a source and a person approved it before anything was sent.",
    )):
        b.append(t(x, 162 + i * 25, s, size=16, fill="t2", c=c))
    p, w = pill(x, 222, "▶  Watch on YouTube", c, size=13, h=32, fg="accent_ink", bg="accent",
                stroke="accent", pad=16)
    b.append(p)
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
    cyc = 4.0

    sx, sw_, sh = 56, 214, 112
    sy = top + 70
    s = glass(sx, sy, sw_, sh, c, r=12)
    s += t(sx + 20, sy + 32, "Scheduler", size=16, weight=600, c=c)
    for i, ln in enumerate(("GitHub Actions cron in", "production; the compose", "ticker locally")):
        s += t(sx + 20, sy + 58 + i * 18, ln, size=13, fill="t2", c=c)
    b.append(g(s, cls="rise", style=delay(.15)))

    px, pw = 424, 196
    p_ = glass(px, sy, pw, sh, c, r=12, fill="accent_wash", stroke="accent", lift=False)
    p_ += t(px + 20, sy + 32, "Control plane", size=16, weight=600, c=c)
    p_ += t(px + 20, sy + 60, "claims due work, runs it,", size=13, fill="t2", c=c)
    p_ += t(px + 20, sy + 80, "and stops at its budget", size=13, fill="t2", c=c)
    b.append(g(p_, cls="rise", style=delay(.3)))

    call = f"M{sx + sw_ + 6},{sy + 38} L{px - 8},{sy + 38}"
    b.append(path(call, c["accent"], marker="a-accent"))
    b.append(packet(call, c, start=.6, dur=cyc))
    b.append(t((sx + sw_ + px) / 2, sy + 28, "POST /tick", size=11.5, fill="accent",
               font="mono", anchor="middle", c=c))
    b.append(path(f"M{px - 6},{sy + 80} L{sx + sw_ + 8},{sy + 80}", c["t3"], dash="4 4",
                  marker="a-t3"))
    b.append(t((sx + sw_ + px) / 2, sy + 100, "returns inside", size=11.5, fill="t3",
               font="mono", anchor="middle", c=c))
    b.append(t((sx + sw_ + px) / 2, sy + 115, "budget_ms", size=11.5, fill="t3",
               font="mono", anchor="middle", c=c))

    # work_item, drawn as the table it is.
    wx, ww = 704, 236
    wy, wh = sy - 6, sh + 12
    e = 12
    q = (f'<path d="M{wx},{wy + e} L{wx},{wy + wh - e} A{ww / 2},{e} 0 0 0 {wx + ww},{wy + wh - e} '
         f'L{wx + ww},{wy + e}" fill="{c["surface2"]}" stroke="{c["border2"]}"/>'
         f'<ellipse cx="{wx + ww / 2}" cy="{wy + e}" rx="{ww / 2}" ry="{e}" '
         f'fill="{c["surface"]}" stroke="{c["border2"]}"/>')
    q += t(wx + ww / 2, wy + 52, "work_item", size=16, weight=700, font="mono", anchor="middle", c=c)
    q += t(wx + ww / 2, wy + 76, "FOR UPDATE SKIP LOCKED", size=12, fill="t2", font="mono",
           anchor="middle", c=c)
    q += t(wx + ww / 2, wy + 96, "lease · attempts · budget", size=12, fill="t3", font="mono",
           anchor="middle", c=c)
    b.append(g(q, cls="rise", style=delay(.45)))
    claim = f"M{px + pw + 6},{sy + sh / 2} L{wx - 8},{sy + sh / 2}"
    b.append(path(claim, c["t3"], marker="a-t3"))
    b.append(packet(claim, c, start=1.4, dur=cyc, fill="t2"))
    b.append(t((px + pw + wx) / 2, sy + sh / 2 - 10, "claims", size=11.5, fill="t3",
               font="mono", anchor="middle", c=c))

    hx, hw, hh, gap = 1012, 212, 40, 12
    handlers = ("ingest · resolve", "embed · score", "generate · gate",
                "send · poll · reply", "retain · erase · alert")
    hy0 = sy + sh / 2 - (len(handlers) * hh + (len(handlers) - 1) * gap) / 2
    for i, name in enumerate(handlers):
        hy = hy0 + i * (hh + gap)
        b.append(g(glass(hx, hy, hw, hh, c, r=10, lift=False)
                   + t(hx + 16, hy + 25.5, name, size=13.5, c=c), cls="rise",
                   style=delay(.6 + i * .07)))
        fan = (f"M{wx + ww + 4},{sy + sh / 2} C{wx + ww + 36},{sy + sh / 2} "
               f"{hx - 36},{hy + hh / 2} {hx - 6},{hy + hh / 2}")
        b.append(path(fan, c["border2"], sw=1.3, marker="a-t3"))
        b.append(packet(fan, c, start=2.0 + i * .08, dur=cyc, r=3.2))

    by = hy0 + len(handlers) * (hh + gap) + 8
    back = (f"M{hx + hw / 2},{hy0 + len(handlers) * (hh + gap) - gap + 4} L{hx + hw / 2},{by} "
            f"L{wx + ww / 2 + 10},{by} Q{wx + ww / 2},{by} {wx + ww / 2},{by - 10} "
            f"L{wx + ww / 2},{wy + wh + 8}")
    b.append(path(back, c["accent"], dash="5 5", marker="a-accent", cls="march"))
    b.append(packet(back, c, start=2.8, dur=cyc))
    mid = (wx + ww / 2 + hx + hw / 2) / 2
    b.append(rect(mid - 82, by - 12, 164, 24, fill=c["surface"], stroke=c["border"], r=12))
    b.append(t(mid, by + 4.5, "new rows, not calls", size=12.5, fill="accent", font="mono",
               anchor="middle", c=c))

    b.append(t(56, H - 30, "So a tick returns inside its budget whether the queue is empty or holds "
               "a hundred thousand rows, and production needs no always-on worker.",
               size=13.5, fill="t2", c=c))
    return frame(W, H, c, "".join(b),
                 "One rule: a scheduler calls POST /tick, which claims work_item rows for five handlers "
                 "whose output is new rows, never a direct call")


# --------------------------------------------------------------------------- 9 · the stack

def compose_stack(c):
    """What `docker compose up` starts, in the order it starts it."""
    W, H = 1280, 560
    b = heading(("what docker compose up starts",
                 "Seven services, one command, nothing to install but Docker."), c,
                "Started in dependency order. Two of them run once and exit.")

    def card(x, y, w, h, name, lines, port=None, once=False, accent=False, start=0.0):
        body = glass(x, y, w, h, c, r=12, fill="accent_wash" if accent else "glass",
                     stroke="accent" if accent else ("border2" if once else "border"),
                     lift=not once, dash="4 4" if once else None)
        body += t(x + 18, y + 30, name, size=15, weight=700, font="mono", c=c)
        if port:
            p, pw = pill(0, 0, port, c, size=11, h=20, fg="accent", bg="accent_wash",
                         stroke="accent_wash", pad=8)
            body += f'<g transform="translate({n(x + w - 16 - pw)},{y + 14})">{p}</g>'
        if once:
            p, pw = pill(0, 0, "runs once", c, size=11, h=20, fg="t3", bg="surface2", pad=8)
            body += f'<g transform="translate({n(x + w - 16 - pw)},{y + 14})">{p}</g>'
        for i, ln in enumerate(lines):
            body += t(x + 18, y + 56 + i * 19, ln, size=12.5, fill="t2", c=c)
        b.append(g(body, cls="rise", style=delay(start)))

    # db, drawn as the store it is.
    dx, dy, dw, dh, e = 56, 226, 216, 150, 14
    db = (f'<path d="M{dx},{dy + e} L{dx},{dy + dh - e} A{dw / 2},{e} 0 0 0 {dx + dw},{dy + dh - e} '
          f'L{dx + dw},{dy + e}" fill="{c["glass"]}" stroke="{c["border2"]}" filter="url(#lift)"/>'
          f'<ellipse cx="{dx + dw / 2}" cy="{dy + e}" rx="{dw / 2}" ry="{e}" fill="{c["surface"]}" '
          f'stroke="{c["border2"]}"/>')
    db += t(dx + 18, dy + 54, "db", size=15, weight=700, font="mono", c=c)
    p, pw = pill(0, 0, ":55433", c, size=11, h=20, fg="accent", bg="accent_wash",
                 stroke="accent_wash", pad=8)
    db += f'<g transform="translate({n(dx + dw - 16 - pw)},{dy + 38})">{p}</g>'
    for i, ln in enumerate(("Postgres 16", "pgvector · ltree · pg_trgm", "the schema of record")):
        db += t(dx + 18, dy + 80 + i * 19, ln, size=12.5, fill="t2", c=c)
    b.append(g(db, cls="rise", style=delay(.15)))

    card(336, 168, 236, 104, "migrate", ["alembic upgrade head", "13 migrations, forward-only"],
         once=True, start=.35)
    card(336, 330, 236, 104, "seed", ["131 YC companies in India", "and their 251 founders"],
         once=True, start=.55)
    card(636, 168, 252, 104, "api", ["FastAPI · the control plane", "GET /health · every switch"],
         port=":8000", accent=True, start=.55)
    card(636, 330, 252, 104, "ticker", ["POST /tick every 60 s,", "with a 20 s budget"], start=.75)
    card(952, 168, 272, 104, "web", ["the React client,", "Vite with live reload"], port=":5173",
         start=.75)
    card(952, 330, 272, 104, "site", ["the public site; Sign in and", "Get started open the client"],
         port=":4321", start=.95)

    def arrow(d, label=None, lx=0, ly=0, col="t3", mk="a-t3", dash=None, cls=""):
        b.append(path(d, c[col], marker=mk, dash=dash, cls=cls))
        if label:
            b.append(t(lx, ly, label, size=11, fill="t3", font="mono", anchor="middle", c=c))

    arrow(f"M{dx + dw + 6},{dy + 40} C{dx + dw + 34},{dy + 40} 306,220 330,220",
          "healthy", 300, 206)
    arrow("M454,278 L454,324", "completed", 500, 305)
    arrow("M578,220 L630,220", "completed", 604, 206)
    arrow("M762,324 L762,278", "POST /tick", 812, 305, col="accent", mk="a-accent")
    arrow("M946,220 L894,220", "fetch", 920, 206)
    arrow("M1088,324 L1088,278", "links", 1124, 305)
    b.append(packet("M762,324 L762,282", c, start=1.2, dur=2.4))
    b.append(packet("M946,220 L898,220", c, start=1.6, dur=2.4, fill="t2", r=3.2))
    # The api reads and writes the database: the long way round, under everything.
    b.append(path(f"M700,434 L700,470 Q700,484 686,484 L178,484 Q164,484 164,470 L164,{dy + dh + 8}",
                  c["border2"], marker="a-t3", dash="4 4"))
    b.append(t(430, 478, "every stage reads and writes rows here", size=11, fill="t3", font="mono",
               anchor="middle", c=c))

    # The opt-in model.
    ox, oy = 952, 462
    o = glass(ox, oy, 272, 66, c, r=12, fill="surface2", stroke="border2", lift=False, dash="4 4")
    o += t(ox + 18, oy + 26, "--profile local-model", size=12.5, weight=600, font="mono", c=c)
    o += t(ox + 18, oy + 47, "ollama · qwen2.5:7b-instruct, ~4.7 GB", size=12, fill="t2", c=c)
    b.append(g(o, cls="rise", style=delay(1.1)))
    return frame(W, H, c, "".join(b),
                 "What docker compose up starts: db, migrate, seed, api, ticker, web and site, "
                 "with an optional local model")


# --------------------------------------------------------------------------- 10 · the funnel

def funnel(c):
    W, H = 1280, 600
    b = heading(("who is worth a letter",
                 "Retrieval finds candidates. Three equal axes decide the tier."), c,
                "The query is your résumé: its corrected skills and roles, never a guess at them.")

    # Left: retrieval, narrowing.
    lx, lw, top = 56, 560, 152
    b.append(g(glass(lx, top, lw, 404, c, r=14), cls="rise", style=delay(.1)))
    b.append(t(lx + 24, top + 34, "Retrieval", size=15, weight=600, c=c))
    b.append(t(lx + lw - 24, top + 34, "per scoring sweep", size=12, fill="t3", font="mono",
               anchor="end", c=c))
    mid = lx + lw / 2
    stages = [
        (top + 62, "", "", 0, "split"),
        (top + 132, "weighted rank fusion · k 60 · w_lex 0.1", "100", 440, ""),
        (top + 196, "cross-encoder rerank · off by default", "", 400, ""),
        (top + 260, "MMR · λ 0.7 · no two of a kind", "", 340, ""),
        (top + 324, "companies, each with its trace", "60", 310, "out"),
    ]
    prev = None
    for i, (y, label, count, w, kind) in enumerate(stages):
        start = .3 + i * .22
        if kind == "split":
            for j, (lab, cnt) in enumerate((("lexical · ts_rank_cd", "200"),
                                            ("dense · pgvector", "200"))):
                bx = mid - 246 + j * 256
                bar = rect(bx, y, 236, 40, fill=c["surface2"], stroke=c["border"], r=10)
                bar += t(bx + 16, y + 25, lab, size=12.5, font="mono", fill="t2", c=c)
                bar += t(bx + 220, y + 25.5, cnt, size=14, weight=700, font="mono", anchor="end",
                         c=c)
                b.append(g(bar, cls="rise", style=delay(start)))
            prev = (mid - 246, mid + 246, y + 40)
            continue
        if prev:
            pl, pr, py = prev
            b.append(f'<path d="M{n(pl + 10)},{n(py)} L{n(pr - 10)},{n(py)} '
                     f'L{n(mid + w / 2 - 10)},{n(y)} L{n(mid - w / 2 + 10)},{n(y)} Z" '
                     f'fill="{c["accent_wash"]}" class="fade" style="{delay(start)}"/>')
        out = kind == "out"
        bar = rect(mid - w / 2, y, w, 40, fill=c["accent"] if out else c["surface2"],
                   stroke=c["accent"] if out else c["border"], r=10)
        fg = "accent_ink" if out else "t2"
        if count:
            bar += t(mid - w / 2 + 16, y + 25.5, count, size=14, weight=700, font="mono",
                     fill="accent_ink" if out else "t1", c=c)
            bar += t(mid - w / 2 + 16 + width(count, 14, "mono") + 10, y + 25, label, size=12.5,
                     font="mono", fill=fg, c=c)
        else:
            bar += t(mid, y + 25, label, size=12.5, font="mono", fill=fg, anchor="middle", c=c)
        b.append(g(bar, cls="rise", style=delay(start)))
        prev = (mid - w / 2, mid + w / 2, y + 40)
    for i in range(4):
        x0 = mid - 120 + i * 80
        b.append(packet(f"M{n(x0)},{top + 104} L{n((x0 + mid) / 2)},{top + 300} L{n(mid)},{top + 350}",
                        c, start=1.4 + i * .7, dur=2.8, r=3))

    # Right: scoring, on the fixture's strongest row.
    rx, rw = 664, 560
    b.append(g(glass(rx, top, rw, 404, c, r=14), cls="rise", style=delay(.25)))
    b.append(t(rx + 24, top + 34, "Scoring", size=15, weight=600, c=c))
    b.append(t(rx + rw - 24, top + 34, "Aditi Rao · Paylark · fixture", size=12, fill="t3",
               font="mono", anchor="end", c=c))
    axes = [("fit", .81, "same Go and Postgres stack"),
            ("warrant", .74, "raised seed three weeks ago"),
            ("receptivity", .69, "hiring a backend engineer")]
    for i, (name, v, why) in enumerate(axes):
        y = top + 74 + i * 52
        b.append(t(rx + 24, y, name, size=13.5, weight=600, c=c))
        b.append(t(rx + 150, y, why, size=12.5, fill="t2", c=c))
        b.append(t(rx + rw - 24, y, f"{v:.2f}", size=13, font="mono", anchor="end", c=c))
        b.append(rect(rx + 24, y + 12, rw - 48, 4, fill=c["border2"], r=2))
        b.append(rect(rx + 24, y + 12, (rw - 48) * v, 4, fill=c["accent"], r=2, cls="grow",
                      style=delay(1.2 + i * .2)))
    b.append(t(rx + 24, top + 236, "blended, one third each", size=12.5, fill="t3", font="mono",
               c=c))
    b.append(t(rx + rw - 24, top + 236, "0.75", size=16, weight=700, font="mono", anchor="end",
               fill="accent", c=c))

    # The scale and its three bands.
    sx, sw_, sy = rx + 24, rw - 48, top + 270
    bands = [(0, .30, "surface2", "thin evidence"), (.30, .55, "accent_wash", "worth a look"),
             (.55, 1, "accent_line", "strong match")]
    for lo, hi, fill, label in bands:
        b.append(rect(sx + sw_ * lo, sy, sw_ * (hi - lo), 26, fill=c[fill], r=6))
        b.append(t(sx + sw_ * (lo + hi) / 2, sy + 17, label, size=12, fill="t1" if lo else "t2",
                   anchor="middle", c=c))
    for v, lab in ((0, "0"), (.30, "0.30"), (.55, "0.55"), (1, "1")):
        b.append(t(sx + sw_ * v, sy + 44, lab, size=11, fill="t3", font="mono", anchor="middle",
                   c=c))
    mx = sx + sw_ * .75
    b.append(g(path(f"M{n(mx)},{sy - 4} L{n(mx - 7)},{sy - 14} L{n(mx + 7)},{sy - 14} Z",
                    c["accent"], fill=c["accent"], sw=1), cls="pop", style=delay(2.0)))
    b.append(t(rx + 24, top + 352, "Thin, too, with fewer than two reasons or no address to write to.",
               size=12.5, fill="t2", c=c))
    b.append(t(rx + 24, top + 376, "The middle band is 0.25 wide: four times the 0.058 drift",
               size=12.5, fill="t3", c=c))
    b.append(t(rx + 24, top + 394, "measured between runs, so a tier holds where a rank would not.",
               size=12.5, fill="t3", c=c))
    return frame(W, H, c, "".join(b),
                 "Who is worth a letter: hybrid retrieval narrows to 60 companies, and three equal axes "
                 "place each founder in a tier")


# --------------------------------------------------------------------------- 11 · the waterfall

def waterfall(c):
    W, H = 1280, 640
    b = heading(("finding a founder's address",
                 "Free and zero-risk first. The one rung with a price comes last."), c)

    rungs = [
        ("0", "suppression", "global, checked first: an opt-out outranks the ladder", False),
        ("1", "discovery", "git commits, security.txt, HN, MCA filings", False),
        ("2", "pattern generation", "names expanded, ranked by this domain's history", False),
        ("3", "DNS / MX", "free; a domain with no MX ends here", False),
        ("4", "provider", "decides whether an answer can mean anything", False),
        ("5", "catch-all probe", "a nonsense address first, so a later 250 informs", True),
        ("6", "RCPT TO", "non-catch-all only · never DATA", True),
    ]
    x0, top, rh = 56, 128, 60
    for i, (num, name, what, server) in enumerate(rungs):
        y = top + i * rh
        inset = i * 10
        w = 640 - inset * 2
        x = x0 + inset
        r_ = glass(x, y, w, rh - 10, c, r=12, lift=False,
                   fill="warn_wash" if server else "glass", stroke="border")
        r_ += dot(x + 26, y + 25, 13, c["surface2"], stroke=c["border2"], sw=1)
        r_ += t(x + 26, y + 29.5, num, size=12.5, weight=700, font="mono", anchor="middle",
                fill="t2", c=c)
        r_ += t(x + 52, y + 22, name, size=14, weight=600, c=c)
        r_ += t(x + 52, y + 40, what, size=12, fill="t2", c=c)
        tag = "talks to a mail server" if server else "no mail server"
        p, pw = pill(0, 0, tag, c, size=10.5, h=20, pad=8, fg="warn" if server else "ok",
                     bg="warn_wash" if server else "ok_wash",
                     stroke="warn_wash" if server else "ok_wash")
        r_ += f'<g transform="translate({n(x + w - 14 - pw)},{y + 15})">{p}</g>'
        b.append(g(r_, cls="rise", style=delay(.15 + i * .09)))
    b.append(line(x0 - 22, top + 6, x0 - 22, top + 7 * rh - 16, c["border2"], dash="2 5"))
    b.append(packet(f"M{x0 - 22},{top + 6} L{x0 - 22},{top + 7 * rh - 16}", c, start=1, dur=4.2,
                    r=4.5))

    # Right: the six statuses of record, and what each permits.
    rx, rw = 744, 480
    groups = [
        ("may be sent to", "ok", [("confirmed", "seen in something the founder wrote"),
                                  ("inferred", "a server answered, and its answer means something")]),
        ("drafted, never sent · ADR-0006", "warn", [("guessed", "a name pattern and a live MX, no more")]),
        ("neither", "t3", [("unverifiable", "catch-all, opaque provider, or port 25 closed"),
                           ("suppressed", "an opt-out: checked first, never overwritten"),
                           ("bounced", "the server refused it, or mail hard-bounced")]),
    ]
    y = top
    for gi, (title, col, items) in enumerate(groups):
        h = 34 + len(items) * 44
        box = glass(rx, y, rw, h, c, r=12)
        box += dot(rx + 22, y + 22, 4, c[col])
        box += t(rx + 34, y + 26.5, title, size=12, fill="t2", font="mono", ls=0.4, c=c)
        for j, (status, meaning) in enumerate(items):
            yy = y + 44 + j * 44
            wash = {"ok": "ok_wash", "warn": "warn_wash", "t3": "surface2"}[col]
            p, pw = pill(rx + 22, yy, status, c, size=12, h=24, fg=col, bg=wash, stroke=wash)
            box += p
            box += t(rx + 22 + 128, yy + 16.5, meaning, size=12.5, fill="t2", c=c)
        b.append(g(box, cls="rise", style=delay(.5 + gi * .15)))
        y += h + 14

    b.append(t(56, H - 52, "Measured in M2: 147 of 148 founders ended at guessed. Port 25 is closed "
               "on most networks, and 87 of 100 domains sit on providers that answer every RCPT alike.",
               size=12.5, fill="t2", c=c))
    b.append(t(56, H - 30, "So a letter may be drafted to a guess and is never sent to one; the review "
               "screen says it is a guess before approval can find out.", size=12.5, fill="t3", c=c))
    return frame(W, H, c, "".join(b),
                 "The founder-email waterfall: seven rungs, cheapest first, ending in six statuses "
                 "of which two may be sent to")


# --------------------------------------------------------------------------- 12 · the lifecycle

def lifecycle(c):
    W, H = 1280, 720
    b = heading(("a draft, then a letter",
                 "A person's click is the only bridge. A letter leaves once, or waits for a person."), c)

    def node(x, y, label, col="t2", fill="glass", stroke="border", start=0.0, w=None):
        w = w or width(label, 13, "mono") + 34
        body = rect(x - w / 2, y - 17, w, 34, fill=c[fill], stroke=c[stroke], r=17)
        body += t(x, y + 4.5, label, size=13, font="mono", fill=col, anchor="middle", c=c)
        b.append(g(body, cls="pop", style=delay(start)))
        return w

    def note(x, y, lines_, anchor="start", col="t3"):
        for i, s in enumerate(lines_):
            b.append(t(x, y + i * 16, s, size=11.5, fill=col, font="mono", anchor=anchor, c=c))

    def arr(d, col="t3", mk="a-t3", dash=None, cls=""):
        b.append(path(d, c[col], marker=mk, dash=dash, cls=cls, sw=1.4))

    # Lanes.
    dy, oy = 214, 500
    b.append(g(glass(40, dy - 64, W - 80, 210, c, r=16, fill="glass", lift=False), cls="fade"))
    b.append(g(glass(40, oy - 96, W - 80, 270, c, r=16, fill="glass", lift=False), cls="fade",
               style=delay(.1)))
    b.append(t(64, dy - 38, "DRAFT", size=11.5, fill="t3", font="mono", ls=1.6, c=c))
    b.append(t(64, oy - 70, "OUTBOX", size=11.5, fill="t3", font="mono", ls=1.6, c=c))

    # The draft's states.
    X = dict(generating=150, gating=330, review=520, approved=720, sent=1130)
    node(X["generating"], dy, "generating", start=.2)
    node(X["gating"], dy, "gating", start=.3)
    node(X["review"], dy, "review", col="accent", fill="accent_wash", stroke="accent", start=.4)
    node(X["approved"], dy, "approved", col="t1", start=.5)
    node(X["sent"], dy, "sent", col="ok", fill="ok_wash", stroke="ok_wash", start=.6)
    node(X["gating"], dy + 82, "rejected", col="danger", fill="danger_wash", stroke="danger_wash",
         start=.5)
    node(X["review"], dy + 82, "held", col="warn", fill="warn_wash", stroke="warn_wash", start=.55)
    arr(f"M{X['generating'] + 62},{dy} L{X['gating'] - 44},{dy}")
    arr(f"M{X['gating'] + 44},{dy} L{X['review'] - 44},{dy}", col="ok", mk="a-ok")
    b.append(t((X["gating"] + X["review"]) / 2, dy - 10, "all pass", size=11, fill="ok", font="mono",
               anchor="middle", c=c))
    arr(f"M{X['review'] + 44},{dy} L{X['approved'] - 56},{dy}", col="accent", mk="a-accent")
    b.append(t((X["review"] + X["approved"]) / 2, dy - 10, "Approve & send", size=11, fill="accent",
               font="mono", anchor="middle", c=c))
    # Regenerate, at most twice.
    arr(f"M{X['gating'] - 18},{dy - 18} C{X['gating'] - 30},{dy - 62} {X['gating'] + 30},{dy - 62} "
        f"{X['gating'] + 20},{dy - 20}", dash="4 4")
    b.append(t(X["gating"] + 40, dy - 46, "regenerate, at most twice", size=11, fill="t3", font="mono",
               c=c))
    arr(f"M{X['gating']},{dy + 18} L{X['gating']},{dy + 62}", col="danger", mk="a-danger")
    note(X["gating"] - 186, dy + 112, ["after two regenerations, or the",
                                       "Don't-Send gate on thin evidence"])
    arr(f"M{X['review']},{dy + 18} L{X['review']},{dy + 62}", col="warn", mk="a-warn")
    note(X["review"] + 40, dy + 74, ["Hold, or a fact", "withdrawn since", "the checks ran"])

    # One commit: approval writes the outbox row.
    Q = dict(queued=720, leased=900, out=1120)
    arr(f"M{X['approved']},{dy + 18} L{X['approved']},{oy - 20}", col="accent", mk="a-accent")
    b.append(rect(X["approved"] + 12, dy + 156, 238, 24, fill=c["glass"], stroke=c["border"],
                  r=12))
    b.append(t(X["approved"] + 24, dy + 172, "one commit: draft + outbox row", size=11.5,
               fill="accent", font="mono", c=c))

    node(Q["queued"], oy, "queued", col="t1", start=.7)
    node(Q["leased"], oy, "leased", col="t1", start=.8)
    arr(f"M{Q['queued'] + 40},{oy} L{Q['leased'] - 42},{oy}")
    b.append(t((Q["queued"] + Q["leased"]) / 2, oy - 10, "SKIP LOCKED", size=11, fill="t3",
               font="mono", anchor="middle", c=c))
    arr(f"M{Q['leased'] - 10},{oy + 18} C{Q['leased'] - 30},{oy + 56} {Q['queued'] + 30},{oy + 56} "
        f"{Q['queued'] + 12},{oy + 20}", dash="4 4")
    note((Q["queued"] + Q["leased"]) / 2, oy + 66, ["lease expired, or outside", "the send window"],
         anchor="middle")

    outs = [("sent", "ok", "ok_wash"), ("bounced", "danger", "danger_wash"),
            ("suppressed", "t2", "surface2"), ("failed", "danger", "danger_wash")]
    for i, (lab, col, fill) in enumerate(outs):
        yy = oy - 66 + i * 40
        node(Q["out"], yy, lab, col=col, fill=fill, stroke=fill, start=.9 + i * .06, w=128)
        arr(f"M{Q['leased'] + 42},{oy} C{Q['leased'] + 90},{oy} {Q['out'] - 110},{yy} "
            f"{Q['out'] - 70},{yy}", col="border2")
    node(Q["out"], oy + 104, "uncertain", col="warn", fill="warn_wash", stroke="warn_wash", start=1.2,
         w=128)
    arr(f"M{Q['leased'] + 30},{oy + 16} C{Q['leased'] + 60},{oy + 104} {Q['out'] - 110},{oy + 104} "
        f"{Q['out'] - 70},{oy + 104}", col="warn", mk="a-warn")
    note(Q["out"], oy + 140, ["never retried · a person says", "It arrived, or It did not"],
         col="warn", anchor="middle")
    # Outbox sent marks the draft sent.
    arr(f"M{Q['out']},{oy - 84} L{Q['out']},{dy + 22}", col="ok", mk="a-ok", dash="4 4")

    # Take back: only while queued, and the draft returns to review.
    node(Q["queued"] - 210, oy + 96, "withdrawn", col="t2", fill="surface2", stroke="border2",
         start=1.0)
    arr(f"M{Q['queued'] - 40},{oy + 10} C{Q['queued'] - 90},{oy + 40} {Q['queued'] - 170},{oy + 60} "
        f"{Q['queued'] - 200},{oy + 78}")
    note(Q["queued"] - 236, oy + 46, ["Take back, only while queued"], anchor="end")
    arr(f"M{Q['queued'] - 270},{oy + 96} L{X['review'] - 70},{oy + 96} Q{X['review'] - 120},{oy + 96} "
        f"{X['review'] - 120},{oy + 80} L{X['review'] - 120},{dy + 40} Q{X['review'] - 120},{dy + 20} "
        f"{X['review'] - 40},{dy + 12}", dash="4 4")
    note(X["review"] - 260, oy + 96 + 30, ["the draft returns to review;",
                                           "approving again revives the row"])

    # One letter's way through, on a loop.
    trip = (f"M{X['review']},{dy} L{X['approved']},{dy} L{X['approved']},{oy} L{Q['leased']},{oy} "
            f"C{Q['leased'] + 90},{oy} {Q['out'] - 110},{oy - 66} {Q['out']},{oy - 66}")
    b.append(packet(trip, c, start=1.6, dur=5, r=5))
    return frame(W, H, c, "".join(b),
                 "Draft and outbox states: approval is one commit that writes the outbox row; a letter "
                 "is sent once, or held as uncertain for a person")


DIAGRAMS = {
    "hero": hero, "numbers": numbers, "film": film, "anatomy": anatomy,
    "pipeline": pipeline, "tick": tick, "gates": gates, "milestones": milestones,
    "stack": compose_stack, "funnel": funnel, "waterfall": waterfall, "lifecycle": lifecycle,
}


def main() -> None:
    for name, fn in DIAGRAMS.items():
        for theme_name, c in THEMES.items():
            (HERE / f"{name}-{theme_name}.svg").write_text(fn(c), encoding="utf-8")
            print(f"wrote {name}-{theme_name}.svg")


if __name__ == "__main__":
    main()
