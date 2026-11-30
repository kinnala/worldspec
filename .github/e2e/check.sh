#!/usr/bin/env bash
# Checks a running example server. Prints what it finds; exits non-zero on the first failure.
set -uo pipefail
compose="${COMPOSE:-docker compose -f example/compose.yaml}"
console() { $compose exec -T mc python3 /papermc/spec/worldspec-run.py console "$@"; }
fail=0
check() { if eval "$2"; then echo "ok:   $1"; else echo "FAIL: $1"; fail=1; fi; }

$compose logs --no-color mc > /tmp/server.log 2>&1

echo "--- mv list";  console mv list | tee /tmp/mv.txt
echo "--- plugins";  console plugins | tee /tmp/plugins.txt
echo "--- npc list"; console npc list | tee /tmp/npc.txt
echo "--- GriefPrevention config as the plugin saved it after gpreload"
$compose exec -T mc cat /papermc/server/plugins/GriefPreventionData/config.yml > /tmp/gp.yml
python3 - /tmp/gp.yml <<'EOF' | tee /tmp/gp-modes.txt
import sys, yaml
modes = yaml.safe_load(open(sys.argv[1]))["GriefPrevention"]["Claims"]["Mode"]
for world, mode in sorted(modes.items()):
    print(f"{world}: {mode}")
EOF
echo "--- startup command replies for NPCs"
grep -A2 '\] > npc ' /tmp/server.log | head -60
echo "--- FancyNpcs log lines"
grep -iE 'fancynpcs|\[npc' /tmp/server.log | head -40
echo "---"

for p in Essentials FancyNpcs GriefPrevention LuckPerms Multiverse-Core WorldGuard ViaVersion ViaBackwards Duels; do
  check "plugin $p enabled" "grep -q 'Enabling $p' /tmp/server.log"
done
check "no plugin failed to enable" "! grep -E 'Error occurred while enabling|Could not load .*plugins/' /tmp/server.log"
check "EssentialsX does not warn about the server version" \
  "! grep -iE '\[Essentials\].*(unsupported|not supported)' /tmp/server.log"
# `mv list` shows aliases; GriefPrevention's saved config names every loaded world as Paper does
for w in hub pvp_lobby pvp_arena ffa_arena smp smp_nether smp_end creative; do
  check "world $w loaded under that name" "grep -q '^$w: ' /tmp/gp-modes.txt"
done
for n in to_creative to_smp to_pvp; do
  check "NPC $n exists in hub" "grep -E '$n .* in hub' /tmp/npc.txt >/dev/null"
done
for pair in to_creative:creative to_smp:smp to_pvp:pvp_lobby; do
  n=${pair%%:*} w=${pair#*:}
  console npc action "$n" any_click list > "/tmp/npc-$n.txt"
  check "NPC $n teleports to $w" "grep -q 'console_command: mv tp {player} $w' /tmp/npc-$n.txt"
done
echo "--- actions of to_creative"; cat /tmp/npc-to_creative.txt
check "FancyNpcs loaded every NPC" "! grep -E 'Could not (load npc|find action)' /tmp/server.log"
echo "--- duels list"; console duels list | tee /tmp/duels-list.txt
check "Duels loaded arena arena1 and kit diamondpot" "grep -q arena1 /tmp/duels-list.txt && grep -q diamondpot /tmp/duels-list.txt"
console npc list > /tmp/npc-all.txt
check "NPC queue_1v1_diamondpot exists in pvp_lobby" "grep -E 'queue_1v1_diamondpot .* in pvp_lobby' /tmp/npc-all.txt >/dev/null"
# WorldGuard answers region commands asynchronously, after RCON has returned, so check the
# region file it loads and that it logged no region errors
$compose exec -T mc cat /papermc/server/plugins/WorldGuard/worlds/pvp_arena/regions.yml > /tmp/rg-arena.yml 2>&1
check "pvp_arena: WorldGuard region file allows building and PvP" \
  "grep -q 'block-break: allow' /tmp/rg-arena.yml && grep -q 'block-place: allow' /tmp/rg-arena.yml && grep -q 'pvp: allow' /tmp/rg-arena.yml"
$compose exec -T mc cat /papermc/server/plugins/WorldGuard/worlds/pvp_arena/blacklist.txt > /tmp/bl-arena.txt 2>&1
check "pvp_arena: WorldGuard blacklist protects the arena's blocks" "grep -q 'on-break=deny' /tmp/bl-arena.txt && grep -q 'iron_block' /tmp/bl-arena.txt"
check "WorldGuard loaded its regions without errors" "! grep -iE 'WorldGuard.*(failed to load|error).*region|region.*(failed to load|could not)' /tmp/server.log"
check "GriefPrevention: creative is Creative" "grep -qx 'creative: Creative' /tmp/gp-modes.txt"
check "GriefPrevention: every other world is Disabled" \
  "! grep -v '^creative: ' /tmp/gp-modes.txt | grep -v ': Disabled$'"

exit $fail
