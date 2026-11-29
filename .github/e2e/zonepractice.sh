#!/usr/bin/env bash
# Trial diagnostics for ZonePractice Pro: what it did on a real server. Reports only, never fails.
compose="docker compose -f example/compose.yaml"
in_mc() { $compose exec -T mc sh -c "$1" 2>&1; }

$compose logs --no-color mc > /tmp/zpp-server.log 2>&1

echo "=== server start times (Paper 'Done' lines)"
grep -E 'Done \([0-9.]+s\)' /tmp/zpp-server.log

echo "=== ZonePractice and packetevents log lines"
grep -iE 'zonepractice|zone ?practice|packetevents|\[ZPP' /tmp/zpp-server.log | head -80

echo "=== warnings and errors mentioning them"
grep -iE '(WARN|ERROR|Exception).*(zone|practice|packetevents)|(zone|practice|packetevents).*(WARN|ERROR|Exception)' /tmp/zpp-server.log | head -40

echo "=== worlds on disk (worldspec creates hub + its dimensions; anything else is ZonePractice's)"
in_mc 'ls /papermc/server/worlds; ls /papermc/server/worlds/hub/dimensions/minecraft 2>/dev/null; find /papermc/server -maxdepth 3 -name level.dat'

echo "=== plugin folder"
in_mc 'find /papermc/server/plugins/ZonePracticePro -maxdepth 2 | sort | head -80'

echo "=== on the volume (kept: profiles/)"
in_mc 'find /data/plugins/ZonePracticePro 2>/dev/null | head -40; for f in $(find /data/plugins/ZonePracticePro -type f 2>/dev/null | head -3); do echo "--- $f"; head -40 "$f"; done'

echo "=== the bot's view (inventory checks above are affected if ZonePractice replaces items on join)"
grep -E '^bot: ' /tmp/bot.log 2>/dev/null || true
exit 0
