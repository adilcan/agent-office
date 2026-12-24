#!/bin/zsh
# Sets up the Supervisor for the Claude Code sessions of this Mac: a folder with two links into this checkout.
#   install.sh [--dir DIR] [--uninstall]
#     --dir        the folder it lives in, default ~/supervisor
#     --uninstall  removes the links and what was written from here; everything else stays, and is named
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
state=${AGENT_OFFICE_STATE:-$HOME/.local/state/claude-supervisor}

if (( uninstall )); then
  ours $dir/start || { echo "Not installed in $dir. Another folder: --dir" >&2; exit 1; }
  if [[ -s $state/waiter && $(ps -o command= -p ${"$(<$state/waiter)"#* }) == *"--name SUPERVISOR"* ]]; then
    echo "SUPERVISOR still runs. End it first (/exit), then uninstall." >&2; exit 1
  fi
  for f in ${(k)links}; do ours $dir/$f && rm $dir/$f; done
  # One by one: the folder is the office's, and other scripts write there too. Names they also use go only when it ran here.
  gone=($state/{waiter,handed.json,later.json,sessions.json,seen.json.new,reopen.lock,usage.lock,pending.lock})
  if [[ -e $state/scan.lock ]]; then
    gone+=($state/{seen.json,status.json,events.jsonl,events.jsonl.lock,nudge.log,scan.lock} $state/requests/<->.<->.(json|saved|done|expired)(N))
  fi
  if [[ -e $state/checker/lock ]]; then
    gone+=($state/checker/{state,me,tried,failed}.json $state/checker/{runs.jsonl,lock} $state/checker/run/{state.json,list.json,resolved,runs}
           $state/checker/run/inbox/<->.json(N))
  fi
  by='"by": "Supervisor"'                 # see OURS in office/watch.py
  if grep -qs $by $state/usage.json; then gone+=($state/usage.json); fi
  if grep -qs $by $state/pending.json; then gone+=($state/pending.json $state/pending-resolved.jsonl); fi
  rm -f $gone
  for d in $state/{checker/run/inbox,checker/run,checker,inbox,requests} $dir/new $dir $state; do rmdir $d 2>/dev/null || true; done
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
