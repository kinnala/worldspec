#!/usr/bin/env bash
# Player data across a restart, with a real (bot) player.
#   player.sh play     bot joins; the console gives it diamonds, money and claim blocks; it leaves
#   player.sh verify   after a restart: the data is on the volume and the bot gets it back
# Needs the bot installed next to bot.mjs in $BOT_DIR (see the e2e workflow).
set -uo pipefail
compose="docker compose -f example/compose.yaml"
console() { $compose exec -T mc python3 /papermc/spec/worldspec-run.py console "$@"; }
name=WorldspecBot
fail=0
check() { if eval "$2"; then echo "ok:   $1"; else echo "FAIL: $1"; fail=1; fi; }

# Offline-mode UUID, as the server computes it: MD5("OfflinePlayer:<name>") as a version-3 UUID
uuid=$(python3 -c "
import hashlib, uuid
b = bytearray(hashlib.md5(b'OfflinePlayer:$name').digest())
b[6] = b[6] & 0x0f | 0x30; b[8] = b[8] & 0x3f | 0x80
print(uuid.UUID(bytes=bytes(b)))")
echo "player $name, uuid $uuid"

# Runs the bot in the background and waits until it prints "bot: ready".
start_bot() {
  (cd "$BOT_DIR" && BOT_NAME=$name node bot.mjs "$1") > /tmp/bot.log 2>&1 &
  bot_pid=$!
  for _ in $(seq 60); do
    grep -q 'bot: ready' /tmp/bot.log && return 0
    kill -0 $bot_pid 2>/dev/null || break
    sleep 1
  done
  echo "bot did not join:"; cat /tmp/bot.log
  $compose logs --tail 50 mc
  exit 1
}
stop_bot() {
  wait $bot_pid; local code=$?
  cat /tmp/bot.log
  if [ $code -ne 0 ]; then
    echo "--- server log around the bot"
    $compose logs --no-color mc | grep -iE -B2 -A8 "$name|moved|kick" | tail -60
  fi
  return $code
}

case "$1" in
play)
  start_bot give
  console give $name minecraft:diamond 3     # vanilla inventory: players/ in the level folder
  console eco set $name 123                  # EssentialsX balance: Essentials/userdata/
  console adjustbonusclaimblocks $name 500   # GriefPrevention: GriefPreventionData/PlayerData/
  console claimslist $name
  stop_bot || fail=1
  check "bot joined, got 3 diamonds and left" "grep -q 'bot: has 3 diamond' /tmp/bot.log && grep -q 'bot: left' /tmp/bot.log"
  sleep 3  # the server saves the player on quit
  echo "--- GriefPrevention (its console replies go to the server log)"
  $compose logs --no-color mc | grep -E '\[GriefPrevention\]|adjustbonusclaimblocks|claimslist' | tail -15
  $compose exec -T mc sh -c 'ls -la /papermc/server/plugins/GriefPreventionData/ /papermc/server/plugins/GriefPreventionData/PlayerData/'
  ;;
verify)
  echo "--- on the volume"
  $compose exec -T mc sh -c "find /data -name '*$uuid*' | sort" | tee /tmp/volume.txt
  check "vanilla player file kept" "grep -q '^/data/player/players/' /tmp/volume.txt"
  check "EssentialsX userdata kept" "grep -q '^/data/plugins/Essentials/userdata/' /tmp/volume.txt"
  check "GriefPrevention PlayerData kept" "grep -q '^/data/plugins/GriefPreventionData/PlayerData/' /tmp/volume.txt"

  echo "--- offline lookups (before the player rejoins)"
  console balance $name | tee /tmp/bal-offline.txt
  console claimslist $name
  start_bot check
  echo "--- online"
  console balance $name | tee /tmp/bal.txt
  stop_bot || fail=1
  $compose logs --no-color mc > /tmp/server.log 2>&1
  grep -E 'blocks from play' /tmp/server.log | tail -2
  check "bot rejoined with its 3 diamonds" "grep -q 'bot: has 3 diamond' /tmp/bot.log"
  check "EssentialsX balance kept (123)" "grep -q '123' /tmp/bal.txt"
  check "GriefPrevention bonus claim blocks kept (500)" "grep -q '+ 500 bonus' /tmp/server.log"
  if ! grep -q '123' /tmp/bal-offline.txt; then
    echo "note: EssentialsX could not find $name by name before it rejoined (usermap.bin is not kept)"
  fi
  ;;
*)
  echo "usage: $0 play|verify"; exit 2 ;;
esac
exit $fail
