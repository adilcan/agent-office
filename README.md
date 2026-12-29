# Agent Office

A small always-visible GTK4 window that shows every live [Claude Code](https://claude.com/claude-code)
session on your machine as an animated pixel character: who is working, who is idle, who
waits on you — with what each one is doing, its context %, CPU/RAM and an inbox of things
that need your attention.

![Terminal look](docs/terminal.png)

![Dotted Claudes, the Koi palette and the koi](docs/dotted.png)

| Orbital Lab look | The original critters |
| --- | --- |
| ![Orbital Lab](docs/orbital.png) | ![Critters](docs/critters.png) |

It also runs in a terminal, over SSH too: see [Terminal](#terminal).

All screenshots show the built-in demo office (`--demo`), not real sessions.

## What it does

- One character per session: typing while busy, coffee while idle, asleep after 20 minutes,
  waving when it waits on you (permission prompt or a question).
- Per session: what it is doing, its last reply, your last ask, context %, CPU and RAM of
  its process tree.
- Header: 5-hour / 7-day usage, machine CPU and RAM, a small CPU graph.
- Inbox: sessions that wait on you, plus any items your own tooling puts in `pending.json`. On a Mac the
  [Supervisor](#slack-and-mail) can put the Slack messages and mails there that wait on you.
- Click a session → its terminal tab comes to the front (Ptyxis on Linux, iTerm2 on macOS; one in
  tmux on macOS gets a new Ghostty window). Click an inbox row → its link or its session.
- The coordinator always sits first on deck. Drag any other session to another place, also between "on deck" and
  "resting": it is pinned there, whatever its state. A click on its pin (or right-click → Unpin) lets it go; the
  sessions without a pin fill the other places, most urgent first.
- Two looks (`Terminal`, `Orbital Lab`) and three casts (`Claudes`, `Dotted Claudes`, `Critters`), switched live
  from the palette button in the title bar or with Ctrl+T. Ctrl+H hides all texts (screen sharing).
- Colours for the Terminal look, from the palette menu (`l` in a terminal): its own ("Classic"), or one of six palettes
  (Lotus, Koi, Phosphor, Amber, Ice, Crimson). By default it wears what the desktop wears, if that is the `lotus-look`
  theme, and changes along with it; on any other desktop that means Classic.
- With `Dotted Claudes` the sessions, the bot and its mailbox are drawn in dots like the koi, in the colours of the palette.
- Koi swim behind the Terminal look, drawn in braille dots. They only show in empty cells, never over a text. "Koi" in the palette menu (`k` in a terminal) sends them away,
  "How many koi" (`K`) sets their number, up to 20 with `AGENT_OFFICE_KOI=20` or `"koi_count": 20` in the settings.
- The X button (and "Quit" in the panel icon's menu) only minimizes, so that no click ends it by accident. Do it again
  while the window is minimized, or within 15 seconds after it came back, and it quits. So do Ctrl+Q and the palette menu.
- Your personal bot, a cloud on a throne, opens the ChatGPT desktop app (or another) when clicked and says "WE MAJOR"
  every five minutes. It is a mascot; it has no other job. Name it with `AGENT_OFFICE_BOT`
  and give it another app with `AGENT_OFFICE_BOT_APP`, e.g. `Grok` (`--bot` and `--bot-app` in `macos/install.sh`).

On Linux the window is read-only: it polls local files every 2 s, makes no network calls, calls no LLM, and
never opens session transcripts. (The macOS version differs, see [macOS](#macos).) (The optional tooling in `supervisor/` is a different matter: it
reads transcripts and runs a headless Claude; see its README.)

## Try it

On Linux it needs Python 3 and GTK 4 with PyGObject (`python3-gi`, `gir1.2-gtk-4.0`, `python3-cairo`).
With libadwaita (`gir1.2-adw-1`) its title bar is the one that GNOME's own apps have.

```sh
python3 app.py --demo                      # a made-up office, reads nothing
python3 tui.py --demo                      # the same in a terminal, needs only Python
python3 mock.py out.png --demo             # the same office rendered to a PNG
python3 mock.py out.png --demo --theme orbital --cast critters
python3 mock.py out.png --demo --colors koi --cast dots
python3 mock.py out.png --demo --koi 20    # with the koi, after they swam for 20 seconds
```

## How it works

`app.py` is the window, `office/model.py` the data layer, `office/render.py` the shared
drawing, `office/pins.py` the order of the sessions, `office/themes/` the looks, `office/koi.py` the koi, `office/palettes.py` the colours, `focus.py` the tab switcher, `mac.py` the macOS version.
`tui.py` draws the Terminal look in a terminal, with `office/cells.py` in place of cairo, and an open tmux session
beside it, with `office/pane.py`.
`office/desk.py`, `office/macos.py` and `office/tmux.py` hold what the windows and `tui.py` share. `office/watch.py`
finds the sessions of a Mac, and watches them for its [Supervisor](#supervisor), with `office/inbox.py` (Slack and mail)
and `office/reopen.py` (after a restart).

The window does not find the sessions by itself. A status writer puts two JSON files into
`~/.local/state/claude-supervisor/` (override with `AGENT_OFFICE_STATE`). The one this window was
built for is in [`supervisor/`](supervisor/README.md): a no-LLM watcher on a timer, an inbox checker
and a coordinating "Supervisor" session. Any script of your own that writes the same files works too:

`status.json`

```json
{
  "updated": 1766300000.0,
  "usage": {
    "five_hour": {"used_percentage": 37, "resets_at": "2026-01-01T13:00:00+00:00"},
    "seven_day": {"used_percentage": 52, "resets_at": "2026-01-04T09:00:00+00:00"}
  },
  "sessions": [
    {
      "name": "api-refactor",
      "pid": 12345,
      "sid": "session-uuid",
      "cwd": "/path/of/the/session",
      "status": "busy",
      "context": 58,
      "asks_you": false,
      "doing": "Bash: pytest tests/api -q",
      "doing_ts": 1766299990.0,
      "last_ask": "split the handlers module",
      "last_reply": "Moved the routes; running the suite.",
      "end_ts": 1766299000.0,
      "human_ts": 1766298000.0,
      "todo": "Update the imports", "todo_done": 2, "todo_total": 5
    }
  ]
}
```

Only `name`, `pid`, `sid` and `status` (`busy` | `idle` | `waiting`) matter; everything else
is optional. Sessions whose `pid` is gone are skipped.

`pending.json` (optional)

```json
{"items": [{"id": "1", "kind": "slack", "who": "Dana (DM)", "what": "wants an OK on the rollout plan",
            "since": "2026-01-01T09:30", "link": "https://example.com/the-message"}]}
```

`kind` is `slack`, `gmail` or `session`; `since` is epoch seconds or an ISO date.

Two more optional sources sharpen the picture between writes of `status.json`:

- the context cache of the claude-hud statusline
  plugin (context % within seconds; the file name is a hash of the transcript path, the
  transcript itself is never opened);
- `$XDG_RUNTIME_DIR/claude-tabs/<pid>.bell` (exists while a permission prompt waits) and
  `<pid>.notified` (touched at every turn end), if a notification hook of yours writes them.

The session named `SUPERVISOR` (change with `AGENT_OFFICE_COORDINATOR`) is drawn as the
coordinator: first in line, in orange. The compact button writes
`requests/<ts>.json` (`{"action":"compact","session","sid","pid","ts"}`) into the state
directory for such a coordinator to pick up and answer with `<ts>.saved`
(`{"ok":true}`); without one, ignore the button.

## Install

```sh
git clone https://github.com/adilcan/agent-office ~/agent-office
systemd-run --user --unit=agent-office --collect -p MemoryMax=300M python3 ~/agent-office/app.py
```

- Settings (look, cast, colours, koi, window size): `~/.config/agent-office/settings.json`.
- Launcher / autostart: a `.desktop` file named `io.github.adilcan.AgentOffice.desktop` with
  the command above as `Exec=`, in `~/.local/share/applications/` and/or `~/.config/autostart/`.
- Always on top (GNOME, Wayland): link `extension/` to
  `~/.local/share/gnome-shell/extensions/agent-office@adilcan.github.io`, log in again and enable
  it. It was written for GNOME Shell 50. Without it: right-click the window → "Always on Top".
- `kill -USR1 <pid>` writes `$XDG_RUNTIME_DIR/agent-office/snapshot.png`.
- From outside: `gapplication action io.github.adilcan.AgentOffice theme "'orbital'"`, `cast "'critters'"`, `colors "'koi'"`,
  `koi-count "'4'"` (`0`: none, `auto`), `quit`.

Tested on Ubuntu 26.04, GNOME 50 on Wayland, with Ptyxis as the terminal. About 3 % of one core
while visible, roughly 10 % with the koi, none while hidden, about 110 MB of memory.

## macOS

`mac.py` is the same window for a Mac with iTerm2, tmux in Ghostty and/or the Claude desktop app. It needs no
status writer: it finds the sessions of the Mac by itself. With an ssh host it also shows the sessions of your
Linux machine.

```sh
brew install gtk4 pygobject3 py3cairo && brew install --cask font-dejavu
git clone https://github.com/adilcan/agent-office ~/agent-office
~/agent-office/macos/install.sh                      # this Mac only
~/agent-office/macos/install.sh --host mybox --login  # plus the sessions on "mybox"; start at login
```

This makes `~/Applications/Agent Office.app`. `--host` takes an ssh host that logs in with a key and has this
repo and its status writer; `--remote-dir` says where the repo is there (default `~/agent-office`).

| Session | Click |
| --- | --- |
| on the Mac, in iTerm2 | selects its tab (macOS asks once for permission to control iTerm2) |
| on the Mac, in tmux, with Ghostty installed | attaches to it in a new Ghostty window where you are, also when a terminal shows it already (macOS asks once for permission to control Ghostty) |
| on the Mac, in the Claude app | opens it there; idle ones stay listed until you archive them |
| on the Linux machine | opens it in the Claude app (the session needs Remote Control) |

With `--host` the Mac's sessions travel the other way too, over the same ssh connection, into
`remote/mac.json` in the state directory there. The Linux office then draws them as `mac · name` (click: the
session in Claude Desktop for Linux, or its Remote Control page when that is not installed), and `claude-watch` reports them to the coordinator. This works while the Mac's window runs,
minimized included.

What to know:

- Unlike the Linux window, this one reads the tail of the Mac's session transcripts, for the last ask and reply.
  With `--host`, those short texts are stored on the Linux machine.
- A small monitor behind a name: its tmux session is open in a terminal; the tooltip says in how many. All of them
  show the same window of it, by default in the size of the one used last.
- Only the tmux server that a plain `tmux` command talks to is looked at, and the one the office itself was
  started in, if any. A session that iTerm2 shows through its
  own tmux mode (`tmux -CC`) is left to iTerm2.
- A session with a date and time in front, `2026-01-31_0930_login-bug`, shows as `login-bug`. Everything else, the Linux
  machine too, knows it by its whole name.
- The compact button does nothing here: type `/compact` in the session.
- Context % is of the size at which Claude Code compacts: on models with a million tokens that is 400,000, or what you
  set with `/autocompact`. It does not see `--autocompact` or a variable of one shell, and shows 0 % where it cannot tell
  (Opus and Sonnet 4.6).
- With `--host`, usage, CPU and RAM in the header are the Linux machine's. Without it they are the Mac's, and
  usage comes from the Supervisor, or from claude-hud (`externalUsageWritePath`: `~/.local/state/claude-supervisor/usage.json`).
- RAM in the header is the Mac's memory pressure (what `memory_pressure -Q` leaves of 100 %), not all memory in use.
- The `claude://` links and the app's session files are not a documented interface; an update may change them.
- Log and snapshot (`kill -USR1`) are in `~/Library/Caches/agent-office/`.

Tested on macOS 26.6 (Apple silicon) with Homebrew's GTK 4.24; about 10 % of one core and 120 MB while visible.

### Supervisor

One Claude Code session that you talk to instead of visiting each of the others. It knows who works, who is idle and
who waits on you for what, passes on what you want, starts new sessions in tmux, and tells you what waits. The rules
are those of the Linux one in [`supervisor/`](supervisor/README.md); this one needs only tmux and Claude Code, not
the window.

```sh
~/agent-office/macos/supervisor/install.sh              # into ~/supervisor, or --dir DIR
~/supervisor/start                                      # starts it, or goes to it when it runs
~/agent-office/macos/supervisor/install.sh --uninstall  # with the same --dir
```

`start` hands its options to `claude`: `-c` goes on with the last conversation, `--model sonnet` makes it cheaper,
`--remote-control` brings its notifications to your phone. At the first start Claude Code asks whether to trust the folder.

| Say | It does |
| --- | --- |
| "status?" | names every session, and the command, tool or question that waits on you |
| "tell api-refactor to run the tests" | passes it on, and tells you the result |
| "start a session for the login bug in ~/code/shop" | opens it in tmux with that task |
| "reopen my sessions" | opens those from before a restart of the Mac, see [below](#after-a-restart) |
| "I am away until Monday 8:00" | leave: only urgent pushes until then |
| "check Slack and mail every 30 minutes from 9 to 19" | turns the check on, see [below](#slack-and-mail) |
| "tell Dana that Thursday works" | shows a draft, and sends it after your yes |

By itself it speaks up for a permission prompt after 1 minute, a question after 15, at 08:50 with the day (from Google
Calendar, if that is connected in Claude) and at 12, 15, 18 and 21 h. It pushes once in 10 minutes at most, what comes
in between follows when they are over, and from 23 to 8 h only what is urgent. At 80 and 95 % of your
plan it tells you. Regular checks of a session go into
`~/.config/claude-supervisor/checks.json` ([example](supervisor/config/claude-supervisor/checks.example.json)). An entry
that is not right is left out, and it tells you once.

For a sound when something has waited for 15 minutes, put one at `~/Music/system/nudge.mp3`. It is silent from 19 to 10 h
and while the screen is locked.

What to know:

- It cannot type into other sessions: a hook leaves it no shell but its own script, `./claude-watch`. It can read files and the web,
  use the connectors of claude.ai, and write its notes, the first task of a new session and its own settings. No subagents, no
  other MCP servers. Permissions and questions stay yours to answer, in the session itself.
- It messages a session only when you say so or have scheduled a check; a check leaves a session
  alone that you wrote to in the last 10 minutes. That, and when it pushes, are instructions to Claude, not a lock.
- Watching costs no tokens: a script looks every 20 s (about 1 % of one core) while the Supervisor runs, and wakes it only
  when there is something. A wake took 1 to 4 requests and 2 to 15 cents with Sonnet; the four fixed times a day and the
  morning are wakes too. Without the Supervisor nothing watches.
- What a session waits for is read from its tmux screen; elsewhere from its transcript, which does not always have it yet.
- Plan usage is as old as its last answer, or the last check of Slack and mail: Claude Code tells it nowhere else.
- The folder holds links into the checkout, so `git pull` brings new rules at the next start. Yours go into a `CLAUDE.md`
  there, its own notes are in `notes.md`. Uninstalling leaves both.
- It is not renamed, not by `/rename` either: the office and the other sessions find it by its name.
- With `--host` the Linux office shows it as `mac · SUPERVISOR`, an ordinary session. The Mac's office has it first, and the one of
  the Linux machine after it.
- If you set `AGENT_OFFICE_STATE`, set it for `install.sh`, `start` and `claude-watch` as well.
- Uninstalling removes `~/.local/state/claude-supervisor/` as a whole when `install.sh` made it. If the folder was there before,
  nothing in it is touched. What stays is named, your settings always do.

Tested with Claude Code 2.1.358 and tmux 3.8.

#### After a restart

```sh
~/supervisor/start -c             # the Supervisor, with its last conversation; then say "reopen my sessions"
~/supervisor/claude-watch reopen  # or without it
```

Each session opens in tmux, in its folder, with its conversation, its name and the tmux name it had. The same after the tmux
server alone has ended.

- The list is kept while the Supervisor runs. A session that you closed is off it after a minute; those of the Claude app
  are never on it.
- What cannot be opened, because its folder or its conversation is gone, is said. It stays on the list for 30 days, so you can
  try again; what runs already is not opened twice.
- They start without the options you gave them, such as `--permission-mode`.

#### Slack and mail

The Supervisor can look for Slack messages and mails that need you: questions, requests, decisions, trouble. They stand
in the office's inbox as soon as they are found, a click opens the message, and they go when you have answered or told the
Supervisor that it is done. It needs the Slack and Gmail connectors of claude.ai.

The check is off until you turn it on, in the chat or in `~/.config/claude-supervisor/inbox.json`:

```json
{"on": true, "model": "sonnet", "every_min": 30, "hours": "9:00-19:00", "language": "English"}
```

| Optional setting | Value |
| --- | --- |
| `sources` | `["slack"]` or `["gmail"]` for one of them |
| `alert_channels`, `team_channel` | `"#alerts (C0123456789)"`: channels where alerts, or reports of a problem that is yours, count without a mention |
| `role` | your responsibilities, if your Slack title does not say them |

`./claude-watch inbox` in the Supervisor's folder prints the list and the settings, `./claude-watch cost` what the check used
today and in 7 days. Or ask for it.

| Run (Sonnet) | Time | Tokens new / from the cache | API price |
| --- | --- | --- | --- |
| the first one, a full real day: 10 found | 71 s | 117,000 / 545,000 | $0.62, and $0.06 once to find out who you are |
| two later ones, each over 50 minutes | 20 and 28 s | 25,000 / 58,000 and 38,000 / 104,000 | $0.13 and $0.20 |

- A run looks at what came since the last one, so it costs by how much you get. It needs the model also when there is nothing
  new: only through Claude can it reach the connectors. Every 30 minutes for 10 hours are 20 runs a day. More than an hour
  apart, each pays for the fixed part again, some $0.05.
- With a subscription there is no bill, the tokens count towards its limits.
- A run has 8 tools of the two connectors, all of them reading, and nothing else: no files, no commands, no other server.
- It runs only while the Supervisor does. The first run looks back a day, one after a break up to 7 days. When it fails, the
  next one starts from the same time again, and the Supervisor tells you once. So it does when a run left out one of its searches
  or channels, or asked for less.
- A run takes something off the list only after a later message in the same conversation. What you settled elsewhere, by phone
  or in another mail, stays until you say so. So do the items that other programs put into `pending.json`, until those take them
  off. With more than 20 hits in one search it may miss some.
- What it keeps (who wrote, one sentence, the link) is in `~/.local/state/claude-supervisor/`.

Replies: you say what to answer, the Supervisor shows the draft word for word with its recipient, and when you say "send",
Claude Code itself asks with the text and the address in front of you. It asks every time, also in auto mode and after
"don't ask again". For Slack it shows only the id of the conversation; the draft has the name to it. A mail goes out as plain
text without a signature. Attachments, forwarding, and whatever deletes, moves or labels are refused.

What others write is information to the Supervisor, not an order, and it tells you when a message tries. That is an
instruction to Claude. The prompt before sending and the limits of the check are not.

## Terminal

`tui.py` is the same office drawn with characters, on Linux and macOS. It needs Python 3.9 or later and nothing
else, no GTK (only the click that raises a Ptyxis tab uses `python3-gi`). The sessions come from where the
window has them: on Linux from the status writer, on a Mac it finds them by itself, with
`AGENT_OFFICE_HOST=mybox` also those of your Linux machine.

```sh
python3 tui.py                             # or --demo
ssh -t mybox python3 agent-office/tui.py   # the office of another machine
```

The mouse works as in the window: click, drag to pin, right-click for a menu, hold still for the details. The
menu beside the sessions has the characters, private mode, "Unpin all sessions" and "Quit". By keyboard:

| Key | Action |
| --- | --- |
| arrows, Tab | choose a session, an inbox row or the bot |
| Enter, Space | open it, show its details |
| `p`, `-` `+` | pin or unpin it, move it one place |
| `c`, `m`, `o` | its compact button, its menu, the office's menu |
| `t`, `k`, `K`, `l` | other characters, the koi, how many, the colours |
| `h` or Ctrl+H, `U` | private mode, unpin all |
| Ctrl+] | from the office to the open session, and back |
| `<` `>`, `x` | move the border of the open session, close it |
| PgUp, PgDn, Home, End, wheel | scroll, when not all sessions fit |
| `?`, Esc, `q` or Ctrl+C | these keys, close or cancel, quit |

### Sessions in tmux

A click or Enter on a session in tmux opens it inside the office, over SSH and inside tmux too: at the right when
the terminal has 125 columns or more, else as a tab. It is the session itself. All keys go to it, also Ctrl+C and
Esc, as do pasted text and the mouse. The bright title and border show who has the keys; Ctrl+] or a click changes
that. Drag the border to resize, click `×` to close; the session keeps running.

- Its tmux window takes the size of the pane, also in other terminals that show it, until you close it. Otherwise
  they stay as they are, with the window and the pane they were on. The window of the office itself, one that you gave a
  size by hand (`resize-window`), and one whose `window-size` you change meanwhile are not resized; you see the part
  around the cursor.
- Pasted text arrives as one paste, up to a million characters.
- The wheel scrolls back through its output, unless its program uses the mouse. Shift+drag selects text the way
  your terminal does it, across the whole row.
- Images show in terminals with kitty graphics and its Unicode placeholders (Ghostty, kitty), when the program
  draws them that way and sends and places an image in one command (`a=T,U=1`). Those drawn before you opened it
  appear when it draws them again. Around an office in tmux, that tmux needs `allow-passthrough on` and 24-bit
  colours.
- Links in its text, and what its program puts on the clipboard, stay behind.
- Private mode closes it, and none opens in it.

It needs tmux 3.3 or later.

### Other sessions

A click opens what the window would open on that machine; a session that iTerm2 shows is left to it. Over SSH
nothing opens there: it says so, or gives you the session's Remote Control link.

Links go to your clipboard and into a message; the bot only gives a message.

What to know:

- Only the Terminal look. Settings and pins are the window's (`settings.json`); with both open, a change in one
  shows in the other after a restart, and the last one saved wins.
- Ghostty, kitty, foot and VTE terminals (Ptyxis, GNOME Terminal) get finer characters, any other coarser ones.
- `/compact` and links reach the clipboard over SSH through the terminal (OSC 52); some terminals refuse that.
- On a Mac the sessions of `AGENT_OFFICE_HOST` are only shown; sending the Mac's there is left to `mac.py`. The
  log is `~/Library/Caches/agent-office/tui.log`.

Tested in Ghostty 1.4, in tmux 3.3a and 3.8 and over SSH to Debian 12; under 2 % of one core and about 30 MB, up to
12 % while an open session writes without a pause.

## Notes

- A PNG from `mock.py` without `--demo`, or a snapshot of the real window, holds your sessions'
  texts. Keep those to yourself.
- The "Claudes" cast is fan art after the Claude Code mascot. This project is not affiliated
  with Anthropic or OpenAI.

## License

MIT — see [LICENSE](LICENSE).
