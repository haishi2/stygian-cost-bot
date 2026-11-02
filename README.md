# Stygian Cost Calc

Discord bot that calculates Genshin Impact character and team costs.

**Formula (per character):** limited 5★ base `1` + `1` per constellation + weapon
(`1` signature 5★, `0.5` other limited 5★, `0` standard 5★ or below 5★). Standard 5★ and
4★ characters cost `0`. Exceptions (e.g. Ayato C3 → 0) replace individual parts.

## Setup

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # set DISCORD_TOKEN, REDIS_URL, OWNER_IDS
.venv/bin/python -m bot
```

Redis is optional. Without it the bot still works, but every UID lookup hits Enka.
On start-up the bot diffs the icons the game data needs (characters `c_<id>`, weapons `w_<id>`,
constellations `con_<id>_<n>`) against its application emojis and uploads only the new ones,
in the background. The first run uploads ~1,170; later runs only add new characters/weapons.

## Deploying (Docker Compose)

On a Linux server with Docker installed:

```bash
git clone <your repo> stygian-cost-calc && cd stygian-cost-calc
cp .env.example .env   # set DISCORD_TOKEN and OWNER_IDS; REDIS_URL is set by compose
docker compose up -d --build
docker compose logs -f bot   # look for "Connected to Redis" and "Logged in as ..."
```

This runs two containers: the bot, and a private Redis cache that isn't reachable from the internet.
Both restart automatically after crashes and reboots.

| Folder | Contents | Notes |
| --- | --- | --- |
| `data/` | `rules.json`, plus the starting `exceptions.json` / `editors.json` | Tracked in git, mounted read-only |
| `state/` | `exceptions.json`, `editors.json` written by the bot | Created on first start from the `data/` copies. Not in git, so **back this up** |

- **Code changes:** `git pull && docker compose up -d --build`.
- **`rules.json` changes:** `git pull`, then `/exception reload` in Discord. No rebuild needed.
- **Editing exceptions by hand on the server:** edit `state/exceptions.json`, then `/exception reload`.
  The copy in `data/` is only used on the first start.
- Run only one copy of the bot per token.

## Commands

| Command | Who | What it does |
| --- | --- | --- |
| `/cost manual` | Everyone | Opens a private team builder: element filter, character, constellation and weapon dropdowns, plus **Add / Undo / Clear / Share** buttons. **Share** posts the result publicly. |
| `/cost uid <uid> [characters]` | Everyone | Breaks down costs from a player's Enka showcase. `characters` is an optional comma-separated list (e.g. `ayato, kazuha`); leave it empty for the whole showcase. |
| `/exception constellation <character> <constellation> <cost> [note] [scope]` | Editors | Overrides one constellation's cost (e.g. Ayato C3 → 0). |
| `/exception base <character> <cost> [note] [scope]` | Editors | Overrides a character's base cost. |
| `/exception weapon <weapon> <cost> [character] [note] [scope]` | Editors | Overrides a weapon's cost, for everyone or for one character only. |
| `/exception remove <id>` | Editors | Removes an exception (the ID autocompletes). |
| `/exception list [character]` | Everyone | Shows the exceptions that apply in this server. |
| `/exception reload` | Developer | Re-reads the three JSON files after you edit them by hand. |
| `/editors add <user>` | Server admins | Lets a user edit this server's exceptions. |
| `/editors remove <user>` | Server admins | Takes that permission away. |
| `/editors list` | Server admins | Shows the current editors. |

**Who counts as what:**
- **Editors:** the bot owner, members with **Manage Server**, and anyone added with `/editors add`.
- **Developer:** the user IDs in `OWNER_IDS`, or the bot application's owner if that's left empty.
- **`scope`:** defaults to `server`. Only the developer can set `global`.

## Data files (`data/`)

- `rules.json`: cost values, standard characters/weapons, signature weapons and name aliases.
  Names must match Ambr's English names. Update it when new characters or weapons release.
- `exceptions.json`: `global` exceptions plus per-server ones under `guilds`. Server
  exceptions override global ones for the same target, and a character-specific weapon
  exception beats a generic one.
- `editors.json`: per-server editor user ids.

## Tests

```bash
.venv/bin/python -m unittest discover tests
```
