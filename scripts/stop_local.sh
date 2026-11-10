#!/bin/zsh
set -eu

project_dir=${0:A:h:h}
runtime_dir="$project_dir/data/runtime"

for name in gateway worker_llm worker_stt stt_service; do
  if [[ "$(uname -s)" = "Darwin" ]]; then
    label="ai.echonix.$name"
    if launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1; then
      launchctl remove "$label"
      print "stopped $name"
    fi
    continue
  fi
  pid_file="$runtime_dir/$name.pid"
  if [[ -f "$pid_file" ]]; then
    process_id=$(cat "$pid_file")
    if kill -0 "$process_id" 2>/dev/null; then
      kill -TERM "$process_id"
      print "stopped $name (PID $process_id)"
    fi
    rm -f "$pid_file"
  fi
done

print "Redis was left running because it may be shared by other local projects."
