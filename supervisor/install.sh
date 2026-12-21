#!/bin/bash
# Copies the package into place. Never overwrites an existing file (prints "skip"), enables nothing.
# Run from this directory (supervisor/ of the repository):  ./install.sh        (./install.sh -n = dry run)
set -euo pipefail
DRY=0; [ "${1:-}" = "-n" ] && DRY=1
SRC=$(cd "$(dirname "$0")" && pwd)
SLUG=${HOME//\//-}   # Claude Code project slug of sessions started in ~ (e.g. -home-user)

put() {  # put <src> <dst> [mode]
  local src=$1 dst=$2 mode=${3:-644}
  if [ -e "$dst" ]; then echo "skip   $dst (exists)"; return; fi
  echo "install $dst"
  [ $DRY = 1 ] && return
  mkdir -p "$(dirname "$dst")"
  sed -e "s|__HOME__|$HOME|g" -e "s|__PROJECT_SLUG__|$SLUG|g" "$src" > "$dst"
  chmod "$mode" "$dst"
}

for f in claude-watch claude-checker claude-tabs claude-versions-prune; do put "$SRC/bin/$f" "$HOME/bin/$f" 755; done
for f in "$SRC"/systemd-user/*; do put "$f" "$HOME/.config/systemd/user/$(basename "$f")"; done
put "$SRC/session/CLAUDE.md" "$HOME/supervisor/CLAUDE.md"
put "$SRC/session/.claude/settings.json" "$HOME/supervisor/.claude/settings.json"
put "$SRC/session/.claude/settings.local.json" "$HOME/supervisor/.claude/settings.local.json"
put "$SRC/config/claude-supervisor/checks.example.json" "$HOME/.config/claude-supervisor/checks.json"
put "$SRC/config/claude-tabs/pinned.example.json" "$HOME/.config/claude-tabs/pinned.json"
put "$SRC/config/autostart/claude-tabs-restore.desktop" "$HOME/.config/autostart/claude-tabs-restore.desktop"
put "$SRC/hooks/tab-notify.py" "$HOME/.claude/hooks/tab-notify.py" 755
put "$SRC/state-examples/checker/schema.json" "$HOME/.local/state/claude-supervisor/checker/schema.json"
[ $DRY = 1 ] || { mkdir -p "$HOME/.local/state/claude-supervisor/"{inbox,requests,checker}; chmod 700 "$HOME/.local/state/claude-supervisor"; }

cat <<EOF

Not done on purpose (see README.md "Install"):
  - edit the placeholders at the top of ~/bin/claude-checker and in ~/supervisor/CLAUDE.md, checks.json
  - merge hooks/settings-hooks.example.json into ~/.claude/settings.json
  - systemctl --user daemon-reload && systemctl --user enable --now claude-watch.timer ... (README step 6)
EOF
