# Overnight 2026-12-11: what landed, what to test, what needs you

Branch **`fix/issues-2026-12-11`** (local, not pushed, not merged). Five commits on top of `main`:

| Commit | What |
|---|---|
| `fbbfd94` | Bugs #176 #180 #182 #186 · features #181 #188 #189 #190 #191 |
| `f1d8401` | Looks and values: #136 #168 #179 #187 #193 #196 #198 #200 |
| `cc04ce1` | Later "Available from" ages (Mahazona, Discord), #192 card 467, #194 tree builders |
| `a4596fe` | #194 on the unique-unit panel; QA round 36 script |
| `8feeaea` | #177 hero range / reload / accuracy / sight |

Every bug fix has a test confirmed failing on the old code. Nothing here is in-game tested yet.

## Test round: qa_36

- Mod: `ignore/qa_36/qa_36.zip` (built by `scripts/build_qa_mod_36.py --verify`, which re-applies each civ and checks the DAT for what the checklist promises — it caught a bug of mine before you saw it).
- Phone checklist (synced, I read results back): **https://claude.ai/artifact/25fzqBZ8s3b75UN7dkhLHH**
- QA Kilwa over Britons · QA Legion in the **Romans' own slot** · QA Looks over Franks.

Most uncertain, worth watching most closely:
1. **#194 Serjeant builds Watch Towers** — inferred from the DAT (the Serjeant's own build/repair tasks name the Donjon). Where its button lands is unknown.
2. **#193 "vs injured"** — the HP Modifier task (160) read as "up to +work_value_1 more damage as the target's HP falls" from the Kona's description; the 0.1/0.15 second value is copied, not understood.
3. **#192 Incendiary Trade Cogs** — copies attribute 57 (dead unit = the blast) and 73 from Incendiaries onto the Trade Cog.
4. **#182** — the fix is certain from the DAT (the TC's quadrants each carried the aura); the in-game number should read +20/min, not +80.

## Decisions for you

### 1. #169 — a Hand Cannoneer line for the AI
The game's `unitlines.json` has none; Promi trains `hand-cannoneer` (unit 5) by itself, so an added Hand Cannoneer tier can't join an AI line.
- **A. Leave it** and answer the issue: the AI trains the Hand Cannoneer itself, not a line, so extensions after it are player-only.
- **B. Add a "hand-cannoneer-line" to unitlines.json and patch Promi's units.per** to use it (as the Pasture patch does per slot). Risk: unverified that a new line Identifier becomes a usable .per symbol — if not, the patched script fails to load and the AI breaks. Would need a probe mod first.
- **C. B, but only as a probe** in a QA mod, then decide.

### 2. Look size restriction (Discord, 2026-12-08)
You floated `[x] Only allow similarly sized units` (default on); Maelstrom argued looks should stay same-type/size. Untouched tonight.
- **A. Keep the restriction**, no toggle.
- **B. Toggle, default on**, as you proposed — the build would also need to keep the unit's own hitbox (it copies the look's selection box today).
- **C. Allow across sizes only within a kind** (cavalry ↔ elephants), not infantry ↔ cavalry.

### 3. #197 — pillage (resources from fighting / kills)
Mechanism found: task 154 on infantry and cavalry, scaled by player resources 274 (infantry kills of villagers/trade/Monks — the Vikings' Chieftains sets it to 1) and 284 (cavalry fighting military). But the task's own fields read resource -1 and rate 0 on every unit I checked, so where the real rate lives is unclear.
Follow-up the same night: task 154 sits on the same 34 units in every civ (heroes such as Richard the Lionheart) and **not on the Keshik**; Chieftains today is attack vs cavalry/camels, not gold. So the Keshik's gold isn't a DAT task — most likely the game's XS script (Effects.xs), like Coiled Serpent Array ([[XS-driven techs]] in memory).
**Found later that night — the recipe exists, in `resources/_common/xs/Effects.xs`:**
- *Chieftains* (Vikings, EffectFunction5): infantry get task **154 Loot** vs trade boats, Monks and relic carriers — work_value_1 **20**, productivity resource **274** (Infantry Kill Reward), resource out **gold**.
- *Tuntian* (Wei, EffectFunction4): every military class gets task **151 GenerateResources** — work_value_1 0.01, productivity **287** (Military Food Trickle), out food, combat flag 3, search wait 1, auto search 3, owner type 5, gather type 1.
- XS task attribute → DAT field: ProductivityResource → `resource_multiplier`, ResourceOut → `resource_out`, OwnerType → `target_diplomacy`, AutoSearch → `auto_search_targets`, GatherType → `gather_type`, EnableTargeting → `enable_targeting`. The 34 heroes' task 154s are disabled Loot templates to copy.
So a card can write these tasks onto the civ's own units at build time, as auras and no-drop-off already do. Your call is the shape:
- **A. "Loot": +N of a resource per kill** of a chosen class (the Chieftains shape). Simplest; the numbers are the game's.
- **B. "Income while fighting": N per second** (the Tuntian shape) — needs one more probe: what resource 287 holds for Wei.
- **C. Both, as two card effects.**
- **D. Park it.**

### 4. #183 — unique ships
The second unique unit trains at the Castle, which can't launch a ship.
- **A. A Dock unique-unit slot** (a third pick, trained at the Dock) — new machinery.
- **B. Ships as "+ Add Unit" lines at the Dock are already possible** — answer the issue that way, plus a look picker for them.
- **C. Let the second unique unit choose Castle or Dock.**

### 5. The buildings theme — #83, #166, #185, #195
Customise what a building trains/needs, add building lines, train at towers/scenario buildings, an extra building slot (Caravanserai, Feitoria, Trade Workshop…). One planning session rather than piecemeal; "Also train at" and the Revetments/Fort Walls machinery are the closest precedents.

## Answers to post (no code)

- **#184** Building work rate: already there — custom bonus, target a building (or "Military buildings"), effect *work rate*: it reads "train and research N% faster", as the Goths' team bonus.
- **#179a** Non-unique lines at the Castle: already there — the Castle's "+ Add Unit" slot takes any unit as a line beside the unique unit.
- **#178** Royal Lancer and Steppe Lancer buffs: can't reproduce — the Royal Lancer is an added tier and gets every effect that names the Steppe Lancer (tested with the Mongols' card, a custom card, Chemistry…). Please send the civ file and which buff.
- **#168** done as far as the engine allows: high ground is player-wide (resources 211/212/272/273); there is no per-unit field, and nothing changes speed with elevation.
- **#199** Market/trade bonuses: needs specifics — which effects?
- **Discord (Mahazona)**: the Xolotl Warrior is a campaign unit, not in any civ's tree — "+ Add Unit" at the Stable adds it.

## Close after the test round passes
#136 #168 #176 #177 #179 #180 #181 #182 #186 #187 #188 #189 #190 #191 #192 #193 #194 #196 #198 #200 (and #184 #179 with the answers above).
