#!/usr/bin/env bash
# A real duel: two bots join the 1v1_diamondpot queue, Duels matches them and should
# teleport both to arena1 in pvp_arena. Fails if they are not there.
set -uo pipefail
compose="${COMPOSE:-docker compose -f example/compose.yaml}"
console() { $compose exec -T mc python3 /papermc/spec/worldspec-run.py console "$@"; }
fail=0
check() { if eval "$2"; then echo "ok:   $1"; else echo "FAIL: $1"; fail=1; fi; }

rm -f /tmp/duel-where.txt /tmp/arena-*.txt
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
echo "--- build and break in the arena, during the match"
in_arena() { console execute in minecraft:pvp_arena "$@"; }
console gamemode creative DuelBotA           # breaks blocks instantly; WorldGuard still applies (not an operator)
in_arena run setblock 10 -58 28 minecraft:cobweb   # next to DuelBotA: its own block to break
echo "dig 9 -59 28" > /tmp/inbox-DuelBotA       # the iron block under its feet: protected
sleep 4
echo "dig 10 -58 28" > /tmp/inbox-DuelBotA      # the cobweb: allowed
sleep 4
in_arena if block 9 -59 28 minecraft:iron_block | tee /tmp/arena-protected.txt
in_arena if block 10 -58 28 minecraft:air | tee /tmp/arena-own-broken.txt
echo "--- what players leave behind, then DuelBotA wins"
in_arena run setblock 30 -58 28 minecraft:cobweb
in_arena run setblock 31 -58 28 minecraft:water
in_arena run summon minecraft:item 30 -57 28 '{Item:{id:"minecraft:string",count:1}}'
# End the match: DuelBotB leaves, which Duels counts as a loss (like a player quitting
# mid-duel). The bots cannot be hurt in the arena: after a world change the server waits for
# the client to confirm the teleport, and a 26.1 bot's confirmation only gets through
# ViaBackwards together with a movement packet, which the bots cannot send (see bot.mjs).
console gamemode survival DuelBotA
echo quit > /tmp/inbox-DuelBotB
# Duels finishes the match a few seconds after the death, waits its teleport-delay, then runs
# the end command; poll until the arena is clean
for t in $(seq 30); do
  sleep 1
  in_arena if block 30 -58 28 minecraft:air > /tmp/arena-cobweb.txt
  in_arena if block 31 -58 28 minecraft:air > /tmp/arena-water.txt
  in_arena unless entity '@e[type=minecraft:item,x=2,y=-60,z=2,dx=58,dy=32,dz=53]' > /tmp/arena-items.txt
  if grep -q 'Test passed' /tmp/arena-cobweb.txt && grep -q 'Test passed' /tmp/arena-water.txt \
     && grep -q 'Test passed' /tmp/arena-items.txt; then echo "arena clean ${t} s after the match ended"; break; fi
done
cat /tmp/arena-cobweb.txt /tmp/arena-water.txt /tmp/arena-items.txt
in_arena if block 9 -59 28 minecraft:iron_block | tee -a /tmp/arena-protected.txt
echo "--- diagnostics: server log since the kill (without RCON connection lines)"
$compose logs --no-color --since 45s mc | tr -d '\r' | grep -v "Thread RCON Client" | tail -40 | cut -c1-200
check "Duels ran its end commands (the e2e marker)" "$compose logs --no-color mc | grep '\[e2e\] end commands ran for arena1' >/dev/null"
echo "--- diagnostics: the cleanup alias run by hand"
console duels-clean-arena1
$compose logs --no-color mc | tr -d '\r' | grep -iE "alias|commands\.yml" | head -5
echo "--- server log"
$compose logs --no-color --since 120s mc | tr -d '\r' | grep -iE "duel|queue|arena|DuelBot|blacklist|cannot be broken" | tail -20
for b in DuelBotA DuelBotB; do echo quit > /tmp/inbox-$b; done
for p in "${pids[@]}"; do wait $p; done
for b in DuelBotA DuelBotB; do echo "--- $b"; grep -E '^bot: (chat|kicked|error|digging|after digging|dig failed|holding)' /tmp/bot-$b.log | head -16; done
check "both bots were teleported to the arena in pvp_arena" "[ \$(grep -cw pvp_arena /tmp/duel-where.txt) -eq 2 ]"
check "the arena's own blocks cannot be broken (blacklist)" "[ \$(grep -c 'Test passed' /tmp/arena-protected.txt) -eq 2 ]"
check "players can break their own blocks in the arena" "grep -q 'Test passed' /tmp/arena-own-broken.txt"
check "after the match: placed cobweb cleared" "grep -q 'Test passed' /tmp/arena-cobweb.txt"
check "after the match: placed water cleared" "grep -q 'Test passed' /tmp/arena-water.txt"
check "after the match: dropped items cleared" "grep -q 'Test passed' /tmp/arena-items.txt"
exit $fail
