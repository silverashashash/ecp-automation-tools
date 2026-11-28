#!/bin/zsh
set -eu

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
label="com.ecptools.web"
launch_agents="$HOME/Library/LaunchAgents"
plist_path="$launch_agents/$label.plist"
log_root="$HOME/ECPToolsData/logs"

mkdir -p "$launch_agents" "$log_root"

cat > "$plist_path" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${label}</string>
  <key>ProgramArguments</key>
  <array><string>${repo_root}/scripts/run-web.sh</string></array>
  <key>WorkingDirectory</key><string>${repo_root}</string>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>${log_root}/web.stdout.log</string>
  <key>StandardErrorPath</key><string>${log_root}/web.stderr.log</string>
</dict>
</plist>
EOF

plutil -lint "$plist_path"
launchctl bootout "gui/$UID/$label" 2>/dev/null || true
if ! launchctl bootstrap "gui/$UID" "$plist_path"; then
  sleep 1
  launchctl bootstrap "gui/$UID" "$plist_path"
fi
launchctl enable "gui/$UID/$label"

print "已安装并启动：$label"
print "配置文件：$plist_path"
print "日志目录：$log_root"
