"""Made-up office for `app.py --demo` and `mock.py --demo`: nothing is read from the machine,
so the window can be tried (and screenshots taken) without any status writer running."""
import collections
import random
import datetime as dt
import time

from .model import HIST, HIST_SESSION, RES_EVERY, Item, Office, Session

# name, state, why, minutes in that state, context %, doing, your last ask, its last reply
CAST = [
    ("SUPERVISOR", "busy", "", 0, 31, "Read: status of all sessions", "keep an eye on everything",
     "All quiet; two sessions wait on you."),
    ("api-refactor", "busy", "", 0, 58, "Bash: pytest tests/api -q", "split the handlers module, keep the tests green",
     "Moved the routes; running the suite."),
    ("flaky-tests", "waiting", "approval", 2, 44, "Wants to run: git push origin fix/retry-timeouts",
     "find out why test_upload fails one run in ten", "The fix is ready to push."),
    ("db-migration", "waiting", "question", 7, 67, "", "plan the users table migration",
     "Should the old column stay for one release, or drop it now?"),
    ("docs-update", "busy", "", 0, 22, "Edit: docs/quickstart.md", "bring the quickstart up to date", ""),
    ("perf-profiling", "idle", "", 5, 73, "", "why is the export slow?",
     "The JSON encoder takes 80% of the time; a patch is in the notes."),
    ("ci-pipeline", "idle", "", 12, 18, "", "cache the dependencies in CI",
     "Done: the build went from 9 to 4 minutes."),
    ("release-notes", "idle", "", 3, 9, "", "draft the notes for 2.4", "Draft is in CHANGELOG.md, three items need your wording."),
    ("auth-bugfix", "idle", "", 45, 81, "", "the session cookie expires too early",
     "Fixed and covered by a test; waiting for your review."),
    ("dependency-bumps", "idle", "", 95, 36, "", "bump the minor versions", "Opened the PR; all checks pass."),
    ("design-review", "idle", "", 180, 12, "", "review the settings page mock", "Left six comments on the mock."),
    ("log-cleanup", "idle", "", 260, 5, "", "make the logs quieter", "Removed the debug lines from the hot path."),
]
ITEMS = [("m1", "slack", "Dana (DM)", "wants an OK on the rollout plan", 50),
         ("m2", "gmail", "Vendor support", "answer to your ticket — reply draft ready", 20 * 60)]
TODO = {"api-refactor": ("Update the imports in the callers", 2, 5)}


def _iso(t):
    return dt.datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


class Reader:
    def __init__(self, calm=False, n=None):
        self.calm, self.n = calm, n
        self.t0 = time.time()
        rnd = self.rnd = random.Random(5)
        v, hist = 14.0, []
        for _ in range(HIST):
            v = self._step(v)
            hist.append(v)
        self.hist = collections.deque(hist, maxlen=HIST)
        self.phist = {i: collections.deque((self._burst(c[1]) for _ in range(HIST_SESSION)), maxlen=HIST_SESSION)
                      for i, c in enumerate(CAST)}
        self.last = time.monotonic()
        self.rss = [rnd.randint(180, 620) << 20 for _ in CAST]

    def _step(self, v):
        r = self.rnd
        return max(2.0, min(97.0, v + r.uniform(-5, 5) - (v - 14) * 0.08 + (r.random() < 0.04) * r.uniform(15, 50)))

    def _burst(self, state):
        return float(self.rnd.choice((0, 0, 4, 9, 25, 60))) if state == "busy" else 0.0

    def read(self, now=None):
        now = now or time.time()
        if time.monotonic() - self.last >= RES_EVERY:
            self.last = time.monotonic()
            self.hist.append(self._step(self.hist[-1]))
            for i, c in enumerate(CAST):
                self.phist[i].append(self._burst(c[1]))
        off = Office(now=now, status_age=1.0, cpu_hist=tuple(self.hist), sys_cpu=self.hist[-1],
                     mem_total=32 << 30, mem_used=int(11.4 * 2**30), self_cpu=2.0, self_rss=96 << 20,
                     bot_unread=not self.calm)
        off.usage = {"five_hour": {"used_percentage": 37, "resets_at": _iso(now + 2.4 * 3600)},
                     "seven_day": {"used_percentage": 52, "resets_at": _iso(now + 3.2 * 86400)}}
        for i, (name, state, why, mins, ctx, doing, ask, reply) in enumerate(CAST[:self.n]):
            if self.calm and state == "waiting":
                state, why = "idle", ""
            since = self.t0 - mins * 60 if state != "busy" else 0.0
            todo, done, total = TODO.get(name, ("", 0, 0))
            off.sessions.append(Session(
                name=name, pid=1000 + i, sid=f"demo-{i}", state=state, why=why, since=since, context=ctx,
                turn_end=since, last_ask=ask, last_reply=reply, doing=doing if state != "idle" else "",
                doing_ts=self.t0 - 95 if state == "busy" else 0.0, todo=todo, todo_done=done, todo_total=total,
                cpu=self.phist[i][-1], rss=self.rss[i], cpu_hist=tuple(self.phist[i])))
        for s in off.sessions:
            if s.state == "waiting":
                off.items.append(Item(f"session-{s.pid}", "session", s.name,
                                      "needs approval" if s.why == "approval" else "asked you a question",
                                      str(s.since), session_pid=s.pid))
        if not self.calm:
            off.items += [Item(i, kind, who, what, str(self.t0 - ago)) for i, kind, who, what, ago in ITEMS]
        return off
