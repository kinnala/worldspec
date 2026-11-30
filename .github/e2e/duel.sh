#!/usr/bin/env bash
# A real duel: two bots join the 1v1_diamondpot queue, Duels matches them and should
# teleport both to arena1 in pvp_arena. Fails if they are not there.
set -uo pipefail
compose="docker compose -f example/compose.yaml"
console() { $compose exec -T mc python3 /papermc/spec/worldspec-run.py console "$@"; }
fail=0
check() { if eval "$2"; then echo "ok:   $1"; else echo "FAIL: $1"; fail=1; fi; }

pids=()
for b in DuelBotA DuelBotB; do
  rm -f /tmp/inbox-$b
  (cd "$BOT_DIR" && BOT_NAME=$b BOT_INBOX=/tmp/inbox-$b node bot.mjs check) > /tmp/bot-$b.log 2>&1 &
  pids+=($!)
  for _ in $(seq 60); do grep -q 'bot: ready' /tmp/bot-$b.log && break; sleep 1; done
  sleep 5  # both bots connect from one address: Bukkit throttles reconnects within 4 s
done
for b in DuelBotA DuelBotB; do console mv tp $b pvp_lobby; done
sleep 2
for b in DuelBotA DuelBotB; do echo "/queue join 1v1_diamondpot" > /tmp/inbox-$b; sleep 1; done
sleep 10   # match found, teleport, countdown
echo "--- where the bots are"
for b in DuelBotA DuelBotB; do console whois $b | grep -i location | sed "s/^/$b /" | tee -a /tmp/duel-where.txt; done
echo "--- server log"
$compose logs --no-color --since 40s mc | tr -d '\r' | grep -iE 'duel|queue|arena|DuelBot' | tail -15
for b in DuelBotA DuelBotB; do echo quit > /tmp/inbox-$b; done
for p in "${pids[@]}"; do wait $p; done
for b in DuelBotA DuelBotB; do echo "--- $b"; grep -E '^bot: (chat|kicked|error)' /tmp/bot-$b.log | head -12; done
check "both bots were teleported to the arena in pvp_arena" "[ \$(grep -cw pvp_arena /tmp/duel-where.txt) -eq 2 ]"
exit $fail
