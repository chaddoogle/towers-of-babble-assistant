# Towers of Babble Assistant

> **Unofficial fan tool.** Not affiliated with or endorsed by the developers of *Towers of Babble*.
> It only reads your screen and the game's own data files on your PC, and it sends keyboard and mouse input when you turn autoplay on. Check that the game's rules allow this before using autoplay in ranked play.

A Windows helper for the Steam game **Towers of Babble** (a Scrabble × tower-defence roguelike):

- **Overlay (default):** a small, movable, see-through window that stays on top of the game. It reads your rack, ranks every word you can make, and shows tips.
- **Autoplay (optional, off by default):** types the best words, drops them next to your cluster, tries to buy a relic, and starts the next wave.

## What the overlay shows

- **Rack:** the letters it read from the bottom panel.
- **Top 8 words:** each with its role (`tower`, `harvester`, `mod (adj)` or `mod (verb)`), a power score, and its real stats (damage, HP, range, specials, mod bonuses).
- **★ Known strong:** the best word from the in-game stats scan (`knowledge/word_stats.md`), shown alongside the longer, unfamiliar picks.
- **Wave plan:** the set of words that gets the most total power out of the rack. Tiles are used once and refill between waves, and **clearing the rack** pays out resources and can trigger relics, so plans that use every tile get a bonus and are marked `✔ CLEARS RACK`.
- **Meta words:** from the towers you've played this level, it suggests a rack tower whose first letter would complete a short meta word (for example "JAMMERS + your I/N towers in a line → JIN") and shows what that word gives. You line the towers up yourself.
- **Relics:** when "Choose a Relic" is open, it recommends a card, reading each card's name and description. Relics you own (read from their labels in the map's bottom-left corner, or taken by autoplay) change word scores. For example, **ENDING** (+50% tower damage per X, Y or Z in the name) boosts tower words with those letters, and **REVOLUTION** boosts towers with no pierce, multishot, chain or splash. Effects are in `tob_assistant/relics.py`; unknown relics are scored from keywords in their text and logged.
- **Buy first:** in the build phase it reads wood, ore and crystal and tells you what to buy before typing words (+RACK → UPGRADE LETTERS → BUY RELIC → +HVST), or what you're saving for.
- **Placement hint:** whether the top tower is a tank (spawn side), damage (behind the tanks) or an aura (middle of the cluster).
- **Inventory:** words carried over in your Inventory, with a reminder to deploy them.
- **Loadout picks:** on the pre-level Loadout screen, it reads your Unlocked Buildings and the number of open slots, then suggests what to take. It favours power but mixes roles (aura, multishot, splash, damage), with a small bonus for splash and slow crowd control.
- **Tips:** short rules from the knowledge map (harvesters must be in range of their node, snowmen need shred, and so on).

### Where the words come from

The game ships its dictionary in `TowersOfBabble_Data/StreamingAssets/units.json`: about 195,000 words, each with its kind and a power "budget" that grows with length and letter rarity. The assistant reads that file **from your own install at runtime**, so suggestions use the game's real dictionary and real stats. Nothing from the game is copied into this repository. Words on the game's blacklist are skipped.

## Setup

1. Install Python 3.11 or newer (developed on 3.14). On Windows, use the `py` launcher.
2. Install the requirements:
   ```powershell
   py -m pip install -r requirements.txt
   ```
3. Start Towers of Babble, then run:
   ```powershell
   py -m tob_assistant
   ```
   Or double-click `run_overlay.bat`.

If the game isn't in a default Steam library folder, set `TOB_GAME_DIR` to the folder that contains `TowersOfBabble.exe`.

Windows OCR needs the English language pack, which is installed on most English Windows systems.

## Hotkeys (global)

| Key | Action |
|---|---|
| **F8** | Re-read the rack now (it also refreshes every 3 s) |
| **F10** | Turn autoplay on or off |
| **F7** | Hide or show the overlay |
| **F6** | Set autoplay's drop anchor to the current mouse position |
| **F9** | Save a debug capture and OCR dump to `debug/` |

Drag the overlay by its title bar. The buttons there are `Auto`, `⟳` (refresh) and `✕` (quit).

## Command line

```powershell
py -m tob_assistant --rack QUIXOTIC      # solve a rack without the game
py -m tob_assistant --debug-capture      # save what the reader sees
py -m tob_assistant --refresh 2 --alpha 0.8
```

## Learning log

While the overlay runs, it appends what it sees to a JSON Lines file, one event per line:

`%USERPROFILE%\OneDrive\TowersOfBabble\logs\game_log.jsonl`

The folder is created if it's missing. Each line has `ts` (an ISO timestamp), `event`, `level` and `wave` (when known), plus the event's own fields:

| event | fields |
|---|---|
| `rack` | `letters` read from the rack |
| `word_played` | `word`, `source` (`suggestion` / `user` / `autoplay`), `letters`, `anagrams` |
| `new_word_card` | `word`, `type`, `stats` (lines from the "New Word Discovered" card) |
| `wave_preview` | `raw` text lines (enemy names, HP, DMG, ARMOR, notes) |
| `meta_word` | `text`, e.g. `VIA (across) +.21 Hrv Spd` |
| `relic_offer` / `relic_taken` | `choices` / `relic` |
| `level_result` | `waves_survived`, `rank`, `top_damage_towers` |
| `note` | `text` |

Example:

```json
{"ts": "2026-12-11T19:59:36+00:00", "event": "level_result", "level": "NEUTRON", "wave": 10, "waves_survived": 9, "rank": 16, "top_damage_towers": ["OXIDANTS", "VOLTAGE", "NEBULA"]}
```

The log is kept cheap: a screen region is only OCR'd again when its pixels change, and each card, preview, tooltip and result is logged only once. A `word_played` is inferred when tiles leave the rack and spell a dictionary word.

Add a note of your own with `py -m tob_assistant --note "snowmen on wave 6 shrugged off ZITI"`.

**Turning it off:** start with `py -m tob_assistant --no-log`, or set the environment variable `TOB_LOG=0`. To write somewhere else, set `TOB_LOG_PATH`.

## Autoplay (best effort)

When you turn it on, autoplay repeats this loop:

1. Wait until the **Start Wave** button is visible (the build phase).
2. **Spend before typing words**, in this order:
   1. **+RACK** (wood). A bigger rack means longer words, more letters for the crystal upgrade, and more chances to trigger relic effects.
   2. **UPGRADE LETTERS** (crystal).
   3. **BUY RELIC** (ore). It reads the three cards, picks the best one for this run, and clicks that card's **TAKE** button.
   4. **+HVST** (wood), only with wood left over.

   Resources and costs are read from the bottom-left panel at full resolution. If a purchase opens a dialog it doesn't recognise yet, autoplay records it in the learning log and hands control back to you.
3. **Deploy the Inventory.** Every stored word (including your loadout buildings) is placed straight away. Waves ramp hard, so an easy wave 3 says nothing about wave 4, and stored words are wasted.
4. **Keep income up with harvesters.** It aims for 1 + wave÷2 harvesters, each next to its **own** resource node of the right type (so nodes aren't mined out), choosing the free node nearest the cluster. Wood comes first (for +RACK), then crystal, then ore. With the **RECYCLED** relic, which pays 250 when a node is mined out, it allows two per node.
5. Work out the best plan for the rack, type a word, and press Enter. Towers come first. Mods are applied to the last tower it placed.
6. Drop the held building into a tight cluster so towers protect each other. Towers sit on one lattice, 2 map tiles apart, so rows and columns line up exactly and their first letters can form meta words:
   - The first tower goes on open floor part-way from the enemy spawns (the red hatching) towards the map centre. Press **F6** over a spot to choose it yourself.
   - **Tanks** (high HP or armour) go on the spawn-facing side, **damage** towers just behind them, and **aura** towers in the middle so their auras cover their neighbours.
   - Each spot must look like open floor, so cliffs, slopes, resource nodes and existing buildings are skipped. If a drop still fails and the word lands in the Inventory, it tries the next spot, placing from the Inventory.
7. Click **Start Wave** once no playable word is left. It never starts a wave if it couldn't read the rack or hasn't placed a tower. Then it waits for the wave to end and repeats.

It uses the game's input quirks: press, move 1 to 4 px, then release, because plain clicks are often ignored. It never presses Escape, which opens the pause menu where Restart sits under Resume. It also refuses to click near the "DELETE THIS BUILDING" button.

**Taking over:** autoplay stops as soon as **you press a key or click a mouse button**. Moving the mouse to watch is fine. Low-level input hooks tell your input apart from the bot's own simulated clicks and keys. It also stops if the game stops being the active window.

### Limitations

- **Placement is best effort.** Floor and spawns are found by colour, not by understanding the map. It doesn't plan around enemy paths, and it never deliberately places harvesters by their resource node.
- Relic and resource reading rely on OCR of on-screen text. Only a few relic effects are modelled so far (ENDING, REVOLUTION, RECYCLED).
- Meta-word ideas come from the towers you've played this level (inferred from the rack), not from reading the map. Autoplay doesn't arrange towers to spell them.
- The rack reader was tuned on the game's tile layout around y≈740 of a 1456×819 frame. If it misreads, press **F9** and look at `debug/`; the region is `RACK_BOX` in `tob_assistant/ocr.py`.
- The rack-clear bonus in the plan is a guess, because the real payout isn't known. Tune `CLEAR_BONUS_*` in `words.py`.

## Project layout

```
tob_assistant/
  gamewin.py   find, capture (PrintWindow) and scale the game window
  ocr.py       rack and inventory reader (Windows OCR)
  words.py     game dictionary loader, solver, wave planner
  engine.py    capture → OCR → solve
  gamelog.py   append-only learning log (JSON Lines)
  loadout.py   loadout-screen reader and picks
  economy.py   resource panel reader and purchase order
  meta.py      meta-word ideas
  overlay.py   tkinter overlay
  autoplay.py  optional bot
  hotkeys.py   global hotkeys
  knowledge.py tips
knowledge/     rules, word stats and dictionary notes gathered from play
```

## Knowledge

`knowledge/` holds notes from a full run (NEUTRON cleared with all 8 waves, plus 9 endless waves):

- `knowledge_map.md`: rules, controls, economy, meta words and lessons from endless mode
- `word_stats.md`: exact in-game stats for 252 words, plus top picks
- `dictionary.md`: the in-game Dictionary tab lists
