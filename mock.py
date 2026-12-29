#!/usr/bin/python3
"""Render the office to a PNG with the same code the window uses.
  --theme T  which look (see --list); default: the window's default
  --demo     a made-up office (office/demo.py); nothing is read from the machine
  --fake N   replace the sessions with N synthetic ones (layout check)
Without --demo the PNG shows your real sessions' texts: keep such files to yourself."""
import argparse
import random
import time

from office import demo, koi, palettes, render, themes
from office.themes import terminal
from office.model import Reader, Session

ap = argparse.ArgumentParser()
ap.add_argument("out", nargs="?")
ap.add_argument("--theme", default=themes.DEFAULT)
ap.add_argument("--list", action="store_true", help="list the themes and exit")
ap.add_argument("--cast", default=render.CAST, choices=list(render.CASTS), help="who plays the sessions")
ap.add_argument("--demo", action="store_true")
ap.add_argument("--calm", action="store_true", help="with --demo: nobody waiting, empty inbox")
ap.add_argument("--major", action="store_true", help="show the WE MAJOR banner")
ap.add_argument("--fake", type=int)
ap.add_argument("--scale", type=float, default=1.0)
ap.add_argument("--size", default="960x1040")
ap.add_argument("--private", action="store_true")
ap.add_argument("--hover", help="session name (or 'bot') to draw as hovered")
ap.add_argument("--colors", default=palettes.CLASSIC, type=palettes.now, choices=list(palettes.CHOICES), help="of the Terminal look")
ap.add_argument("--koi", type=float, default=0.0, metavar="S", help="with the koi, after they swam for S seconds")
ap.add_argument("--seed", type=int, help="other koi, elsewhere")
ap.add_argument("--t", type=float, default=0.4, help="animation time of the frame")
a = ap.parse_args()
if a.list or not a.out:
    for name, th in themes.all_themes().items():
        print(f"{name:10s} {th.LABEL}")
    raise SystemExit

render.set_cast(a.cast)
terminal.dye(palettes.find(a.colors))
now = time.time()
if a.demo:
    off = demo.Reader(calm=a.calm).read(now)
else:
    off = Reader().read(now)
if a.fake is not None:
    rnd = random.Random(a.fake)
    words = ["api", "docs", "tests", "ci", "db", "auth", "search", "billing", "ui", "infra",
             "cache", "queue", "logs", "deps", "perf", "release"]
    said = ["Done — the report is in the notes.", "No problems found.",
            "Waiting for the deploy window; nothing to do until then.", "Opened the PR and noted the open points."]
    off.sessions = [Session(name=f"{rnd.choice(words)}-{i + 1}", pid=i, sid=str(i),
                            state=rnd.choice(["busy", "idle", "idle", "waiting"]),
                            why=rnd.choice(["approval", "question"]), since=now - rnd.randint(30, 4000),
                            context=rnd.randint(2, 90), last_reply=rnd.choice(said),
                            last_ask="check it again and tell me what changed") for i in range(a.fake)]
    off.items = [it for it in off.items if it.kind != "session"]
    if len(off.cpu_hist) < 4:                                    # a fresh reader has no CPU history: draw one
        off.cpu_hist = demo.Reader().read(now).cpu_hist
        off.sys_cpu = off.cpu_hist[-1]
W, H = (int(v) for v in a.size.split("x"))
th = themes.get(a.theme)
hover = a.hover and ("bot" if a.hover == "bot" else next((s.sid for s in off.sessions if s.name == a.hover), None))
L, hits = themes.render_png(th, off, W, H, a.out, t=a.t, private=a.private, scale=a.scale,
                            major=1.0 if a.major else 0.0, hover=hover, koi_after=a.koi, seed=a.seed, dye=(koi.kinds(palettes.find(a.colors)), koi.rgb(terminal.BG)))
extra = " ".join(f"{k}={v}" for k in ("cols", "rows", "tier", "side", "wings")
                 if isinstance(v := getattr(L, k, None), (int, float, bool)))
print(a.out, th.NAME, W, "x", H, f"g={L.g:.2f}", extra, f"hits={len(hits)}")
