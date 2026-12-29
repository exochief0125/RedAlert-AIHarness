"""CPU-only schematic. A tile represents a sampled neighborhood, not exact pathing."""
import io, math
from collections import Counter
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont

BG = "#111d2c"
WHITE = "#eef6ff"
DIM = "#afc7da"
GREEN = "#31f292"
BLUE = "#54aeff"
RED = "#ff5169"
GOLD = "#ffd44e"
OLD = "#ff953b"
CYAN = "#61e8ec"
PAL = {
    "fog": "#050910",
    "land": "#3e5360",
    "water": "#164670",
    "rough": "#253344",
    "road": "#607171",
    "bridge": "#b2a98f",
}


@lru_cache(maxsize=32)
def font(sz):
    try:
        return ImageFont.truetype("arialbd.ttf", sz)
    except OSError:
        return ImageFont.load_default(size=sz)


def draw(view, width=768, focus=None):
    # Fixed frame and axes prevent zoom/camera moves from flipping directions.
    scale = width / 768
    n = lambda x: max(1, round(x * scale))
    left = n(39)
    edge = width - n(15)
    top = n(74)
    span = edge - left
    ratio = view["h"] / view["w"]
    ht = round(span * min(1.42, max(0.68, ratio)))
    bottom = top + ht
    img = Image.new("RGB", (width, bottom + n(74)), BG)
    d = ImageDraw.Draw(img)

    def text(x, y, s, color=WHITE, sz=15, a="mm", outline=0):
        d.text(
            (x, y), str(s), fill=color, font=font(n(sz)), anchor=a, stroke_width=outline, stroke_fill=BG
        )

    taken = []

    def label(x, y, s, color, sz=15):
        length = d.textlength(s, font=font(n(sz)))
        x = max(left + n(5) + length / 2, min(edge - length / 2 - n(5), x))
        y = min(bottom - n(13), max(top + n(13), y))
        for off in [0, 24, -24, 48, -48, 72, -72, 96, -96]:
            cy = y + n(abs(off)) * (1 if off >= 0 else -1)
            if cy < top + n(11) or cy > bottom - n(11):
                continue
            rect = (x - length / 2 - n(4), cy - n(11), x + length / 2 + n(4), cy + n(11))
            if any(rect[0] < u and rect[2] > i and rect[1] < v and rect[3] > j for i, j, u, v in taken):
                continue
            if off:
                d.line((x, y, x, cy), color, n(1))
            taken.append(rect)
            y = cy
            break
        else:
            return
        d.rounded_rectangle(rect, n(4), fill="#081420", outline=color)
        text(x, y, s, color, sz)

    a = b = 0
    size = 100
    if focus:
        size = 38
        a, b = [min(100 - size, max(0, round(v - size / 2))) for v in focus]

    def pt(p):
        return (round(left + (p[0] - a) * span / size), round(top + (p[1] - b) * ht / size))

    def on(p):
        return a <= p[0] <= a + size and b <= p[1] <= b + size

    d.rectangle([left, top, edge, bottom], fill="#232939" if view["partial"] else PAL["fog"])
    if view["partial"]:
        for x in range(left, edge, n(16)):
            d.line((x, top, x, bottom), "#293343")
    else:
        dx = math.ceil(view["step"] * 50 / view["w"] * span / size) + 1
        dy = math.ceil(view["step"] * 50 / view["h"] * ht / size) + 1
        for row in view["tiles"]:
            if row[2] == "fog":
                continue
            x, y = pt(row)
            d.polygon([(x - dx, y), (x, y - dy), (x + dx, y), (x, y + dy)], fill=PAL[row[2]])
    for i in (1, 2):
        x, y = pt([i * 100 / 3] * 2)
        if left < x < edge:
            d.line((x, top, x, bottom), "#91a6bc", n(2))
        if top < y < bottom:
            d.line((left, y, edge, y), "#91a6bc", n(2))
    d.rectangle((0, 0, width, top - 1), BG)
    d.rectangle((0, bottom + 1, width, img.height), BG)
    d.rectangle((0, 0, left - 1, img.height), BG)
    d.rectangle((edge + 1, 0, width, img.height), BG)
    d.rectangle((left, top, edge, bottom), outline="#8aa3bd", width=n(2))
    title = "LOCAL  /  DETAIL" if focus else "TACTICAL MAP"
    text(left, n(24), title, WHITE, 22, "lm")
    text(
        edge,
        n(24),
        ("PARTIAL LOG    " if view["partial"] else "") + "FRAME  " + str(view["frame"]),
        DIM,
        16,
        "rm",
    )
    for i in range(6):
        val = i * size / 5
        text(left + val * span / size, top - n(13), round(a + val), DIM, 14)
        text(left - n(7), top + val * ht / size, round(b + val), DIM, 14, "rm")

    def badges():
        if focus:
            return
        for i, (zone, pct) in enumerate(view["coverage"].items()):
            x = left + span * (i % 3) / 3 + n(9)
            y = top + ht * (i // 3) / 3 + n(9)
            taken.append((x, y, x + n(145 if pct is not None else 96), y + n(30)))
            d.rounded_rectangle((x, y, x + n(45), y + n(30)), n(4), fill="#132338", outline="#8aa3bd")
            text(x + n(22), y + n(15), zone, WHITE, 21)
            if count := view["threats"].get(zone):
                text(
                    x + n(106 if pct is not None else 54), y + n(15), "E" + str(count), RED, 17, "lm", 2
                )
            if pct is not None:
                text(x + n(53), y + n(15), str(pct) + "%", DIM, 16, "lm", 1)

    for pos in view["lost"][:32]:
        if on(pos):
            x, y = pt(pos)
            r = n(6)
            d.line((x - r, y - r, x + r, y + r), OLD, n(2))
            d.line((x - r, y + r, x + r, y - r), OLD, n(2))
    paths = Counter(
        (tuple(u[:2]), tuple(u[4]))
        for u in view["units"]
        if u[4] and on(u) and on(u[4]) and math.dist(u[:2], u[4]) >= 4
    )
    ends = set()
    for (p, q), num in paths.most_common():
        if q in ends:
            continue
        ends.add(q)
        x, y = pt(p)
        u, v = pt(q)
        ang = math.atan2(v - y, u - x)
        d.line((x, y, u, v), WHITE, n(2))
        d.polygon(
            [(u, v)]
            + [(u - n(12) * math.cos(ang + k), v - n(12) * math.sin(ang + k)) for k in (-0.42, 0.42)],
            WHITE,
        )
        if len(ends) >= 5:
            break
    for key, row in view["sites"].items():
        if row[2] not in ("MINE", "OIL") or not on(row):
            continue
        x, y = pt(row)
        r = n(9)
        d.polygon([(x - r, y), (x, y - r), (x + r, y), (x, y + r)], GOLD, BG)

    for row in sorted(view["units"], key=lambda r: not r[3]):
        if not on(row):
            continue
        x, y = pt(row)
        c = [GREEN, BLUE, RED][row[2]]
        r = n((7 if row[3] else 5) if not focus else (10 if row[3] else 6))
        (d.rectangle if row[3] else d.ellipse)(
            (x - r, y - r, x + r, y + r), fill=c, outline="#091421", width=n(1)
        )
    badges()
    for name, p in view["tips"].items():
        if on(p):
            x, y = pt(p)
            r = n(8)
            d.ellipse((x - r, y - r, x + r, y + r), outline=CYAN, width=n(3))

    for name, p in view["sites"].items():
        kind = p[2]
        if not on(p) or kind in ("MINE", "OIL"):
            continue
        x, y = pt(p)
        r = n(15)
        c = {"BASE": GREEN, "PLAYER": BLUE, "ALLY": BLUE, "MCV": GREEN, "ENEMY": RED}.get(kind, WHITE)
        d.rectangle((x - r, y - r, x + r, y + r), outline=BG, width=n(5))
        d.rectangle((x - r, y - r, x + r, y + r), outline=c, width=n(3))
        label(x, y - n(32) if y > top + n(49) else y + n(32), name, c, 18)
    for name, p in view["tips"].items():
        if on(p):
            x, y = pt(p)
            label(x, y - n(21), name, CYAN, 14)
    for key, row in view["sites"].items():
        if row[2] not in ("MINE", "OIL") or not on(row):
            continue
        x, y = pt(row)
        label(x, y + n(20), key, GOLD, 13)
    for i, (word, c) in enumerate(
        [
            ("SELF", GREEN),
            ("ALLY", BLUE),
            ("ENEMY", RED),
            ("LAST  X", OLD),
            ("RESOURCE", GOLD),
            ("SCOUT", CYAN),
        ]
    ):
        x = left + i * span / 6
        text(x, bottom + n(25), word, c, 16, "lm")
    note = (
        "Striped = not recorded     /     contacts only"
        if view["partial"]
        else "Black = unexplored     /     blue = water     /     % explored     /     E enemies"
    )
    text(left, bottom + n(52), note, DIM, 15, "lm")
    return img


def png(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=3)
    return buf.getvalue()
