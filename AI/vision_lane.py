"""Per-seat map memory and image scheduling. Never reads a game file or screen."""
import base64, gzip, json, os, time
from pathlib import Path
import spatial


def attach(body, cfg, metrics):
    data = cfg.get("_map_png")
    if not data:
        return
    # Leave audited prompts and reusable text history untouched.
    last = body["messages"][-1]
    url = "data:image/png;base64," + base64.b64encode(data).decode("ascii")
    body["messages"] = [
        *body["messages"][:-1],
        dict(
            last,
            content=[
                dict(type="text", text=last["content"]),
                dict(type="image_url", image_url=dict(url=url)),
            ],
        ),
    ]
    if metrics is not None:
        metrics.update(map_frame=cfg["_map_frame"], map_bytes=len(data))


def focus(view):
    base = next((p[:2] for p in view["sites"].values() if p[2] == "BASE"), None)
    own = base or next((p[:2] for p in view["units"] if p[2] == 0), [50, 50])
    nearest = spatial.summary(view).get("最近敌相对基地")
    if nearest and sum((own[j] - nearest[j + 1]) ** 2 for j in range(2)) < 22**2:
        return [(own[j] + nearest[j + 1]) / 2 for j in range(2)]
    return own


class Vision:
    def __init__(self, cfg, wd):
        self.wd = Path(wd)
        self.width = cfg.get("vision_width", 512)
        self.interval = cfg.get("vision_interval", 60)
        self.strategy = cfg.get("vision_strategy", True)
        self.enabled = cfg.get("vision_images", True)
        self.blocked_until = self.next_image = 0
        self.last_enemy = {}
        self.previous = {}
        self.view = None
        self.failed = False
        self.strategy_miss = False
        self.turn = 0
        self.sent_frame = None

    def capture(self, s, packet, recent=()):
        self.view = None
        index = packet["地图索引"]
        try:
            v = spatial.build(s, index, packet.get("最近已知失联目标", []), recent=recent)
            f = v["frame"]
            for z in v["threats"]:
                self.last_enemy[z] = f
            report = spatial.summary(v)
            water_only = [
                z
                for z, (n, water, foot, track) in v["mobility"].items()
                if n >= 3 and water * 2 >= n and not (foot or track)
            ]
            if water_only:
                advice = {
                    "水域为主且未见陆路": water_only,
                    "建议": "勿派普通步兵坦克入水。侦察这些区域优先使用飞行单位，scout的landmark填区号；没有则沿可通行岸边探路。",
                }
                # Jumpjet infantry are reported as kind=0. Prefer healthy free
                # scouts and never offer an allied ID or an assumed aircraft.
                fliers = [
                    o
                    for o in s["objects"]
                    if o.get("side") == 0
                    and o.get("hp", 0) > 0
                    and (o.get("type") == "JUMPJET" or o.get("kind") == 2)
                ]
                fliers.sort(
                    key=lambda o: (
                        o.get("type") != "JUMPJET",
                        bool(o.get("target")),
                        bool(o.get("moving")),
                        -o["hp"],
                    )
                )
                if fliers:
                    advice["己方空中候选ID型号"] = [[o["id"], o["type"]] for o in fliers[:4]]
                report["跨水侦察"] = advice
            stale = {k: f - n for k, n in self.last_enemy.items() if n < f and f - n <= 3600}
            if stale:
                report["失联区距上次见敌帧数"] = stale
            growth = {
                k: n - self.previous[k]
                for k, n in v["coverage"].items()
                if n is not None and self.previous.get(k) is not None and n > self.previous[k]
            }
            if growth:
                report["新探百分点"] = growth
            self.previous = v["coverage"]
            self.turn += 1
            index["frontiers"] = {k: p[0] for k, p in v["front"].items()}
            self.view = v
            packet["空间"] = report
            data = json.dumps(v, separators=(",", ":")).encode()
            tmp = self.wd / "map.tmp"
            tmp.write_bytes(data)
            os.replace(tmp, self.wd / "map.json")
            with (self.wd / "spatial.jsonl.gz").open("ab") as log:
                log.write(gzip.compress(data + b"\n", compresslevel=1))
        except (OSError, KeyError, ValueError, IndexError, TypeError) as exc:
            if not self.failed:
                print("地图采样或保存异常", type(exc).__name__, flush=True)
            self.failed = True

    def image(self, frame, strategy=False, chat=None, pending=(), *, snapshot=None):
        now = time.monotonic()
        v = self.view
        if not self.enabled or now < self.blocked_until:
            return {}
        if strategy:
            if not self.strategy or self.strategy_miss or self.sent_frame == frame:
                return {}
            # Reviews normally occur between tactical captures. Reuse an exact
            # match or draw privately without advancing tactical map history.
            if snapshot and (not v or v["frame"] != frame):
                state, index, lost, recent = snapshot
                if state["frame"] != frame:
                    return {}
                try:
                    v = spatial.build(state, index, lost, recent=recent)
                except (KeyError, ValueError, IndexError, TypeError):
                    return {}
        if not v or v["frame"] != frame:
            return {}
        if not strategy:
            question = any(
                i in pending
                and who == "玩家"
                and any(
                    k in msg
                    for k in (
                        "图",
                        "哪",
                        "方位",
                        "位置",
                        "方向",
                        "左",
                        "右",
                        "黑幕",
                        "侦察",
                        "侦查",
                        "上方",
                        "下方",
                        "探路",
                        "矿区",
                    )
                )
                for i, who, msg in (chat or {}).get("消息", [])
            )
            # Keep opening production moving, and never queue a second inference.
            if not question and (not self.interval or self.turn < 2 or now < self.next_image):
                return {}
            if now < self.next_image - self.interval + 12:
                return {}
        try:
            from radar import draw, png

            data = png(draw(v, self.width))
        except Exception as exc:
            self.enabled = False
            print("战术图生成失败，继续文字决策", type(exc).__name__, flush=True)
            return {}
        self.sent_frame = frame
        self.next_image = now + self.interval
        return dict(_map_png=data, _map_frame=frame, _map_owner=self)

    def feedback(self, metrics):
        if "map_frame" not in metrics:
            return
        if metrics.get("status") in (400, 413, 415, 422):
            self.enabled = False
        elif (
            metrics.get("first_text_s", 0) > 5
            or metrics.get("status") != 200
            or not metrics.get("first_text_s")
        ):
            self.blocked_until = time.monotonic() + 180
