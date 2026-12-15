#!/usr/bin/env bash
# Foreground's Claude usage reporter: a Claude Code status line command.
#
# Claude Code runs it with a JSON description of the session on stdin, which for Pro and Max plans
# includes the 5-hour and weekly usage limits. It posts that JSON to Foreground's claude-usage widget,
# then prints a short status line. Foreground keeps only the usage figures and drops the rest.
#
# Set it in ~/.claude/settings.json, with Foreground's address and its EVENT_TOKEN:
#   "statusLine": {"type": "command", "command": "bash ~/.claude/foreground-usage.sh http://192.168.68.50:8080 TOKEN"}
# FOREGROUND_URL and FOREGROUND_EVENT_TOKEN in the environment (such as settings.json's "env" block) do the same.
# FOREGROUND_STATUSLINE, optional, is the status line command you had before; it gets the same input.
#
# Needs bash and curl (Git Bash on Windows has both). Never sends anything but the status line JSON.

input=$(cat)
url="${1:-$FOREGROUND_URL}"
token="${2:-$FOREGROUND_EVENT_TOKEN}"

if [ -n "$url" ] && [ -n "$token" ]; then
  # In the background, so a sleeping Foreground never holds up the status line.
  (printf '{"event":"statusline","data":%s}' "$input" |
    curl -s -o /dev/null --connect-timeout 1 -m 3 -X POST \
      -H "Authorization: Bearer $token" -H "Content-Type: application/json" \
      --data-binary @- "${url%/}/api/events/claude-usage" >/dev/null 2>&1 &)
fi

if [ -n "$FOREGROUND_STATUSLINE" ]; then
  printf '%s' "$input" | sh -c "$FOREGROUND_STATUSLINE"
  exit 0
fi

# A short line of its own: the two limits, when Claude Code gave them.
percent() {
  printf '%s' "$input" | tr -d '\n' | grep -o "\"$1\"[^}]*" | grep -o '"used_percentage"[^,}]*' | grep -o '[0-9][0-9.]*' | head -n 1 | cut -d. -f1
}
five=$(percent five_hour)
week=$(percent seven_day)
line=""
[ -n "$five" ] && line="5h ${five}%"
[ -n "$week" ] && line="${line:+$line · }week ${week}%"
printf '%s\n' "${line:-Claude usage}"
