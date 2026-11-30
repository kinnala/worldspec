#!/usr/bin/env bash
# Trial diagnostics for Duels Optimised: what it did on a real server. Reports only, never fails.
compose="${COMPOSE:-docker compose -f example/compose.yaml}"
in_mc() { $compose exec -T mc sh -c "$1" 2>&1; }

$compose logs --no-color mc > /tmp/duels-server.log 2>&1

echo "=== server start times (Paper 'Done' lines)"
grep -E 'Done \([0-9.]+s\)' /tmp/duels-server.log

echo "=== Duels log lines"
grep -E '\[Duels\]' /tmp/duels-server.log | head -60

echo "=== warnings and errors mentioning Duels"
grep -iE '(WARN|ERROR|Exception).*duels|duels.*(WARN|ERROR|Exception)' /tmp/duels-server.log | head -40

echo "=== jars in plugins/ (a Duels-Optimised-*.jar that is not a link would be a self-update)"
in_mc 'ls -la /papermc/server/plugins/*.jar | grep -i duels'

echo "=== worlds on disk (anything not in the spec was created by a plugin)"
in_mc 'ls /papermc/server/worlds/hub/dimensions/minecraft'

echo "=== plugin folder"
in_mc 'find /papermc/server/plugins/Duels -maxdepth 2 | sort | head -60'

echo "=== on the volume (kept: users/, playerkits/, customkits/)"
in_mc 'find /data/plugins/Duels 2>/dev/null; for f in $(find /data/plugins/Duels -type f 2>/dev/null | head -3); do echo "--- $f"; head -c 1500 "$f"; echo; done'

echo "=== files Duels wrote that are not kept (would be lost on restart)"
in_mc 'cd /papermc/server/plugins/Duels && ls -la *.json 2>/dev/null'
exit 0
