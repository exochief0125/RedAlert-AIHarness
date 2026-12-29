"""Single source of map coordinates. Only player observations enter this module."""
import math
from collections import Counter, defaultdict
from battle_map import Grid, REGIONS, region


def sector(p):
    return region(p)[:2]


def inside(g, c):
    x, y = c
    return (
        2 * g.left < x - y + g.width < 2 * (g.left + g.w)
        and 2 * g.top < x + y - g.width <= 2 * (g.top + g.h) + 2
    )


def build(s, index, lost=(), partial=False, recent=()):
    g = Grid(**index["bounds"])
    sample = s.get("survey") or {}
    stride = sample.get("stride", 8)
    xy = g.percent
    tiles = []
    known = {}
    cells = {}
    seen = Counter()
    total = Counter()
    mobility = defaultdict(lambda: [0, 0, 0, 0])
    explored = set(map(tuple, sample.get("explored", [])))
    for r in sample.get("terrain", []):
        if len(r) >= 10 and tuple(r[:2]) in explored and inside(g, r[:2]):
            known[tuple(r[:2])] = r
    for status, key in ((0, "unknown"), (1, "explored")):
        for x, y in sample.get(key, []):
            if not inside(g, (x, y)):
                continue
            p = xy((x, y))
            z = sector(p)
            total[z] += 1
            seen[z] += status
            t = known.get((x, y))
            kind = "land" if status else "fog"
            if t:
                if t[5]:
                    kind = "bridge"
                elif t[9] and not t[7]:
                    kind = "water"
                elif not t[7] and not t[8]:
                    kind = "rough"
                elif t[2] == 1:
                    kind = "road"
                counts = mobility[z]
                counts[0] += 1
                counts[1] += int(kind == "water")
                counts[2] += int(bool(t[7] and not t[6]))
                counts[3] += int(bool(t[8] and not t[6]))
            cells[x, y] = p
            tiles.append([*p, kind])
    zones = [r[:2] for r in REGIONS]
    coverage = {z: round(100 * seen[z] / total[z]) if total[z] and not partial else None for z in zones}
    sites = {
        name: [*xy(v["cell"]), v["kind"], v.get("owner", "")]
        for name, v in index["sites"].items()
        if v["kind"] in ("BASE", "ENEMY", "PLAYER", "ALLY", "OIL", "MINE", "MCV")
    }
    units = []
    threats = Counter()
    for o in s.get("objects", []):
        if o["side"] not in (0, 1, 2) or o.get("hp", 1) <= 0:
            continue
        p = xy(o["cell"])
        if o["side"] == 2:
            threats[sector(p)] += 1
        dest = o.get("destination") if o["side"] == 0 else None
        units.append(
            [*p, o["side"], o.get("kind") == 3, xy(dest) if dest and dest != o["cell"] else None]
        )
    # Aim just across the frontier. The last traversable sample may still be
    # in a different sector. Never label its cell as the requested destination.
    unknown = set(map(tuple, sample.get("unknown", []))) & cells.keys()
    bases = [v[:2] for v in sites.values() if v[2] == "BASE"]
    origin = bases[0] if bases else next((r[:2] for r in units if r[2] == 0), [50, 50])
    candidates = {}
    for (x, y), r in known.items():
        if not r[7] or r[6] or (x, y) not in cells:
            continue
        p = cells[x, y]
        for delta in ((stride, 0), (-stride, 0), (0, stride), (0, -stride)):
            q = (x + delta[0], y + delta[1])
            if q not in unknown:
                continue
            z = sector(cells[q])
            cost = math.dist(origin, p) + 8 * sum(
                1 for u in units if u[2] == 2 and math.dist(u[:2], p) < 9
            )
            score = (any(math.dist(q,cell)<=12 for cell in recent), cost)
            if z not in candidates or score < candidates[z][0]:
                candidates[z] = (score, list(q), cells[q])
    front = {"F" + k: [v[1], v[2]] for k, v in sorted(candidates.items())}
    tips = {k: xy(v[0]) for k, v in front.items()}
    return dict(
        frame=s["frame"],
        stamp=sample.get("frame", s["frame"]),
        w=g.w,
        h=g.h,
        step=stride,
        tiles=tiles,
        units=units,
        sites=sites,
        coverage=coverage,
        front=front,
        tips=tips,
        lost=[xy(row["cell"]) for row in lost if row.get("cell")],
        partial=partial or not tiles,
        threats=dict(threats),
        mobility=dict(sorted(mobility.items())),
    )


def summary(view):
    result = dict(采样帧=view["stamp"], 九区已探百分比=view["coverage"], 当前敌情数量=view["threats"], 侦察边缘=view["tips"])
    if view.get("mobility"):
        result["分区采样_已知水域可步行可履带"] = view["mobility"]
    base = next((p for p in view["sites"].values() if p[2] == "BASE"), None)
    if base:
        foes = [p for p in view["units"] if p[2] == 2]
        if foes:
            closest = min(foes, key=lambda p: math.dist(p[:2], base[:2]))
            peak = max(view["threats"], key=view["threats"].get)
            group = [p for p in foes if sector(p) == peak]
            center = [round(sum(p[j] for p in group) / len(group), 1) for j in range(2)]

            def mark(p):
                dx, dy = [(p[j] - base[j]) * view[k] / 100 for j, k in enumerate(("w", "h"))]
                bearing = (
                    ("右", "右下", "下", "左下", "左", "左上", "上", "右上")[
                        round(math.atan2(dy, dx) * 4 / math.pi) % 8
                    ]
                    if dx or dy
                    else "重合"
                )
                return [sector(p), *p[:2], bearing]

            result.update(
                基准基地=[sector(base), *base[:2]], 最近敌相对基地=mark(closest), 敌最多区敌群中心相对基地=mark(center)
            )
    return result
