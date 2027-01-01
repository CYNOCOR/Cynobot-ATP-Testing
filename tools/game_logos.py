"""Draws the game logos in cyno/web/chest/play/. The letters are outlines, so every computer shows
them the same with no font installed. Letters: Inter Display and Funnel Display (SIL Open Font License).

  python tools/game_logos.py <folder with the two fonts>      (needs fonttools)
"""

import math
import sys
from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

OUT = Path(__file__).resolve().parent.parent / "cyno" / "web" / "chest" / "play"
FONTS = Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / "Library" / "Fonts")
ITALIC = TTFont(FONTS / "InterDisplay-BlackItalic.otf")
BLACK = TTFont(FONTS / "InterDisplay-Black.otf")
FUNNEL = instantiateVariableFont(TTFont(FONTS / "FunnelDisplay[wght].ttf"), {"wght": 800})
n = lambda v: f"{v:.1f}".rstrip("0").rstrip(".")


def glyph(font, ch, size, x, y, tilt=0.0):
    """One letter's outline with its left edge at x and its feet at y. Returns (path, ink width)."""
    gs, name = font.getGlyphSet(), font.getBestCmap()[ord(ch)]
    box = BoundsPen(gs)
    gs[name].draw(box)
    x0, y0, x1, y1 = box.bounds
    k = size / font["OS/2"].sCapHeight
    c, s = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    cx, cy = x + (x1 - x0) * k / 2, y - my * k
    pen = SVGPathPen(gs, ntos=n)
    gs[name].draw(TransformPen(pen, (k * c, k * s, k * s, -k * c, cx - (mx * c + my * s) * k, cy - (mx * s - my * c) * k)))
    return pen.getCommands(), (x1 - x0) * k


def word(font, text, size, x, y, gap, skip=()):
    """A word as one path, and where each letter sits: [(left, width)]."""
    d, spots = [], []
    for i, ch in enumerate(text):
        p, w = glyph(font, ch, size, x, y)
        if i not in skip:
            d.append(p)
        spots.append((x, w))
        x += w + gap
    return " ".join(d), spots


def centred(font, text, size, mid, y, gap, skip=()):
    _, spots = word(font, text, size, 0, y, gap)
    return word(font, text, size, mid - (spots[-1][0] + spots[-1][1]) / 2, y, gap, skip)


def solid(d, face, side, edge, depth=12, edge_w=10, shine=True, uid=""):
    """Thick letters: a dark edge, a side that goes down, a lit face."""
    out = f'<path d="{d}" id="{uid}"/>'
    down = "".join(f'<use href="#{uid}" y="{i}"/>' for i in range(0, depth + 1, 2))
    body = f'<defs>{out}</defs><g fill="{edge}" stroke="{edge}" stroke-width="{edge_w}" stroke-linejoin="round">{down}</g><g fill="{side}">{down}</g><use href="#{uid}" fill="{face}"/>'
    if shine:
        body += f'<use href="#{uid}" fill="none" stroke="#fff" stroke-opacity=".55" stroke-width="1.6"/>'
    return body


def grad(uid, *stops):
    return f'<linearGradient id="{uid}" x1="0" y1="0" x2="0" y2="1">' + "".join(f'<stop offset="{o}" stop-color="{c}"/>' for o, c in stops) + "</linearGradient>"


def save(name, w, h, body, title):
    (OUT / f"{name}.svg").write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="{title}">{body}</svg>\n', encoding="utf-8")


def rect(x, y, w, h, r, extra=""):
    return f'<rect x="{n(x)}" y="{n(y)}" width="{n(w)}" height="{n(h)}" rx="{r}" {extra}/>'


def cyno_run():
    """Leaning letters cut by speed lines. The O is Cynobot's head."""
    size, y = 158, 232
    d, spots = word(ITALIC, "CYNORUN", size, 64, y, 7, skip=(3,))
    # open the space between the words
    left, _ = word(ITALIC, "CYN", size, 64, y, 7)
    ox = spots[3][0] + 14
    head = 168
    right, rs = word(ITALIC, "RUN", size, ox + head + 46, y, 7)
    end = rs[-1][0] + rs[-1][1]
    body = f'<defs>{grad("rf", (0, "#ffffff"), (0.55, "#ffe9ea"), (1, "#ffb3b8"))}{grad("rv", (0, "#ffffff"), (1, "#cfd6e2"))}</defs>'
    # streaks behind, from the letters back to the left edge
    for yy, x0, x1, o in ((98, 8, 150, 0.9), (128, -30, 110, 0.55), (172, 0, 96, 0.8), (206, 26, 92, 0.5)):
        body += f'<path d="M{x0} {yy}H{x1}l-3 9H{x0 + 8}z" fill="#ff3347" opacity="{o}"/>'
    body += solid(left + " " + right, "url(#rf)", "#c3142a", "#2a0308", 16, 16, uid="rw")
    # slits where the wind passes through
    body += '<g stroke="#c3142a" stroke-width="5" opacity=".92">' + "".join(f'<path d="M{a} {b}h{c}"/>' for a, b, c in ((62, 150, 58), (70, 194, 40))) + "</g>"
    hx, hy = ox, y - size - 4
    body += '<g transform="rotate(-5 %s %s)">' % (n(hx + head / 2), n(hy + 80))
    body += rect(hx - 11, hy + 46, 26, 66, 12, 'fill="#1b2231" stroke="#2a0308" stroke-width="7"') + rect(hx + head - 15, hy + 46, 26, 66, 12, 'fill="#1b2231" stroke="#2a0308" stroke-width="7"')
    body += rect(hx, hy + 12, head, 160, 40, 'fill="#8d97a8" stroke="#2a0308" stroke-width="16"') + rect(hx, hy, head, 160, 40, 'fill="url(#rv)"')
    body += rect(hx + 15, hy + 17, head - 30, 122, 27, 'fill="#0a0f1c"')
    ex = hx + head / 2
    body += f'<g fill="none" stroke="#7fe3ff" stroke-width="9"><circle cx="{n(ex - 32)}" cy="{n(hy + 70)}" r="17"/><circle cx="{n(ex + 32)}" cy="{n(hy + 70)}" r="17"/><path d="M{n(ex - 15)} {n(hy + 106)}q15 13 30 0" stroke-width="7" stroke-linecap="round"/></g>'
    body += f'<path d="M{n(hx + 28)} {n(hy + 30)}h{n(head * 0.42)}l-34 52h-{n(head * 0.2)}z" fill="#fff" opacity=".09"/></g>'
    save("logo-runner", int(end + 46), 300, body, "Cyno Run")


def brain_riddles():
    """A question mark whose curl is a brain."""
    body = f'<defs>{grad("bb", (0, "#ffc2dc"), (1, "#ff6fa8"))}{grad("bw", (0, "#ffffff"), (1, "#ffd7ea"))}</defs>'
    lobes = [(86, 84, 32), (118, 58, 34), (160, 56, 34), (194, 82, 32), (200, 120, 29), (172, 146, 28), (132, 148, 25), (84, 122, 30), (140, 104, 48)]
    stem = '<path d="M140 150c-2 22 0 28 0 42" fill="none" stroke-linecap="round" stroke-width="{w}" stroke="{c}"/><circle cx="140" cy="{cy}" r="{r}" fill="{c}"/>'
    circles = lambda grow, dy, c: "".join(f'<circle cx="{x}" cy="{y + dy}" r="{r + grow}" fill="{c}"/>' for x, y, r in lobes)
    body += circles(9, 0, "#2b0a2e") + circles(9, 9, "#2b0a2e") + stem.format(w=50, c="#2b0a2e", cy=240, r=27)
    body += circles(0, 8, "#c23a78") + stem.format(w=32, c="#c23a78", cy=245, r=18) + circles(0, 0, "url(#bb)").replace("url(#bb)", "#ff8dbb") + stem.format(w=32, c="#ff8dbb", cy=239, r=18)
    # folds
    body += '<g fill="none" stroke="#b72e6d" stroke-width="7" stroke-linecap="round"><path d="M141 32c-9 16 6 24-2 40s9 24 2 42"/><path d="M74 82c16-10 30 0 27 16s14 20 25 12"/><path d="M98 48c2 15 18 14 20 26"/><path d="M207 84c-16-9-29 1-26 17s-13 19-24 12"/><path d="M182 48c-3 14-18 13-20 25"/><path d="M84 132c13-6 24 1 27 11"/><path d="M200 130c-13-7-25-1-28 9"/></g>'
    body += '<path d="M72 68c5-18 18-31 36-35" fill="none" stroke="#fff" stroke-opacity=".8" stroke-width="8" stroke-linecap="round"/>'
    d1, _ = word(FUNNEL, "BRAIN", 92, 262, 142, 7)
    d2, _ = word(FUNNEL, "RIDDLES", 68, 263, 230, 6)
    body += solid(d1, "url(#bw)", "#c23a78", "#2b0a2e", 10, 12, uid="b1") + solid(d2, "#ffd166", "#b9770e", "#2b0a2e", 8, 11, uid="b2")
    save("logo-riddles", 712, 290, body, "Brain Riddles")


def memory_match():
    """MEMORY has a pair in it: its two Ms are the matching cards."""
    _, spots = centred(BLACK, "MEMORY", 92, 330, 150, 15)
    rest, _ = centred(BLACK, "MEMORY", 92, 330, 150, 15, skip=(0, 2))
    body = f'<defs>{grad("mw", (0, "#ffffff"), (1, "#c9fbf0"))}{grad("mc", (0, "#ffffff"), (1, "#e6f4f1"))}</defs>'
    body += solid(rest, "url(#mw)", "#0e8a78", "#032a27", 11, 13, uid="m1")
    for i, tilt in ((0, -9), (2, 7)):
        x, w = spots[i]
        cx, cy = x + w / 2, 104
        letter, _ = glyph(BLACK, "M", 66, x + w * 0.14, cy + 33)
        body += f'<g transform="rotate({tilt} {n(cx)} {cy})">' + rect(cx - 56, cy - 72, 112, 152, 20, 'fill="#032a27" stroke="#032a27" stroke-width="13"') + rect(cx - 56, cy - 64, 112, 144, 20, 'fill="#8fb8b0"') + rect(cx - 56, cy - 72, 112, 144, 20, 'fill="url(#mc)"') + rect(cx - 47, cy - 63, 94, 126, 14, 'fill="none" stroke="#ff5a4d" stroke-width="3.5"')
        body += f'<path d="{letter}" fill="#ff4b3e"/><g fill="#ff4b3e"><circle cx="{n(cx - 34)}" cy="{cy - 49}" r="5"/><circle cx="{n(cx + 34)}" cy="{cy + 49}" r="5"/></g></g>'
    d2, sp = centred(BLACK, "MATCH", 52, 330, 250, 16)
    body += solid(d2, "#ffcf5c", "#b0790b", "#032a27", 8, 11, uid="m2")
    a, b = sp[0][0], sp[-1][0] + sp[-1][1]
    body += f'<g stroke="#ffcf5c" stroke-width="6" stroke-linecap="round"><path d="M{n(a - 92)} 226h62"/><path d="M{n(b + 30)} 226h62"/></g>'
    save("logo-memory", 660, 290, body, "Memory Match")


def side(x, y, dx, dy, ln, tab):
    at = lambda a, o: f"{n(x + dx * a * ln + dy * o * ln * tab)} {n(y + dy * a * ln - dx * o * ln * tab)}"
    if not tab:
        return f"L{at(1, 0)}"
    c = lambda *p: "C" + " ".join(at(*q) for q in p)
    return f"L{at(.36, 0)}" + c((.45, .01), (.43, .07), (.4, .11)) + c((.34, .2), (.42, .26), (.5, .26)) + c((.58, .26), (.66, .2), (.6, .11)) + c((.57, .07), (.55, .01), (.64, 0)) + f"L{at(1, 0)}"


def picture_puzzle():
    """Six pieces that lock together; the last one is just going in."""
    colours = [("#ff6b57", "#b8321f"), ("#ffb938", "#b57409"), ("#3ecf8e", "#15805a"), ("#38b6ff", "#0f6fae"), ("#9b7bff", "#5a3bc0"), ("#ff6b57", "#b8321f")]
    s, x0, y0 = 96, 36, 112
    tabs, top, bottom = [1, -1, 1, -1, 1], [1, 0, 1, 0, 1, 0], [0, 1, 0, 1, 0, 1]
    body, pieces = "", []
    for i, ch in enumerate("PUZZLE"):
        x = x0 + i * s
        p = f"M{x} {y0}" + side(x, y0, 1, 0, s, top[i]) + side(x + s, y0, 0, 1, s, tabs[i] if i < 5 else 0) + side(x + s, y0 + s, -1, 0, s, bottom[i]) + side(x, y0 + s, 0, -1, s, -tabs[i - 1] if i else 0) + "Z"
        letter, w = glyph(BLACK, ch, 54, 0, 0)
        letter, _ = glyph(BLACK, ch, 54, x + s / 2 - w / 2, y0 + s / 2 + 27)
        pieces.append((p, letter, *colours[i]))
    move = lambda i: ' transform="translate(20 -20) rotate(9 560 150)"' if i == 5 else ""
    for i, (p, *_ ) in enumerate(pieces):
        body += f'<g{move(i)}><path d="{p}" fill="#0b1730" stroke="#0b1730" stroke-width="15" stroke-linejoin="round"/><path d="{p}" transform="translate(0 11)" fill="#0b1730" stroke="#0b1730" stroke-width="15" stroke-linejoin="round"/></g>'
    for i, (p, letter, face, dark) in enumerate(pieces):
        body += f'<g{move(i)}><path d="{p}" transform="translate(0 10)" fill="{dark}"/><path d="{p}" fill="{face}"/><path d="{p}" fill="none" stroke="#fff" stroke-opacity=".5" stroke-width="2.5"/><path d="{letter}" transform="translate(0 4)" fill="{dark}"/><path d="{letter}" fill="#fff"/></g>'
    d, _ = centred(FUNNEL, "PICTURE", 40, 324, 62, 13)
    body = solid(d, "#ffffff", "#6f8fc4", "#0b1730", 6, 11, shine=False, uid="p1") + body
    save("logo-puzzle", 680, 282, body, "Picture Puzzle")


def find_your_degree():
    """The D has graduated."""
    body = f'<defs>{grad("dg", (0, "#fff3c9"), (0.5, "#ffd05a"), (1, "#f2a51d"))}{grad("dc", (0, "#3d4f86"), (1, "#1d2a55"))}</defs>'
    d1, _ = word(FUNNEL, "FIND", 36, 250, 92, 7)
    d1b, _ = word(FUNNEL, "YOUR", 36, 392, 92, 7)
    d2, spots = word(BLACK, "DEGREE", 104, 66, 232, 8)
    body += solid(d1 + " " + d1b, "#ffffff", "#7f8fc2", "#0b1230", 6, 11, shine=False, uid="d1") + solid(d2, "url(#dg)", "#a9670a", "#0b1230", 13, 14, uid="d2")
    cx, cy = spots[0][0] + spots[0][1] / 2 - 4, 88
    body += f'<g transform="rotate(-11 {n(cx)} {cy})"><g stroke="#0b1230" stroke-width="13" stroke-linejoin="round" fill="#0b1230"><path d="M{n(cx - 42)} {cy + 6}v30q42 24 84 0v-30z"/><path d="M{n(cx)} {cy - 36}l86 32-86 34-86-34z"/></g>'
    body += f'<path d="M{n(cx - 42)} {cy + 6}v30q42 24 84 0v-30z" fill="#141f42"/><path d="M{n(cx)} {cy - 28}l86 32-86 34-86-34z" fill="#0f1838"/><path d="M{n(cx)} {cy - 36}l86 32-86 34-86-34z" fill="url(#dc)" stroke="#8fa4e6" stroke-width="2"/>'
    body += f'<path d="M{n(cx)} {cy - 4}l58 14v30" fill="none" stroke="#ffcf5c" stroke-width="5" stroke-linejoin="round"/><path d="M{n(cx + 51)} {cy + 38}h14l4 26h-22z" fill="#ffcf5c"/><circle cx="{n(cx)}" cy="{cy - 4}" r="6" fill="#ffcf5c"/></g>'
    end = spots[-1][0] + spots[-1][1]
    save("logo-degree", int(end + 44), 278, body, "Find Your Degree")


def word_chain():
    """Two words, two links, each through the other."""
    body = f'<defs>{grad("wa", (0, "#fff0c2"), (0.5, "#ffcd57"), (1, "#eda01b"))}{grad("wb", (0, "#d6ffe9"), (0.5, "#59e3a1"), (1, "#1fb573"))}</defs>'
    a, b = (40, 60, 444, 164), (396, 60, 452, 164)
    def link(x, y, w, h, face, dark):
        ring = lambda dy, c, sw: rect(x + 17, y + 17 + dy, w - 34, h - 34, 66, f'fill="none" stroke="{c}" stroke-width="{sw}"')
        return ring(0, "#04231a", 46) + ring(10, "#04231a", 46), ring(9, dark, 32), ring(0, face, 32) + rect(x + 7, y + 7, w - 14, h - 14, 76, 'fill="none" stroke="#fff" stroke-opacity=".55" stroke-width="2.5"')
    one, two = link(*a, "url(#wa)", "#9c6205"), link(*b, "url(#wb)", "#0c6b43")
    # The second link lies over the first at the top crossing and under it at the bottom one.
    body += "".join(one) + "".join(two)
    for i, layer in enumerate(one):  # each layer starts a little before the one under it, so no seam shows
        body += f'<clipPath id="wx{i}"><rect x="{388 - i * 4}" y="{146 - i * 4}" width="130" height="130"/></clipPath><g clip-path="url(#wx{i})">{layer}</g>'
    d1, _ = centred(BLACK, "WORD", 62, 234, 173, 5)
    d2, _ = centred(BLACK, "CHAIN", 62, 650, 173, 5)
    body += solid(d1, "#ffffff", "#9c6205", "#04231a", 7, 10, shine=False, uid="w1") + solid(d2, "#ffffff", "#0c6b43", "#04231a", 7, 10, shine=False, uid="w2")
    save("logo-wordchain", 888, 290, body, "Word Chain")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for draw in (cyno_run, brain_riddles, memory_match, picture_puzzle, find_your_degree, word_chain):
        draw()
    print("Saved", ", ".join(sorted(p.name for p in OUT.glob("logo-*.svg"))))
