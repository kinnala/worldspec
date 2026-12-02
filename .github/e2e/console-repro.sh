#!/usr/bin/env bash
# Reproduces: `docker compose up -d`, then the README's console command in a terminal.
# Reports what the command printed, which processes run in the container, and the server's
# download lines. Reports only, never fails.
compose="${COMPOSE:-docker compose -f example/compose.yaml}"
cmd="$compose exec mc python3 /papermc/spec/worldspec-run.py console mv list"
show() {
  echo "--- processes in the container"
  $compose exec -T mc ps -eo pid,etime,args 2>&1 | cut -c1-160
  echo "--- server log: downloads and start"
  $compose logs --no-color -t mc 2>&1 | tr -d '\r' | grep -E 'Downloading|Applying patches|Starting minecraft|Done \(|\[worldspec\] (ready|another|unknown|console input)' | tail -12
}
echo "=== docker compose up -d --force-recreate mc"
$compose up -d --force-recreate mc 2>&1 | tail -2
sleep 3
echo "=== the README command, in a terminal, right after up -d"
timeout 60 script -qec "$cmd" /dev/null 2>&1 | tr -d '\r' | cut -c1-200 | head -30
echo "exit: ${PIPESTATUS[0]}"
show
.github/e2e/wait-healthy.sh >/dev/null 2>&1
echo "=== the README command, in a terminal, once the server is healthy"
timeout 60 script -qec "$cmd" /dev/null 2>&1 | tr -d '\r' | cut -c1-200 | head -30
echo "exit: ${PIPESTATUS[0]}"
show
exit 0
