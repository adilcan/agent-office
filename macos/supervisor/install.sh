#!/bin/zsh
# Sets up the Supervisor for the Claude Code sessions of this Mac: a folder with two links into this checkout.
#   install.sh [--dir DIR] [--uninstall]
#     --dir        the folder it lives in, default ~/supervisor
#     --uninstall  removes the links and what the watcher wrote; everything else in the folder stays
set -e
dir=~/supervisor uninstall=0
while (( $# )); do
  case $1 in
    --dir) dir=${2:?--dir needs a path}; shift 2 ;;
    --uninstall) uninstall=1; shift ;;
    *) sed -n '2,5p' "$0"; exit 2 ;;
  esac
done
dir=${dir:a} here=${0:A:h}
typeset -A links=(start $here/start claude-watch ${here:h:h}/office/watch.py)
ours() { [[ -L $1 && $(readlink $1) == */(macos/supervisor/start|office/watch.py) ]] }     # also of a checkout that has moved
state=~/.local/state/claude-supervisor

if (( uninstall )); then
  ours $dir/start || { echo "Not installed in $dir. Another folder: --dir" >&2; exit 1; }
  if [[ -s $state/waiter && $(ps -o command= -p ${"$(<$state/waiter)"#* }) == *"--name SUPERVISOR"* ]]; then
    echo "SUPERVISOR still runs. End it first (/exit), then uninstall." >&2; exit 1
  fi
  for f in ${(k)links}; do ours $dir/$f && rm $dir/$f; done
  rm -f $state/{waiter,scan.lock,handed.json,later.json,seen.json,status.json,events.jsonl,events.jsonl.lock}
  rm -rf $state/{checker,inbox,pending.json,pending.lock,pending-resolved.jsonl}
  rm -rf $state/{sessions.json,reopen.lock,usage.json,usage.lock,requests,nudge.log}
  rmdir $dir/new $dir $state 2>/dev/null || true
  echo "Removed the Supervisor from $dir"
  for d in $dir $state ~/.config/claude-supervisor; do [[ -e $d ]] && echo "Left: $d  ($(ls -A $d | tr '\n' ' '))"; done
  exit 0
fi

for c in tmux claude; do
  (( $+commands[$c] )) || [[ $c == claude && -x ~/.local/bin/claude ]] || { echo "$c is missing" >&2; exit 1; }
done
for f in ${(k)links}; do
  if [[ -e $dir/$f || -L $dir/$f ]] && ! ours $dir/$f; then echo "$dir/$f is not from here; move it away first" >&2; exit 1; fi
done
mkdir -p $dir/new
for f in ${(k)links}; do ln -sfn $links[$f] $dir/$f; done
echo "Installed in $dir. Start it, or go to it when it runs:  ${(q-)dir}/start"
