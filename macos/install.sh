#!/bin/zsh
# Makes "~/Applications/Agent Office.app", a launcher for mac.py.
#   install.sh [--host SSH_HOST] [--remote-dir DIR] [--bot NAME] [--bot-app APP] [--login]
#     --host        also show (and report to) this Linux machine
#     --remote-dir  the checkout over there, default ~/agent-office
#     --bot         the name under the cloud, 8 letters at most
#     --bot-app     the app a click on it opens, default ChatGPT
#     --login       start at login (a LaunchAgent)
set -e
host="" dir="~/agent-office" login=0 bot="" botapp=""
while (( $# )); do
  case $1 in
    --host) host=${2:?--host needs an ssh host}; shift 2 ;;
    --remote-dir) dir=${2:?--remote-dir needs a path}; shift 2 ;;
    --bot) bot=${2:?--bot needs a name}; shift 2 ;;
    --bot-app) botapp=${2:?--bot-app needs an app name}; shift 2 ;;
    --login) login=1; shift ;;
    *) sed -n '2,8p' "$0"; exit 2 ;;
  esac
done
repo=${0:A:h:h}
id=io.github.adilcan.AgentOffice
py="$(brew --prefix)/bin/python3"
"$py" -c 'import cairo, gi; gi.require_version("Gtk", "4.0"); from gi.repository import Gtk' 2>/dev/null || {
  echo "GTK is missing: brew install gtk4 pygobject3 py3cairo && brew install --cask font-dejavu" >&2; exit 1; }

app="$HOME/Applications/Agent Office.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
sips -z 512 512 "$repo/icon.png" --out "$tmp/icon.png" >/dev/null
sips -s format icns "$tmp/icon.png" --out "$app/Contents/Resources/icon.icns" >/dev/null
cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Agent Office</string>
<key>CFBundleIdentifier</key><string>$id</string>
<key>CFBundleExecutable</key><string>agent-office</string>
<key>CFBundleIconFile</key><string>icon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSAppleEventsUsageDescription</key><string>Shows the terminal of a Claude session (iTerm2 or Ghostty).</string>
</dict></plist>
PLIST
cat > "$app/Contents/MacOS/agent-office" <<RUN
#!/bin/zsh -l
export AGENT_OFFICE_HOST=${(q)host} AGENT_OFFICE_REMOTE_DIR=${(qq)dir} AGENT_OFFICE_BOT=${(qq)bot}
export AGENT_OFFICE_BOT_APP=${(qq)botapp}
mkdir -p -m 700 ~/Library/Caches/agent-office
exec ${(q)py} -B ${(q)repo}/mac.py >> ~/Library/Caches/agent-office/app.log 2>&1
RUN
chmod +x "$app/Contents/MacOS/agent-office"

if (( login )); then
  mkdir -p ~/Library/LaunchAgents
  cat > ~/Library/LaunchAgents/$id.login.plist <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$id.login</string>
<key>ProgramArguments</key><array><string>/usr/bin/open</string><string>$app</string></array>
<key>RunAtLoad</key><true/>
</dict></plist>
PLIST
fi
echo "Installed: $app${host:+  (with $host)}$( (( login )) && echo '  (starts at login)')"
