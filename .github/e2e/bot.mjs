// A test player for the e2e run: joins the example server, reports what it has, and leaves.
//   node bot.mjs give      join, wait until the console has given it 3 diamonds, leave
//   node bot.mjs check     join, report its diamonds, then type each line written to the inbox
//                          file; "click-npc" left-clicks the nearest other player entity (an NPC),
//                          "dig X Y Z" breaks the block there (instantly in creative mode)
//                          file ($BOT_INBOX) as chat, e.g. "/hub"; leave on "quit"
// It speaks 26.1 (the newest version mineflayer knows); the example's ViaVersion and
// ViaBackwards translate. Prints "bot: ..." lines that player.sh waits for.
import { existsSync, readFileSync, unlinkSync } from 'node:fs'
import mineflayer from 'mineflayer'

const mode = process.argv[2]
const name = process.env.BOT_NAME || 'WorldspecBot'
const inbox = process.env.BOT_INBOX || '/tmp/bot-inbox'
const bot = mineflayer.createBot({
  host: '127.0.0.1', port: 25565, username: name, auth: 'offline', version: '26.1',
  physicsEnabled: false,
})
// Never send movement. Its movement packets reach 26.3 malformed through ViaBackwards
// ("moved too quickly", then a kick for invalid_player_movement). A player that stands still
// needs none; teleport confirmations and keep-alives are separate packets and still go out.
const write = bot._client.write.bind(bot._client)
const MOVEMENT = new Set(['position', 'position_look', 'look', 'flying'])
bot._client.write = (packet, params) => (MOVEMENT.has(packet) ? undefined : write(packet, params))
// Since 1.21.4 a player is invulnerable after joining or changing worlds until the client says
// it has loaded the world. Real clients always do; mineflayer only does on its first spawn, so
// after Duels teleports the bot into the arena it could never be hurt (or lose a duel).
const loaded = () => setTimeout(() => {
  if (bot.supportFeature('sendsPlayerLoadedPacket')) write('player_loaded', {})
}, 500)
bot._client.on('respawn', loaded)    // world change
bot._client.on('position', loaded)   // teleport
const say = (msg) => console.log(`bot: ${msg}`)
const diamonds = () => bot.inventory.items()
  .filter((i) => i.name === 'diamond').reduce((n, i) => n + i.count, 0)
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

setTimeout(() => { say('timed out'); process.exit(1) }, 120_000)
bot.on('kicked', (reason) => { say(`kicked: ${JSON.stringify(reason)}`); process.exit(1) })
bot.on('error', (err) => { say(`error: ${err.message}`); process.exit(1) })
bot.on('end', () => { say('left'); process.exit(0) })
bot.on('messagestr', (msg) => { if (msg.trim()) say(`chat: ${msg.trim()}`) })

bot.once('spawn', async () => {
  await sleep(2000) // let the inventory and position settle
  const p = bot.entity.position
  say(`joined at ${p.x.toFixed(1)} ${p.y.toFixed(1)} ${p.z.toFixed(1)}`)
  say(`has ${diamonds()} diamond`)
  say('ready')
  if (mode === 'give') {
    while (diamonds() < 3) await sleep(500)
    say(`has ${diamonds()} diamond`)
  } else {
    for (;;) {
      await sleep(300)
      if (!existsSync(inbox)) continue
      const lines = readFileSync(inbox, 'utf8').split('\n').map((l) => l.trim()).filter(Boolean)
      unlinkSync(inbox)
      if (lines.includes('quit')) break
      for (const line of lines) {
        if (line.startsWith('dig ')) {
          const [x, y, z] = line.split(' ').slice(1).map(Number)
          const block = bot.blockAt(bot.entity.position.clone().set(x, y, z))
          say(`digging ${block ? block.name : 'nothing'} at ${x} ${y} ${z}`)
          if (block) {
            // in creative mode a sword cannot break blocks: hold something else
            const slot = [...Array(9).keys()].find((i) => !bot.inventory.slots[36 + i]?.name?.endsWith('_sword'))
            if (slot !== undefined) bot.setQuickBarSlot(slot)
            await sleep(300)
            say(`holding ${bot.heldItem?.name ?? 'nothing'}`)
            try { await bot.dig(block, 'ignore') } catch (err) { say(`dig failed: ${err.message}`) }
            await sleep(1000)
            say(`after digging: ${bot.blockAt(bot.entity.position.clone().set(x, y, z))?.name}`)
          }
        } else if (line === 'click-npc') {
          const npc = bot.nearestEntity((e) => e.type === 'player' && e !== bot.entity)
          if (!npc) { say('no NPC in sight'); continue }
          const p = npc.position
          say(`clicking NPC at ${p.x.toFixed(1)} ${p.y.toFixed(1)} ${p.z.toFixed(1)}`)
          bot.attack(npc) // a left click; the NPC's action is on ANY_CLICK
        } else {
          say(`typing ${line}`); bot.chat(line)
        }
      }
    }
  }
  bot.quit()
})
