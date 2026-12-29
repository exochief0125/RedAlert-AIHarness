"""Read-only, click-to-inspect map inside the existing teammate window."""
import json
import tkinter as tk
from pathlib import Path


class MapPage:
    def __init__(self, w, tabs):
        self.w = w
        self.tab = w.button(tabs, "地图", lambda: w.select("map"))
        self.tab.pack(side="left", expand=True, fill="x")
        self.path = Path(w.wd) / "map.json"
        self.key = None
        self.point = None
        self.photo = None
        self.nav = w.framebox(w.body)
        for text, point in [("全图", None), ("基地附近", "base")]:
            w.button(self.nav, text, lambda p=point: self.zoom(p)).pack(
                side="left", expand=True, fill="x"
            )
        self.picture = tk.Label(w.feed, bd=0, highlightthickness=0, bg="#111d2c", cursor="crosshair")
        self.picture.bind("<Button-1>", self.click)

    def zoom(self, point):
        self.point = point
        self.key = None
        self.refresh()

    def click(self, event):
        if self.point is not None:
            self.zoom(None)
        elif self.photo:
            width, height = self.photo.width(), self.photo.height()
            scale = width / 768
            x = (event.x - 39 * scale) / (714 * scale)
            y = (event.y - 74 * scale) / (height - 148 * scale)
            if 0 <= x <= 1 and 0 <= y <= 1:
                self.zoom([100 * x, 100 * y])

    def visible(self, on):
        self.tab.configure(bg="#314454" if on else "#101923", fg="#6ee1bc" if on else "#a1b6c7")
        self.key = None
        if on:
            self.nav.pack(fill="x", before=self.w.feed)
            self.point = None
            self.refresh()
        else:
            self.nav.pack_forget()

    def refresh(self):
        feed = self.w.feed
        width = max(135, feed.winfo_width() - 12)
        try:
            stamp = self.path.stat().st_mtime_ns
        except OSError:
            stamp = 0
        key = stamp, width, self.point
        if self.key == key:
            return
        feed.configure(state="normal")
        try:
            # Removing a text-window segment destroys its Tk child.
            if self.picture.winfo_exists():
                self.picture.destroy()
            self.picture = tk.Label(feed, bd=0, highlightthickness=0, bg="#111d2c", cursor="crosshair")
            self.picture.bind("<Button-1>", self.click)
            feed.delete("1.0", "end")
            if not stamp:
                feed.insert("end", "等待战场地图…", "muted")
                self.key = key
                return
            from radar import draw
            from vision_lane import focus

            v = json.loads(self.path.read_bytes())
            target = focus(v) if self.point == "base" else self.point
            img = draw(v, max(640, width), target)
            if img.width > width:
                img = img.resize((width, round(img.height * width / img.width)), 1)
            self.photo = tk.PhotoImage(
                data=f"P6\n{img.width} {img.height}\n255\n".encode() + img.tobytes(), format="PPM"
            )
            self.picture.configure(image=self.photo)
            feed.window_create("end", window=self.picture)
            feed.insert(
                "end", f"\n帧 {v['frame']} · " + ("点图返回全图" if target else "点图放大该处") + "\n", "good"
            )
            feed.insert("end", "绿己方  蓝盟友  红敌军  橙叉失联\n黄资源  青圈侦察  白箭头目的地\n黑幕未知 · 深蓝水域 · E 敌情数\n", "muted")
            feed.insert("end", "九区探索率（采样估计）\n", "good")
            for i, (zone, n) in enumerate(v["coverage"].items()):
                feed.insert(
                    "end",
                    f"{zone} {str(n)+'%' if n is not None else '—'}" + ("\n" if i % 3 == 2 else "  "),
                    "muted",
                )
            feed.yview_moveto(0)
            self.key = key
        except Exception as exc:
            feed.insert("end", "暂时无法显示地图 " + type(exc).__name__, "bad")
        finally:
            feed.configure(state="disabled")
