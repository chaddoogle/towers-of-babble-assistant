# Hand-over notes: what's done, what's next

The status of the assistant at the end of the first build session (2026-12-11), so work can pick up from here.

## Tested
- **Rack reader:** reads both tile rows (rack plus typing row) from real game captures, using a glyph-strip OCR trick; tested on a live 12-tile rack.
- **Wave counter, level name and resources:** read from the full-resolution capture ("Wave 4/10", wood/ore/crystal and button costs), tested live.
- **Relic dialog:** card names, descriptions and TAKE buttons read correctly from a real dialog; owned relics read from the map's bottom-left label.
- **Loadout screen picks:** tested live.
- **Learning log** (`OneDrive/TowersOfBabble/logs/game_log.jsonl`): level results, wave previews, relic offers and words played are all being recorded in real runs.

## Not tested live yet
- Autoplay's **new** behaviour: buying upgrades first, picking relics via TAKE, deploying the Inventory, harvesters next to nodes, lattice placement, and stopping on your key or click. Each piece has been checked on screenshots or with simulated input only.
- What **UPGRADE LETTERS** shows when clicked. If it opens a choice, autoplay logs it and hands control back.

## Ideas and next steps
1. **Learn placement from your own runs:** log building positions (by diffing the map before and after a drop), then copy the shapes and spacing of your successful clusters. The log already records outcomes (`level_result`) to compare against.
2. **Meta-word placement for autoplay:** choose the order and lattice slots so first letters spell words in the dictionary (see `meta.py`). At present autoplay only aligns towers; it doesn't plan the spelling.
3. **Relic buying strategy:** decide when to buy at 250 ore versus saving. The first relic is 50 ore, then 250.
4. **More relic effects** in `relics.py` (WILDFIRE, MELEE, LONESOME…). Their card text is logged as `relic_offer`.
5. **Harvester count:** tune `_harvesters_wanted()` in `autoplay.py` (currently 1 + wave÷2) using logged runs.
6. **Mods:** autoplay applies mods to its last tower. Better: match the mod to the tower's field for the semantic bonus.
7. **Node detection** (`nodes.py`) is colour-based, and the blue "DOUBLE STUN" badge can count as a crystal node.

## Where things live
- `tob_assistant/autoplay.py`: bot loop. `economy.py`: purchases. `relics.py`: relics. `nodes.py`: resource nodes.
- `tob_assistant/ocr.py`: screen reading. `gamelog.py`: learning log. `words.py`: dictionary and solver.
- Calibration screenshots: press F9 in the overlay; they're saved to `debug/` (not committed).
