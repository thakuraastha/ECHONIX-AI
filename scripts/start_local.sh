#!/bin/zsh
set -eu

project_dir=${0:A:h:h}
runtime_dir="$project_dir/data/runtime"
mkdir -p "$runtime_dir"
cd "$project_dir"

start_process() {
  name=$1
  shift
  pid_file="$runtime_dir/$name.pid"
  log_file="$runtime_dir/$name.log"

  if [[ "$(uname -s)" = "Darwin" ]]; then
    label="ai.echonix.$name"
    if launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1; then
      print "$name already running under launchctl"
      return
    fi
    command_string="cd ${(q)project_dir} && exec"
    for argument in "$@"; do
      command_string+=" ${(q)argument}"
    done
    command_string+=" >> ${(q)log_file} 2>&1"
    launchctl submit -l "$label" -- /bin/zsh -lc "$command_string"
    print "started $name under launchctl"
    return
  fi

  if [[ -f "$pid_file" ]]; then
    old_pid=$(cat "$pid_file")
    if kill -0 "$old_pid" 2>/dev/null; then
      print "$name already running (PID $old_pid)"
      return
    fi
    rm -f "$pid_file"
  fi

  nohup "$@" >"$log_file" 2>&1 &
  new_pid=$!
  print "$new_pid" >"$pid_file"
  print "started $name (PID $new_pid)"
}

if ! command -v redis-cli >/dev/null 2>&1 || ! redis-cli -p 6379 ping >/dev/null 2>&1; then
  redis_server=$(command -v redis-server || true)
  if [[ -z "$redis_server" ]]; then
    print -u2 "redis-server is required but was not found"
    exit 1
  fi
  "$redis_server" --port 6379 --save '' --appendonly no --daemonize yes \
    --pidfile "$runtime_dir/redis.pid" --logfile "$runtime_dir/redis.log"
  print "started redis"
else
  print "redis already running"
fi

start_process stt_service .venv/bin/python -m uvicorn services.stt_service.main:app --host 127.0.0.1 --port 8080
start_process worker_stt .venv/bin/python -m celery -A services.task_worker.celery_app worker -Q stt --pool=solo --concurrency=1 --loglevel=info --hostname=stt@%h
start_process worker_llm .venv/bin/python -m celery -A services.task_worker.celery_app worker -Q llm --pool=solo --concurrency=1 --loglevel=info --hostname=llm@%h
start_process gateway .venv/bin/python -m uvicorn services.gateway.main:app --host 127.0.0.1 --port 8765

for attempt in {1..60}; do
  gateway_ok=0
  stt_ok=0
  curl -fsS --max-time 2 http://127.0.0.1:8765/health >/dev/null 2>&1 && gateway_ok=1
  curl -fsS --max-time 2 http://127.0.0.1:8080/health >/dev/null 2>&1 && stt_ok=1
  if [[ "$gateway_ok" = 1 && "$stt_ok" = 1 ]]; then
    print "ECHONIX AI is ready at http://127.0.0.1:8765/"
    exit 0
  fi
  sleep 1
done

print -u2 "ECHONIX AI did not become ready. Check logs in $runtime_dir"
exit 1
