# Claude Code "Supervisor" setup

> A personal setup, shared as it is: no support, no promise that it fits your machine. It was written for
> Ubuntu + GNOME on Wayland + the Ptyxis terminal + the claude-hud plugin; everything else needs adapting.
> It is the status writer behind the [Agent Office](../README.md) window in this repository.
> On a Mac: [`macos/supervisor`](../README.md#supervisor), which shares `claude-watch` with this one.

This README is written for a Claude Code agent that will install and adapt this on its user's own
workstation. Read it fully before touching anything. Everything personal has been replaced by
placeholders (`<USER>`, `<SLACK_USER_ID>`, `<SLACK_CHANNEL_ID>`, `__HOME__` …); there are no
credentials in this package and none are needed — Slack/Gmail/Calendar access comes from the
user's own claude.ai connectors.

## What it is

One person runs many long-lived Claude Code sessions (one per topic, each in a terminal tab).
Instead of visiting each tab, they talk to one session, the **Supervisor**, which watches the
others, reminds the user what is waiting on them, routes requests, and keeps notifications few.

Three layers, cheapest first:

| Layer | What | Cost | Runs |
|---|---|---|---|
| `claude-watch scan` | Python, **no LLM**. Reads `claude agents --json`, session transcripts, the HUD context cache, plan usage, the checker inbox. Writes `status.json` and appends new events to `events.jsonl`. | none | systemd user timer, every 20 s |
| `claude-checker` | Headless `claude -p --model sonnet`, read-only Slack + Gmail tools only, structured output. Finds messages that need the user and closes items that were handled. Writes `inbox/<ts>.json`. | ~Sonnet, a few turns per run | timer: every 5 min 09–20, every 30 min otherwise |
| Supervisor session | A normal interactive session in `~/supervisor` (role = `session/CLAUDE.md`). Runs `claude-watch wait` as a background task; it is re-invoked only when events exist, handles them, starts a new waiter. | only when something happens | pinned tab, always open |

Flow: `claude-checker → inbox/*.json → claude-watch scan → events.jsonl → claude-watch wait
(background task in the Supervisor) → Supervisor judges → SendMessage to a session / PushNotification
to the user / pending.json`.

Each event is emitted once (dedupe keys in `seen.json`, pruned after 14 days). `wait` prints
undelivered events as JSON lines and marks them delivered under a flock.

Helpers that are not strictly part of the loop:

- `claude-tabs` — records which sessions are open in Ptyxis tabs, restores them after login
  (pinned sessions first), and restarts idle tabs onto a new Claude Code version while the user
  is away. The pinned Supervisor gets a `resume_prompt` so it restarts its waiter.
- `claude-versions-prune` — deletes old Claude Code native binaries daily.
- `hooks/tab-notify.py` — tab title markers + desktop notification on permission prompts/turn
  end. It writes `$XDG_RUNTIME_DIR/claude-tabs/<pid>.bell`, which `claude-watch` treats as
  "waiting".
- `systemd-user/claude-rc.service` — optional: a Remote Control server in tmux.
- The Agent Office window (the rest of this repository) reads `status.json` / `pending.json` and writes
  `requests/`.

## Events (emitted by `claude-watch scan`)

| type | when | Supervisor's reaction (see CLAUDE.md) |
|---|---|---|
| `waiting` | session status `waiting` (permission prompt/question) ≥ 1 min, or tab bell ≥ 15 min, user has not typed since | remind the user; never answer for them |
| `your_move` | turn ended with a question to the human ≥ 15 min ago, no reply | remind |
| `context` | context ≥ 70 % (re-armed below 50 %) | ask that session to save state to memory notes |
| `usage` | 5-hour / 7-day plan usage ≥ 80 / 95 % (once per reset window) | tell the user with the reset time |
| `finding` | checker wrote Slack/Gmail findings | check `claude-watch human` first (did the user already hand it to a session?), then digest / pending.json |
| `pinned` | a pinned session is not running | `claude-tabs restore` |
| `morning` | once a day at/after 08:50 | one morning brief push (queued items, calendar, open threads) |
| `checkin` | 12:00 / 15:00 / 18:00 / 21:00 | look back/ahead 3 h; push only if new |
| `check` | a `checks.json` slot is due and that session is idle and not engaged | SendMessage the read-only check task to that session |
| `memory` | shared `MEMORY.md` > 18 KB | fold lines into hub notes |
| `compact_request` | a UI wrote `requests/<ts>.json` with `action: compact` | ask the session to save, then write `<ts>.saved` |

Not an event: the **nudge sound** — `claude-watch` plays `~/Music/system/nudge.mp3` once per item
that has waited ≥ 15 min (session wait/question or a pending.json item); skipped 19:00–10:00 and
while the screen is locked. Supply your own sound file or leave it absent (then nothing plays).

Only messages with transcript `origin.kind == "human"` count as the user's; messages from other
sessions (`peer`) do not. "Engaged" = the user typed to a session in the last 10 min; the
Supervisor never messages an engaged session.

## Files and paths

```
~/bin/claude-watch, claude-checker, claude-tabs, claude-versions-prune
~/supervisor/CLAUDE.md, .claude/settings.json (+ settings.local.json: allow SendMessage)
~/.config/systemd/user/claude-{watch,checker,tabs-snapshot,tabs-autorestart,versions-prune}.{service,timer}
~/.config/claude-supervisor/checks.json      scheduled topic checks: session, hours ("8-22" or [1, 11]), window_h, task
~/.config/claude-supervisor/quiet.json       optional leave/quiet mode (read by the Supervisor, not by the scripts)
~/.config/claude-tabs/pinned.json            sessions that must always run: name, cwd, prompt, resume_prompt
~/.config/autostart/claude-tabs-restore.desktop
~/.claude/hooks/tab-notify.py
~/.local/state/claude-supervisor/            (mode 700)
    status.json            rewritten every scan: one row per session + usage  → `claude-watch status`, UIs
    events.jsonl           last 500 events, `delivered` flag (+ events.jsonl.lock)
    seen.json              dedupe keys: fired, first_wait, ctx_fired, held, nudge_armed
    usage.json             plan usage; written by the claude-hud plugin (display.externalUsageWritePath)
    inbox/<ts>.json        checker findings; renamed to .done once turned into an event; removed after 7 days
    pending.json           Slack/Gmail items waiting on the user; written by the Supervisor, pruned by the checker
    pending-resolved.jsonl audit trail of pruned items
    requests/<ts>.json     requests from a UI (compact button); answered with <ts>.saved
    nudge.log
    checker/schema.json    JSON schema of the checker's structured output (shipped in state-examples/checker/)
    checker/state.json     last_ok + last 1000 seen message ids
    checker/runs.jsonl     tokens/cost per run (last 2000)
```

`state-examples/` holds a synthetic example of each format (no real data).

## Requirements

- Linux with systemd user units, Python 3 (stdlib only).
- Claude Code features: Remote Control (`remoteControlAtStartup`), **SendMessage / ListAgents**
  (cross-session messages), **PushNotification** (`agentPushNotifEnabled` in the Supervisor's
  settings), background Bash tasks (`run_in_background`), `claude agents --json`, headless
  `claude -p` with `--json-schema`, `--allowedTools`, `--permission-mode dontAsk`, shared auto memory
  (`autoMemoryDirectory`).
- claude.ai connectors: **Slack** and **Gmail** (checker + Supervisor), **Google Calendar**
  (morning brief / check-ins). The checker hard-codes the tool names `mcp__claude_ai_Slack__*` /
  `mcp__claude_ai_Gmail__*`; check yours with ToolSearch and adjust `READ_TOOLS` / `DENY`.
- `claude-hud` plugin (0.6.0 here) for two inputs: per-session context % (`~/.claude/plugins/claude-hud/context-cache/`)
  and plan usage (`display.externalUsageWritePath` → `~/.local/state/claude-supervisor/usage.json` in
  `~/.claude/plugins/claude-hud/config.json`). Without it `context` and `usage` events simply never fire.
- Written for Ubuntu 26.04 + GNOME (Wayland) + **Ptyxis**. Terminal-specific parts: `where()` in
  `claude-watch` (keeps only sessions under `ptyxis-agent` or tmux), all of `claude-tabs`, the AT-SPI
  tab lookup in `tab-notify.py`, `gdbus` screen-lock/idle checks, `paplay`, `notify-send`.
  On another terminal/OS: adapt `where()` first; `claude-tabs` and `tab-notify.py` are optional.
- `claude-tabs restart` types the resume command into the tab with `TIOCSTI`, which needs
  `sudo -n /usr/bin/python3` (CAP_SYS_ADMIN). Skip the autorestart timer if you don't want that.

## Install

1. Read the four scripts in `bin/` and `session/CLAUDE.md` (you are about to run them
   on a timer). Show the user what will be installed.
2. `./install.sh -n`, then `./install.sh`. It copies files, substitutes `__HOME__`, never
   overwrites, enables nothing.
3. Adapt (next section). `claude-checker` exits with an error until its placeholders are set.
4. Merge `hooks/settings-hooks.example.json` into `~/.claude/settings.json` (don't replace existing
   hooks; skip on a non-Ptyxis terminal).
5. Test by hand: `claude-watch scan && claude-watch status`; `CHECKER_TEST=1 claude-checker`
   (test mode: ignores saved state, prints findings, writes nothing).
6. Enable what you want:
   `systemctl --user daemon-reload && systemctl --user enable --now claude-watch.timer claude-checker.timer claude-tabs-snapshot.timer claude-versions-prune.timer`
   (`claude-tabs-autorestart.timer` and `claude-rc.service` only if wanted).
7. Start the Supervisor: `cd ~/supervisor && claude -n SUPERVISOR "<prompt from pinned.json>"`.
   Its SessionStart hook reminds it to start `claude-watch wait` in the background.

## What you must adapt

- **`~/bin/claude-checker`**, constants at the top: `USER_NAME`, `USER_ROLE`, `SLACK_UID`,
  `COMPANY_DOMAIN`, `ALERT_CHANNELS`, `DEV_CHANNEL`, `LANGUAGE`; the "problems they would own" list in
  prompt step 1d; `DENY` (list your other MCP servers so their tools stay out of the context);
  drop steps 1c/1d if there are no such channels. Timer hours in `claude-checker.timer`.
- **Session names**: the Supervisor session must be named `supervisor` (case-insensitive;
  `SUPERVISOR` constant in `claude-watch`). Names in `checks.json` and `pinned.json` must match the
  names `claude agents` / ListAgents print.
- **`checks.json`**: your own scheduled checks, or `[]`.
- **`quiet.json`**: create only for leave periods; see `quiet.example.json`.
- **`session/CLAUDE.md`** (installed as `~/supervisor/CLAUDE.md`): `<USER>`, `<HOST>`, `<ROLE>`, `<LANGUAGE>`, push rules, quiet hours.
  The SendMessage texts in it are in English; translate if the sessions work in another language.
- **`claude-watch` constants**: thresholds (`WAIT_MIN`, `PROMPT_WAIT`, `CTX_HIGH`, `USAGE_STEPS`),
  `NUDGE_QUIET`, `NUDGE_SOUND`, morning/check-in hours (in `scan()`), `MEMORY_IDX` (assumes sessions
  start in `~`, so the project slug is `$HOME` with `/` → `-`).
- **`session/.claude/settings.json`**: `autoMemoryDirectory` must point at the same memory dir
  your other sessions use, so the Supervisor shares their notes.
- Notification texts (`claude-tabs`, `tab-notify.py`) are English; translate if you like.

## Rules worth keeping

- The Supervisor never answers a prompt for the user and never claims their approval to another
  session; other sessions never treat its messages as approval.
- Its own outward actions (Slack, e-mail, anything state-changing) need the user's explicit OK.
- The checker is read-only by construction: allowlist of read tools + `dontAsk` + write-tool denylist.

## Not included

Memory notes, transcripts, real state files, the nudge sound file, the status-line script,
and any permission-classifier plugin.
