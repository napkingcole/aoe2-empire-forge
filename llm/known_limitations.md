# Known Engine Limitations & Workarounds

Documented constraints in the AoE2 DE dat engine that affect what's achievable via EffectCommand modding. Each entry includes the symptom, root cause, and our workaround.

---

## Farm Placement Cannot Be Redirected via EC_UPGRADE

**Symptom:** 2×2 farm bonus looks correct in unit data, but newly placed farms are still 3×3 visually.

**Root cause:** `EC_UPGRADE(50 → 845)` converts existing farms but does not redirect the placement pointer. New farms placed after the tech fires spawn as unit 50.

**Workaround:** Directly modify `dat.civs[civ_index].units[uid]` field values for unit 50 and all farm variants: `collision_size_x/y`, `clearance_size`, `outline_size_x/y` from 1.5 → 1.0.

**Remaining limitation:** Farm graphics (crop sprite) are baked at 3×3 tile size. The placement footprint becomes 2×2 but the visual may look oversized.

---

## EC_RESOURCE Trickle Requires repeatable=1

**Symptom:** Unique tech fires, "research complete" toast appears, but no gold trickle happens in-game. (Aegis cheat masked this because it sets villager work rates to 0.)

**Root cause:** `EC_RESOURCE` with `b=-1` (trickle mode) is a continuous effect that requires the engine to re-fire the tech repeatedly. With `repeatable=0`, the engine fires it once and the trickle never sustains.

**Workaround:** Set `tech.repeatable = 1` before `_append_tech(dat, tech)` in `_append_unique_tech_stubs`. This is now the correct baseline for all UT techs with trickle effects.

---

## Civ-Gate Techs Cannot Be Cloned for Prerequisite Satisfaction

**Symptom:** Copying tech 768 (Burgundians Castle Age gate) into a new slot for a custom civ doesn't make tech 209 (Cavalier) satisfy its prerequisites.

**Root cause:** Tech 209's `required_techs` tuple contains the literal ID 768. It checks whether tech 768 has fired, not whether "any civ-gate tech with the same purpose" has fired. Our allocated copy has a different ID and is never checked.

**Workaround (preferred, added 2026-09-04):** don't clone the downstream tech — **add the copy as an alternative prerequisite on it.** `required_techs` is a 6-slot tuple, usually with spares, and `required_tech_count` is "N of the listed", so writing the copy's id into a free slot and leaving the count alone makes the copy one more way to satisfy the same requirement. Other civs are untouched: they cannot research a tech gated to ours, and their own route still satisfies the count. `civ_appender._add_alt_prereq(dat, original_tid, new_tid, limit=None)` does this; pass `limit` to avoid rewiring copies you just appended. Two bonuses depend on it — 282 (Winged Hussar, tech 786 wants 3 of `[115, 254, 788, 789]`) and 105 (nine `civ=36` eco shims). Both confirmed in-game 2026-09-04.

**Older workaround (more invasive, only if no free slot exists):** create a civ-specific copy of the downstream tech itself with simplified `required_techs`, then disable the global one via type=102 so it doesn't duplicate later. `_add_alt_prereq` logs a warning naming the tech when it finds no free slot, which is the signal to fall back to this.

---

## Opt-In Techs Invisible Without type=8 Unlock

**Symptom:** Battle Elephants or Elephant Archers in tree[0] but never appear in training buildings.

**Root cause:** These techs are not in any vanilla civ's type=102 pool — they're globally opt-in. Omitting type=102 for them doesn't enable them; they need an explicit `type=8` command in the TT effect.

**Workaround:** `_apply_tech_tree` Step 0 builds `ec8_unit_techs` by scanning all vanilla TT effects for type=8 commands, then Step 3b adds the appropriate type=8 commands for any tree[0] units that need them.

---

## Empty research_locations Causes Tech to Be Silently Ignored

**Symptom:** Auto-fire tech with no research location never fires.

**Root cause:** A completely empty `research_locations` list causes the engine to skip the tech silently (treated as malformed).

**Workaround:** Always provide at least one `ResearchLocation(location_id=-1, research_time=0)`. This is the canonical form for auto-fire techs.

---

## EC_ADD/EC_MULTIPLY Do Not Work on Newly Appended Unit IDs

**Symptom:** Tech fires but newly cloned unit's stats are unchanged.

**Root cause:** The AoE2 engine does not process EC_ADD or EC_MULTIPLY targeting unit IDs that were appended to the DAT by a mod. Only commands targeting pre-existing vanilla unit IDs work reliably.

**Workaround:** Bake all stat changes directly into `dat.civs[civ_index].units[new_id]` field assignments during the build step. Do not use tech effects to apply deltas on custom unit IDs.

---

## blast_damage Is Not Settable via EffectCommand

**Corrected 2026-11-25.** `blast_attack_level` IS settable: it's attribute 44
(precedent Peltasts, effect 1253; our blast-radius card uses it, #140). A slow on
attack is not `blast_damage` at all but a Stinger task (advanced_techniques.md).

**Root cause:** `unit.type_50.blast_damage` has no EffectCommand attribute ID.

**Workaround:** Pre-set these fields on the unit in the DAT. To gate behind a tech, create a cloned "buffed" unit with the fields pre-set (enabled=0), then use `EC_UPGRADE(base → clone)` + `EC_ENABLE(clone, 1)` in the tech effect.

---

## ATTR_WORK_RATE Does Not Affect Generate-Resources Tasks

**Symptom:** `EC_MULTIPLY c=13` on a building speeds up unit production but has no effect on resource generation tasks.

**Root cause:** `action_type=151` generate-resources tasks are not governed by the work rate attribute. They only respond to direct mutation of `task.work_value_1` in the DAT, or a per-civ multiplier resource (e.g. resource 213 for Keshik gold).

**Workaround:** Set the multiplier resource to a positive value via `EC_RESOURCE` in the tech effect; set it to 0 to disable. Gate the task itself via resource rather than work rate.

---

## Generate-Resources Tasks Require Presence in civ[0] AND unit_headers

**Symptom:** Resource generation tasks added to a specific civ's unit never fire.

**Root cause:** The engine checks `data.civs[0]` (the template/Gaia civ) to determine whether a unit CAN run tasks at all. Tasks must also exist in `data.unit_headers[unit_id].task_list`. Adding tasks only to the target civ is insufficient.

**Workaround:** Always add generate-resources tasks to BOTH `unit_headers[uid].task_list` AND every civ's `units[uid].bird.tasks`, including civ 0.

---

## All Civs Must Have the Same Unit Array Length

**Symptom:** Engine crash on map load, or invisible units.

**Root cause:** The engine reads unit counts from the DAT header and assumes all civs have the same number of units. A mismatch causes undefined behavior or a hard crash.

**Workaround:** When appending a new unit, always append a clone to ALL civs in a loop before applying any civ-specific stat changes.

---

## String Override Scope: 7xxx IDs vs 79xxx IDs

**Symptom:** Custom UT name shows correctly in the "research complete" toast but shows the wrong name on the button in the building panel.

**Root cause:** Overriding a vanilla string ID (e.g. 7419 for Britons' Yeomen) replaces the string globally. The toast picks up the override but the in-game button label may cache or re-derive from vanilla sources.

**Workaround:** Use 79xxx+ range IDs for all custom button labels (new strings, not overrides of vanilla IDs). NapKingCole's Unhinged Empires mod convention.

---

## Duplicate Same-ID String Writes Resolve Alphabetically, Not by Write Order — Silently Breaking "First Definition Wins"

**Symptom:** Two different code paths legitimately write different text to the same string ID (e.g. a generic "bare unit name" block alongside a newer, richer "name + cost + stats" tooltip block for the same unit). The SHORTER/alphabetically-earlier text wins in-game, regardless of which block actually ran first or is "more correct" — confirmed live: a bare `"Gendarme"` line beat a fuller `"Train <b>Gendarme<b> (<cost>) \n..."` line for the exact same ID, purely because `'G' < 'T'`.

**Root cause:** `build_all.py`'s final string-combining step re-sorts all lines by `(numeric_id, full_line_text)` to group them into contiguous blocks (a requirement for some picker-description overrides to render — see the "120150+i" note elsewhere in that file). The documented assumption was "AoE2 DE key-value files are first-definition-wins," but resorting by the line's OWN TEXT as the tie-breaker does not preserve original write order — it makes the outcome depend on which string sorts alphabetically first. (`app.py`'s build path doesn't re-sort at all, so it was never affected by this specific bug — but also can't rely on contiguous-block grouping for the cases that need it.)

**Workaround:** Tie-break on the line's original insertion index, not its text — `sorted(enumerate(lines), key=lambda x: (extracted_id, x[0]))`, then re-emit `line for _, line in ...`. This makes "first write wins" actually true again.

**Better: don't write the id twice at all (2026-09-04).** The tie-break above restores a deterministic order, but "first write wins" is still an assumption about undocumented engine behaviour, and it silently decides which of two texts a player sees. All three builders now track an `_owned_sids` set: `extra_unit_strings` records every id it claims, and the later generic block skips any id already owned (`_put()`). Duplicate count across a two-civ batch went from several to zero. Two collisions this found:
- a KM-custom UU's rich Castle tooltip (`sid+21000`, `sid+100000`) being re-emitted as a bare unit name, so the cost and description a player saw depended on the tie-break;
- Castle/Imperial UT text, where `civ_result["castle_ut_desc_sid"]` **is** `name_sid+1000` — the short research-button label — and the full tooltip paragraph was being written on top of it.

When adding a new string-writing block, give it an ownership check rather than ordering your appends and hoping.

---

## A Unit Has Only 3 Cost Slots, and Population Usually Takes One

**Symptom:** a unique unit asked for 65 wood + 30 gold comes out costing its vanilla 45 food + 30 gold. The wood is dropped with no error.

**Root cause:** `creatable.resource_costs` is a fixed 3-tuple (`tuple[ResourceCost, ResourceCost, ResourceCost]` — verified across all 1218 creatable units in the DAT, every one has exactly 3). Most trainable units spend one slot on population (`type=4`, `flag=0`), leaving room for **two spendable resources**. Merging a *new* resource type into a unit that already charges two therefore has nowhere to go. Non-standard types 214/215/501/514 also appear in that slot on a handful of units.

**Workaround:** treat the cost fields as a complete replacement, not a patch — clear the spendable slots and rewrite them, preserving any slot whose type is outside 0-3. When the request needs more slots than exist, warn naming what was dropped rather than failing silently (`civ_overrides._apply_uu_overrides`). (An older `civ_appender._apply_unit_costs` on an unreachable append-a-custom-unit path reset *all* slots including population; that path was deleted 2026-09-08.)

---

## Fish Trap Has No Tech-Tree Editor Node

**Symptom:** unticking the Fish Trap has no effect; it stays buildable.

**Root cause:** unit 199 appears in the union `Building` data but has no node in `FULL.json` or in any of the 54 per-civ layouts — the editor cannot draw or toggle it. So its absence from a civ's tree array carries no intent: every civ's tree lacks it, including the 53 that should have one.

**Workaround:** none currently. It is deliberately excluded from the disable sweep, because sweeping "absent from tree" would remove Fish Traps from every civ. Giving it a node in the Dock column is the real fix. Same reasoning applies to any future node-less entity — see CLAUDE.md quirk 15.

---

## On-Hit Effects on One Unit Share One Switch

**Symptom:** Archers poison from the Castle Age (a custom card), and a Castle UT gives the unique unit, also an archer, a slow on hit. The slow works as soon as the poison does, before the tech is researched. The build warns: "... is built into the units, so it works from the start rather than once researched."

**Root cause:** each on-hit effect is its own task on the unit (action 157), but one Combat Ability bit (attribute 63, value 128) switches on **all** of a unit's 157 tasks. The first card that asks for the bit gets it (`ability_bit` in `civ_appender._custom_bonus_resolver`); a later one can't ADD it again, since that would carry into the next bit. "From the start" in the warning really means "from whenever the first effect switches on".

**Workaround:** none in the build. The player can give the later effect to units that have no other on-hit effect.

**Possible fix, untested:** auras had the same problem (#201), solved by gating each task on a player resource (`task.enabled`), which the later tech sets to 1. Whether action 157 respects `task.enabled` needs an in-game test. Read from the DAT and our build output on 2026-12-29; the early start itself has not been watched in game.
