# World spec: declarative Multiverse worlds

## Goals and scope

Every server is described by version-controlled spec files. A build step turns them into a container image plus a startup plan, so no world, plugin or NPC is ever set up in-game. ("World" here means one Multiverse world.)

For each world the spec declares four things: where its map comes from, which plugins it needs, its Multiverse settings, and the commands and config files that finish its setup. Groups tie related worlds together, and a server manifest picks which groups one server runs.

Design principles:

- **One file per world, per group and per server.** Small files, easy diffs, easy reuse across servers.
- **Plugins are pinned once.** A catalog holds each plugin's source and version; worlds only name what they need.
- **Resolve at build time, copy at start time.** Downloads, scripts and validation happen in the build. Startup only copies files and runs commands.
- **Rebuild everything except player state.** Every start wipes the plugin folders and every authored world and recreates them from the spec. Only player data, player-built worlds and databases survive. In-game admin changes are lost on restart; all changes go through the repo.
- **Out of scope:** proxy routing between servers, and secrets (passed as environment variables).

## Concepts and layout

There are three kinds of spec file: one server manifest, which lists groups; groups, which list worlds; and worlds, which say how each map is made and what it needs. The build follows that tree and turns it into four outputs.

```mermaid
flowchart TD
    S["Server manifest<br/>servers/main.yaml"] --> H["hub group"]
    S --> P["pvp group<br/>requires hub"]
    S --> M["smp group<br/>portals, shared inventory, requires hub"]
    H --> hub
    P --> pvp_lobby
    P --> pvp_arena
    M --> smp
    M --> smp_nether
    M --> smp_end
    hub & pvp_lobby & pvp_arena & smp & smp_nether & smp_end --> B
    subgraph B["Build output, baked into the image"]
        L["plugins.lock<br/>pinned plugin jars"]
        W["Map folders<br/>templates, scripts, pasted builds"]
        C["Config files<br/>merged fragments"]
        J["plan.json<br/>startup commands"]
    end
```

Plugins named anywhere in the tree are collected into one lockfile, pinned by a shared plugin catalog.

```text
servers/main.yaml
groups/hub.yaml
groups/pvp.yaml
groups/smp.yaml
worlds/<name>/world.yaml     # plus map/, builds/, config/ and any scripts it uses
plugins/catalog.yaml         # source and version of every plugin
plugins.lock                 # generated
vendor/                      # jars that cannot be downloaded automatically
```

## Server manifest

A server manifest names the groups one Paper server runs, pins Paper and Java, and lists any plugins wanted server-wide. Everything else is pulled in through the groups.

```yaml
# servers/main.yaml
apiVersion: worldspec/v1
kind: Server
name: main
paper:
  minecraft: "26.3"
  build: 265               # pinned Paper build, checksum goes to the lockfile
java: 25
defaultWorld: hub          # becomes level-name in server.properties
groups: [hub, pvp, smp]
plugins: [luckperms]       # wanted regardless of worlds
serverProperties:
  motd: "Example network"
  max-players: 50
files:
  - from: config/luckperms.yml
    to: plugins/LuckPerms/config.yml
commands:
  - "say worldspec: startup commands finished"
```

- `groups` is expanded through each group's `requires`, so listing `pvp` also brings in `hub`.
- `defaultWorld` must be a world from one of the groups. Paper loads it before any plugin, so the hub is the natural choice. Multiverse registers it by itself.
- The default world's own Nether and End are switched off by default (`misc.enable-nether` in `config/paper-global.yml` on 26.x, `allow-nether` before), so Multiverse owns every dimension.
- `commandTemplates:` overrides the syntax of any generated Multiverse command, so a Multiverse release that changes a command needs no code change.
- The same group files can be reused by several manifests, for example a lobby server and a game server behind one proxy.

## Groups

A group is the unit of deployment: its worlds always ship together, and it carries the settings that only make sense across worlds, such as linked portals and shared inventories.

```yaml
# groups/smp.yaml
apiVersion: worldspec/v1
kind: Group
name: smp
worlds: [smp, smp_nether, smp_end]
requires: [hub]                 # groups that must run on the same server
inventories:
  share: [all]
portals:
  nether: { from: smp, to: smp_nether }
  end:    { from: smp, to: smp_end }
```

```yaml
# groups/pvp.yaml
apiVersion: worldspec/v1
kind: Group
name: pvp
worlds: [pvp_lobby, pvp_arena]
requires: [hub]
plugins: [worldguard]
inventories:
  share: [all]                  # PvP kits stay separate from SMP items
```

Rules the builder enforces:

- A world belongs to exactly one group. A world that seems to fit two groups is a sign the groups should merge or one should `require` the other.
- `requires` is followed transitively. A cycle is a build error.
- `portals` compiles to Multiverse-NetherPortals link commands, for example `mvnp link nether smp smp_nether`, and adds that plugin.
- `inventories` compiles to one Multiverse-Inventories group (its `groups.yml`) containing the group's worlds, and adds that plugin.
- A group can also have its own `commands` and `files`, with the same format as a world (see below).

## World spec

Each world lives in its own folder with a `world.yaml` and whatever it needs beside it (a map folder, schematics, config fragments, a generator script).

```yaml
# worlds/hub/world.yaml
apiVersion: worldspec/v1
kind: World
name: hub
environment: normal            # normal | nether | end
lifecycle: rebuilt             # rebuilt (default): recreated every start; persistent: player-built, kept
map:
  source: generator
  id: VoidGen
builds:
  - schematic: builds/spawn_platform.schem   # `at` = where the schematic's origin lands
    at: { x: -4, y: 64, z: -4 }
plugins: [worldguard]
multiverse:
  alias: "&aHub"
  gamemode: adventure
  difficulty: peaceful
  pvp: false
  adjust-spawn: false
  spawn: { x: 0.5, y: 65, z: 0.5, yaw: 180, pitch: 0 }
gamerules:                     # Minecraft 26.x names
  advance_time: false
  advance_weather: false
  spawn_mobs: false
files:
  - from: config/regions.yml
    to: plugins/WorldGuard/worlds/hub/regions.yml
commands:                      # run on every start, after the world is loaded
  - "say {world} is ready"
```

### Map sources

| `map.source` | What it is | Fields | Typical use |
| --- | --- | --- | --- |
| `vanilla` | Minecraft's own generator | `type` (normal, flat, amplified, large_biomes), `seed` | SMP worlds and their nether and end |
| `generator` | A generator plugin | `id` (for example `VoidGen` or `Terra:OVERWORLD`), `seed`; the plugin is added automatically | Void worlds, custom terrain |
| `template` | A premade world folder or archive | `path`, or `url` + `sha256`, plus `minecraft` | Lobbies, arenas, hand-built maps |
| `script` | A program run at build time that writes a world folder | `run`, `inputs`, `minecraft` | Procedural or data-driven maps |

On Minecraft 26.x a template is either a dimension folder (the one holding `region/`) or a whole level export, whose Overworld (`dimensions/minecraft/overworld`) is used. A pre-26.1 world must be upgraded first, by opening it once as the main world of a 26.x server or client; the build says so if it finds one. When a `level.dat` is present, the build also refuses maps saved with a newer Minecraft version than the server.

A script source is built once and then treated like a template. Its output is cached by a hash of the command and the files in `inputs`:

```yaml
map:
  source: script
  run: python3 tools/islands.py --seed 42 --out "$OUT"
  inputs: [tools/islands.py, data/islands.json]
  minecraft: "26.3"
```

### Builds

`builds` places schematics into a world after its map is made, so a hand-built arena or portal can be reused across maps without being baked into each template.

```yaml
builds:
  - schematic: ./builds/spawn_platform.schem   # WorldEdit .schem file
    at: { x: 0, y: 64, z: 0 }
  - schematic: ./builds/arena_portal.schem
    at: { x: 20, y: 64, z: -8 }
    rotate: 90                                 # same direction as //rotate 90
```

- **Pasted at build time, by Paper itself.** The builder boots a throwaway Paper server with WorldEdit and a small helper plugin (WorldspecBaker), loads each world that has builds, pastes the schematics through the WorldEdit API, saves and stops. Paper writes the region files, so the builder never depends on one Minecraft version's world format, and WorldEdit upgrades older schematics. Results are cached by input hash.
- **Order matters.** Entries are pasted in list order; a later build overwrites an earlier one where they overlap.
- **Vanilla and generator sources** get their terrain from the same throwaway server: it generates the area around each build with the world's own generator and seed, and the result then ships like a template.
- **Persistent worlds** get their builds only when they are first created, never over player-built terrain.

### Lifecycle

- **rebuilt** (default): the world folder is deleted and recreated from its map source, builds and settings on every start. Vanilla and generator sources without builds regenerate from `seed`, so pin it; templates, scripts and baked worlds are copied from the image, which is faster.
- **persistent:** for player-built worlds, such as the SMP world and its nether and end. The world is created from its map source only if it is missing. After that, only Multiverse settings, game rules and commands are applied; changes to `map` or `builds` are reported as drift, not applied.
- **The default world is special:** its player folders are always kept, even when it is rebuilt (see Player state).

### Multiverse settings

Keys under `multiverse` are Multiverse world properties, spelled as `/mv modify` spells them; `spawn` becomes `mv setspawn`. Keys under `gamerules` are checked against the target Minecraft version: on 26.x the old names (`doMobSpawning`, `keepInventory`, ...) are rejected with their new name (`spawn_mobs`, `keep_inventory`, ...).

## Plugins

The plugins to install are the union of everything the server, its groups and their worlds ask for, each at the one version pinned in the catalog. Plugins are server-wide in Paper, so a world cannot have its own version; per-world behavior comes from plugin config.

```yaml
# plugins/catalog.yaml
# keep:  directories inside the plugin's data folder that hold player state
# state: database -> the plugin keeps player state in a database
multiverse-core:
  source: modrinth
  project: multiverse-core
  version: "5.8.2"
multiverse-inventories:
  source: modrinth
  project: multiverse-inventories
  version: "5.3.6"
  keep: [players/, groups/, worlds/]
worldedit:
  source: modrinth
  project: worldedit
  version: "7.4.6"
worldguard:
  source: modrinth
  project: worldguard
  version: "7.0.21"
  requires: [worldedit]
voidgen:
  source: modrinth
  project: voidgen
  version: "2.3.9"
  generators: [VoidGen]
luckperms:
  source: modrinth
  project: luckperms
  version: "v5.5.71-bukkit"
  state: database
  keep: [libs/]                 # not player state: a download cache, so it isn't refetched every start
shopkeepers:
  source: file                  # not downloadable automatically: kept in the repo
  path: vendor/Shopkeepers-2.26.0.jar
  keep: [data/]                 # player-made shops
```

Sources: `modrinth`, `hangar`, `github` (release assets), `url` and `file`.

Resolution:

1. Start from `server.plugins`, every group's `plugins` and every world's `plugins`.
2. Add implied plugins: `multiverse-core` always, `multiverse-netherportals` when a group has `portals`, `multiverse-inventories` when it has `inventories`, and the plugin behind any `generator` id.
3. Follow each catalog entry's `requires` until nothing new appears.
4. An id missing from the catalog is a build error.

The result is written to a lockfile, which the image build reads; nothing is resolved when the container starts.

```yaml
# plugins.lock (generated, do not edit)
plugins:
  worldguard:
    version: "7.0.21"
    url: https://cdn.modrinth.com/data/...
    hashes: { sha512: "..." }
    neededBy: ["main:group/pvp", "main:world/hub"]
```

`neededBy` shows why each jar is there. When the last world that needs a plugin is removed, the plugin drops out of the lock. Updating a version means editing the catalog and running `worldspec lock`, so every upgrade is a reviewable diff, and the build refuses a lock that no longer matches the catalog.

Every catalog entry also says where that plugin keeps player state: `keep` paths inside its folder, `state: database`, or nothing. Everything else in a plugin's folder is deleted on every start, so a missing `keep` path means lost player data (see Player state).

## Startup commands and config files

Plugin folders start empty on every start, so files and commands simply run every time. There is no "already done" state to track and nothing to duplicate.

### Config files

```yaml
files:
  - from: ./config/regions.yml
    to: plugins/WorldGuard/worlds/hub/regions.yml
    merge: yaml          # replace | yaml | json
    recopy: false        # true: copy it again once the server has started, before the commands
```

- Fragments from all worlds and groups are merged at build time. Two fragments setting the same key to different values is a build error that names both spec files.
- They are written into the freshly emptied plugin folders before Paper launches.
- `recopy: true` is for plugins that rewrite their config on enable. GriefPrevention, for example, reads its per-world claim modes before Multiverse has loaded the other worlds and saves the file back with only the loaded ones. The file is put back after startup, and a startup command (`gpreload`) makes the plugin read it again.
- `${env:NAME}` in a config file is filled in from the container's environment at start, so secrets such as a database password never live in the spec.
- Prefer a file whenever the plugin stores the thing in a file (WorldGuard regions, NPC lists). It is faster than commands and easier to review in a diff.

### Commands

```yaml
commands:
  - "npc create arena_join ..."
onError: fail            # server manifest: fail | warn
```

- **One list, run on every start** once all worlds are loaded. Creating an NPC every time is safe because the NPC store was wiped before the server started. Check that the plugin has finished loading by then: FancyNpcs reads its NPC file 5 seconds after start and drops what it had, so its NPCs ship as a file instead.
- **Fixed order:** Multiverse commands built from the spec (`mv import`, `mv create`, `mv modify`, `mv setspawn`, game rules), then group commands (portal links), then group, world and server commands in dependency order. Placeholders such as `{world}` and `{spawn.x}` are filled in by the builder.
- **One rule:** a command may only create state the spec rebuilds. A command that writes into a kept path or a database (see Player state) would run again on every start and pile up duplicates. The builder cannot check this, so it is a review point. One-time setup, such as LuckPerms ranks, is done once from the console instead.

**Runner:** the entrypoint sends the list over RCON once the server log reports it has finished starting, with a fresh random RCON password on every start; RCON is never exposed outside the container. Replies are checked for failure messages. With `onError: fail` the container stops, so a broken lobby is never left running, and it reports healthy only after every command succeeded. A later version could be a small bootstrap plugin that runs the list as the console.

## Player state

Everything not listed here is deleted on every start. What survives lives on a persistent volume or in a database.

| Player state | Where it is stored | How it survives |
| --- | --- | --- |
| Inventory, position, health, XP, advancements, stats | Default world's level folder: `players/` on 26.x (`playerdata/`, `advancements/`, `stats/` before 26.1) | Volume. Rebuilding the default world replaces its terrain and keeps these folders |
| Scoreboards, boss bars and other shared game data | Level folder `data/` (26.x) | Volume |
| Bans, ops, whitelist, name cache | Server folder: `banned-players.json`, `banned-ips.json`, `ops.json`, `whitelist.json`, `usercache.json` | Volume |
| Player-built worlds | World folders with `lifecycle: persistent` | Volume. On first start Multiverse creates the world in place; it is then unloaded, moved to the volume and loaded again |
| Permissions and ranks | LuckPerms | Database. Without one they sit in a file in its plugin folder and are lost on restart |
| Homes, balances | The essentials plugin's data folder | `keep:` path, or its database |
| Per-group inventories | Multiverse-Inventories `players/`, `groups/`, `worlds/` | `keep:` paths |
| Player-made plugin content (shops, claims) | That plugin's folder | `keep:` path |

The volume layout:

```text
/data/worlds/<name>/           persistent worlds
/data/player/<dir>/            player state in the default world's level folder
/data/server/<file>            bans, ops, whitelist, user cache
/data/plugins/<Folder>/<dir>/  each plugin's keep: directories
```

- **Kept paths live on the volume** and are linked into the fresh server folder at start, so a crash never loses data that would otherwise be copied back on shutdown. The entrypoint writes `allowed_symlinks.txt` so Minecraft accepts those links.
- **Prefer databases.** Each plugin moved to a database is one less path to get right, and a shared database is needed anyway once several servers run behind a proxy.
- **Audit new plugins.** After a test run, `worldspec-run audit` lists files that plugins wrote outside their `keep` paths, grouped by folder, so each plugin is classified once, not after a player loses something.

When plugins change:

- **Adding one** touches no existing data.
- **Upgrading one** lets the plugin migrate its kept data on first start. Take a backup first. `worldspec plan` flags version changes.
- **Removing one** leaves its kept data on the volume; re-adding the plugin brings it back.
- **Replacing one** (for example switching economy plugins) needs a migration, often with the new plugin's converter. Nothing carries over automatically.

## Build and start pipeline

All network access and validation happen in the image build. The container's entrypoint only copies, checks and runs.

**Build (`worldspec build`, then `docker build`)**

1. Load the server manifest, expand groups through `requires`, and collect their worlds. Validate every file against the JSON Schema and check references: unknown plugins, worlds in two groups, cycles, a `defaultWorld` outside the groups, game rule names.
2. Check `plugins.lock` against the catalog, and download each jar with its checksum checked.
3. Download the pinned Paper build and check its checksum.
4. Prepare maps: copy templates, run scripts (or reuse cached output), paste `builds` in the throwaway server, and refuse maps the target version cannot load.
5. Merge config fragments into a staged tree.
6. Generate the startup plan: `server.properties` (with `level-name` set to `defaultWorld`) and `plan.json` with each world's lifecycle and location, every plugin's kept paths, and the ordered command list.
7. Write a self-contained folder with a generated `Dockerfile`, ready for `docker build`.

**Start (container entrypoint)**

1. Empty the server folder, link in the jars, copy the merged config files (filling in `${env:...}`), and link each plugin's `keep` paths, player folders and server-state files from the volume.
2. Recreate every rebuilt world from the image. Link persistent worlds from the volume; warn if their `map` or `builds` changed since they were created.
3. Start Paper. Once loading finishes, run the command list over RCON, moving any newly created persistent world onto the volume right after it is created.
4. Report the container healthy only after the commands have succeeded. On SIGTERM, stop the server cleanly.

## Pitfalls and open questions

Pitfalls the builder guards against:

- **A plugin that stores player state outside its `keep` paths** loses it on the next start. The audit lists such files after a test run; an upgrade that moves a plugin's data needs the same check.
- **Changing a persistent world's generator or seed** leaves visible seams between old and new chunks. The entrypoint warns about this drift; the world keeps its terrain until its folder is deleted.
- **Minecraft 26.1 changed the world layout.** Every world lives inside the default world's level folder (`dimensions/minecraft/<name>/`), and player files moved to `players/`. The builder picks the layout from the Minecraft version, and rejects pre-26.1 templates until they are upgraded.
- **Minecraft refuses symlinks in world folders** unless their targets are listed in `allowed_symlinks.txt`. The entrypoint writes that file for the volume.
- **Multiverse will not create a world into an existing folder**, so a new persistent world cannot be created straight onto the volume. The entrypoint creates it in place and moves it right after.
- **Game rule names changed in 26.1** (`doMobSpawning` → `spawn_mobs`). The builder rejects old names and suggests the new ones.
- **Multiverse's `worlds.yml` format changes between releases.** Generating `mv` commands avoids this; their syntax lives in overridable templates.
- **Minecraft 26.x enables the whitelist by default.** Set `white-list` explicitly in `serverProperties`, since `server.properties` is rebuilt from the spec on every start.

Open questions:

- [ ] Which database do LuckPerms and the economy plugin share: MariaDB or Postgres?
- [ ] When several servers share groups behind a proxy, does the proxy config get generated from the same manifests?
- [ ] Should there be a `worldspec-run backup` command that pauses saving and archives the volume without stopping the server?
