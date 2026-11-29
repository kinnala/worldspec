// A test player for the e2e run: joins the example server, reports what it has, and leaves.
//   node bot.mjs give      join, wait until the console has given it 3 diamonds, leave
//   node bot.mjs check     join, report its diamonds, stay 20 s for console checks, leave
// It speaks 26.1 (the newest version mineflayer knows); the example's ViaVersion and
// ViaBackwards translate. Prints "bot: ..." lines that player.sh waits for.
import mineflayer from 'mineflayer'

const mode = process.argv[2]
const name = process.env.BOT_NAME || 'WorldspecBot'
const bot = mineflayer.createBot({
  host: '127.0.0.1', port: 25565, username: name, auth: 'offline', version: '26.1',
  // Stand still: with physics on, the bot's simulated movement (through ViaBackwards) got it
  // kicked for invalid_player_movement. It still confirms teleports and reports its position.
  physicsEnabled: false,
})
const say = (msg) => console.log(`bot: ${msg}`)
const diamonds = () => bot.inventory.items()
  .filter((i) => i.name === 'diamond').reduce((n, i) => n + i.count, 0)
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

setTimeout(() => { say('timed out'); process.exit(1) }, 120_000)
bot.on('kicked', (reason) => { say(`kicked: ${JSON.stringify(reason)}`); process.exit(1) })
bot.on('error', (err) => { say(`error: ${err.message}`); process.exit(1) })
bot.on('end', () => { say('left'); process.exit(0) })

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
    await sleep(20_000)
  }
  bot.quit()
})
