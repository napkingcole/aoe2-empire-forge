This directory, /aoe2civbuilder/, is a civilization builder for the PC game Age of Empires 2:Definitive Edition. Krakenmeister's ("KM") civ builder served as inspiration, but it has become stale and unmaintained. For that reason, we are using Python and Genieutils Python port to create a new civilization builder.

Right now, there are two phases:
1. Utilizing KM's generated civilization JSON files to create stable mods for the community to use, and

2. Building out a full UI, utilizing Flask as a web application/app for users to create civilization names, architecture sets, tech trees, unique units, bonuses, and unique techs, and generate a game mod, right from their own computer, so there is no reliance on a third party service.

Currently, we are in phase 2: Empire Forge has a full UI and Flask web app.

**Start with [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**: how a civ becomes a mod, what each file does, and where to make a given change. [CONTRIBUTING.md](CONTRIBUTING.md) covers setup, environment variables and releases.

### Everyday commands

```
./venv/bin/python app.py                              # the app, on :8080 (restart it after a .py change)
nice -n 19 ./tests/run_all.sh --quick -j 2            # everyday tests
nice -n 19 ./tests/run_all.sh -j 2                    # the full suite, before a merge (allow 20 minutes)
./tests/run_all.sh test_added_lines.py                # named files only
```

A new test goes in `TESTS` in `tests/run_tests.py`. `SKIP` in the results means something went unchecked. Tests never read `my_civs/` or `ignore/`; use `tests/civ_fixtures.py`.

**Three build routes** write the mod: `app._run_build_job` (the Build Mod page, the one players use), `wizard_build.build_wizard_mod` and `build_all.build_mod`. They share `civ_overrides.apply_civ_with_overrides`, but each writes its own strings, so a text change must reach all three ("all three routes" below means these).

---

## Philosophy
1. When in doubt about a piece of information (unit, upgrade, tech, effect, etc), consult the knowledgebase below. Don't assume your change will work unless it already exists elsewhere in our tool - AoE2's game engine is quirky, and there is a specific way of modifying it.

2. **Find the precedent before inventing the mechanism.** Searching the DAT for an effect that already does the thing beats reasoning about the field. "Is attribute 101 on a building its construction time?" — settled in one scan by seven vanilla effects named `C-Bonus, TC constr time`. Beware the one that only *looks* right: armour class 31 sits on 99.3% of units at zero and is useless, because it is the cavalry-vs-buildings class.

3. **I know the game; you know the data. Ask me.** When a card and its effect disagree, the first question is "did DE change this bonus?", not "how do we implement the card text?" — half the first catalog audit was stale wording, not broken code. Patch history and intended feel are mine to answer. Never invent card text for something nobody has named.

4. **Internal names lie.** `unit.name` is a codename: 775 is `MONKY` (the Missionary), 1137 is `TIGER` (an elephant slot). Three wrong units hid in the catalog for months because the codenames looked plausible. Resolve display names with `civ_appender.unit_label()`.

5. **Less is more. A card that does nothing is worse than no card.** Withdrawing ten team bonuses that quietly ran some other bonus's effect was right; so was hiding "Attack Ignores Armor" rather than approximating it. If it cannot be done properly, remove it and say so. No caps, limits or cleverness nobody asked for.

6. **Find one, assume there are more.** Every real bug here has been a class, not an instance — one mismapped bonus became 28, one drifted catalog key became all 30. Sweep for the shape, pin it with a test, and confirm the test fails against the old code.

7. **Be explicit about what's verified.** Confirmed in-game, inferred from the DAT, or assumed — say which; that is how I decide what to test. In-game testing is the expensive step, so offer *all* pending behaviour changes before a test round, never just the safe half.

---

## LLM Modding Reference

The `llm/` directory contains comprehensive AoE2 DE dat modding documentation. Read those files when working on bonus handlers, tech tree logic, unit enabling, or resource effects.

### Other Resources

Krakenmeister's civ builder
`ignore/AoE2-Civbuilder-main`, which served as inspiration for this tool.
Github Repo: https://github.com/Krakenmeister/AoE2-Civbuilder

AoE2DE UGC Guide
`ignore/AoE2DE_UGC_Guide-main` - The Ultimate Guide to AoE2DE User Generated Content (UGC).
Website: https://ugc.aoe2.rocks/
Github Repo: https://github.com/Divy1211/AoE2DE_UGC_Guide

Aoe2 Tech Tree
`ignore/aoe2techtree` - a graphic representation of the in-game aoe2 tech tree, containing the proper civ tech trees unique techs, civ bonuses, team bonuses, and unique units.
Github Repo: https://github.com/SiegeEngineers/aoe2techtree

My civ mod tool
`~/Sites/aoe2`, specifically `build.py` - My mod, Unhinged Empires. It started on Krakenmeister's output; since 2026-09-28 it is built **by Empire Forge** (`update.py` → `build_all.py` on its `civs/`) with `build.py` as a post-step for its custom UTs, second UUs, Mint, Great Cannon and more. It imports `CAMPAIGN_STRING_POOL`, `unit_label`, `_allocate_tech` and `_grid_hotkeys` from `civ_appender` — keep those stable. A good source for special effects (auras), custom naming of units, mechanics and custom buildings; its own `CLAUDE.md` covers the pipeline.


What follows is the always-in-context summary of the most critical facts.

### EffectCommand Quick Reference

| Constant     | type | a            | b                        | c           | d          |
|--------------|------|--------------|--------------------------|-------------|------------|
| EC_SET       | 0    | unit_id      | -1                       | attribute   | value      |
| EC_RESOURCE  | 1    | resource_id  | 0=set / 1=add / -1=trickle | -1        | amount     |
| EC_ENABLE    | 2    | unit_id      | 1=show / 0=hide          | -1          | 0.0        |
| EC_UPGRADE   | 3    | from_unit    | to_unit                  | -1          | 0.0        |
| EC_ADD       | 4    | unit_id      | -1                       | attribute   | delta      |
| EC_MULTIPLY  | 5    | unit_id      | -1                       | attribute   | multiplier |
| EC_TECH_COST | 101  | tech_id      | resource(0-3)            | mode        | value     |
| EC_TECH_TIME | 103  | tech_id      | -1                       | mode        | seconds    |
| unlock tech  | 8    | (copy from vanilla) | ...             | ...         | ...        |
| disable tech | 102  | -1           | -1                       | -1          | float(tech_id) |

**Unit attribute IDs (c parameter for EC_SET/ADD/MULTIPLY):** `0`=HP, `1`=LOS, `9`=attack, `13`=work rate. See `llm/effect_commands.md` for the full table.

**EC_TECH_COST/TIME `c` is a mode, and `2` means MULTIPLY** — `0`=set, `1`=add, `-1`=signed delta, `2`=multiply. Mode 2 is how every "-50% tech cost" bonus is written (d is always a fraction), and it compounds like EC_MULTIPLY: `d ** N`, never `d * N`. Seven civ bonus cards depend on this; see `llm/effect_commands.md`.

**Standard resource IDs (a for EC_RESOURCE):** `0`=food, `1`=wood, `2`=stone, `3`=gold.

### Critical Quirks (always apply)

1. **EC_RESOURCE b=-1 trickle** requires `tech.repeatable = 1`. Our `_make_tech` defaults to 0 — set it explicitly for any UT with a trickle effect.

2. **unit.enabled does not control trainability.** EC_ENABLE b=0/1 is a visibility flag only. Trainability is controlled by whether the unit's make-avail tech is in the type=102 disable list (or missing from the type=8 unlock list for opt-in units).

3. **EC_UPGRADE redirects the build/train button only if the target already has a train_location.** It always converts existing instances; whether *new* ones come out upgraded depends on the target unit's `creatable.train_locations[0]` pointing at the same `(building, button)` slot as the source. Vanilla City Wall (370) has no train location at all, so upgrading to it silently does nothing until you copy Fortified Wall's — see the bonus 400 handler (confirmed in-game 2026-08-26). When the target can't own a button (e.g. 2×2 farms), modify unit data directly on the original unit slot instead.

4. **Battering Ram orphan pattern.** Unit 1258 (BTRAM base) is what trains — not unit 35 (Battering Ram). Tech 162 makes 1258 available; tech 712 upgrades the line. To remove rams from a civ, exclude unit 1258 from tree[0].

5. **Opt-in techs need type=8.** Battle Elephants, Elephant Archers, and similar units are globally disabled and not in any civ's type=102 pool. They require an explicit type=8 command in the civ's TT effect to appear.

    "Globally disabled" is **tech 79 `Disable Regionals`** — a `civ=-1`, no-prereq, auto-fire tech whose effect is one big type=102 list. That is the mechanism behind this quirk, and DE actively moves units onto it: Viking Sagas took it 34 → 45 entries, converting the Genitour, Llama, Condottiero and Longship away from the older **cost gate** (an auto-fire tech carrying a 1-food cost that can never be paid, since there is no building to pay it at). Our bonus code finds the unlock by **copying an existing type=8 for that tech from any vanilla civ's TT effect**, so a unit some civ legitimately has heals itself across a patch; a tech no civ unlocks has no template and needs an explicit entry. `b=12, c=-1, d=1.0` is the shape vanilla uses for every make-avail unlock. See `docs/DLC-viking-sagas.md`.

6. **Empty research_locations crashes silently.** Always provide at least one `ResearchLocation(location_id=-1, research_time=0)` for auto-fire techs.

7. **Hero one-at-a-time is attributes 126/127, not `hero_mode`.** `hero_mode=1` only grants hero status (gold border, regen, conversion immunity). The cap is `EC_SET(unit, c=126, d=1)` + `EC_ADD(unit, c=127, d=4)` in the hero's make-avail tech — 127 flag `4` = limited but retrainable after death, `2` = never retrainable. See `llm/advanced_techniques.md`'s "Hero Units (One-at-a-Time)" (confirmed in-game 2026-08-26).

8. **String IDs must be EXISTING vanilla ids — brand-new ids are silently ignored, no matter the range.** Allocate one id per unit/tech from `civ_appender.CAMPAIGN_STRING_POOL`; every other field is a fixed offset from it: `+1000`=creation/description, `+100000`=help (tech research-button tooltips only), `+150000`=tech_tree (techs only). A UNIT's Castle train-button hover tooltip needs a separate `+21000` write with NO corresponding DAT field at all — `language_dll_help`/`+100000` does not drive it. See `llm/advanced_techniques.md`'s "Language String Pitfalls" and [[project_string_id_engine_limit]] in memory for the full story.

    **Named keys work too.** The modded-strings file also overrides the game's named keys: the loading-screen tips `IDS_CIVTIPS_<civ slot>_<0-3>` (four per civ, Britons = 1) are written per custom civ by `build_all.civ_tip_lines` in all three routes, writing only the custom civs' four (confirmed in game 2026-10-26, vanilla civs kept their own). Any line-level parser of the strings file must accept `IDS_...` ids — `sanitize_kv_strings` once knew only digits and would glue a tip onto the entry before it.

    **Castle/Imperial UT stubs are the exception to `+100000`.** `_append_unique_tech_stubs` sets `lang_help = name_sid + 21000`, not `+100000`. So a UT's four live slots are `name_sid` (name), `+1000` (research-button LABEL — keep it short), `+21000` (hover tooltip), `+150000` (F2 viewer). Two traps: `civ_result["castle_ut_desc_sid"]` **is** `name_sid+1000`, so writing tooltip text there collides with the button label (fixed 2026-09-03 in wizard_build/app); and `civ_result["castle_ut_help_sid"]` — a 60000s `UT_HELP_POOL_OFFSET` id — is **not** what `language_dll_help` points at, so writing it does nothing. `build_all.py` still writes it, deliberately, as an inert leftover.

9. **`tech.civ` gating is invisible to the tech-tree effect.** A tech whose `civ` is a real civ index (not `-1`) fires only for that civ — no type=8 unlock and no absence from the type=102 disable list will make it run for anyone else. This is why the regional *second* unique units (Bolas Rider, Xianbei Raider, Grenadier, Jian Swordsman, Temple Guard, Ibirapema, War Chariot, Mounted Trebuchet, Shrivamsha, Warrior Priest, Thirisadai, Legionary, Savar) appear enabled in the tech tree but can't be trained. The fix is `_allocate_tech(dat, tid, civ_index, seen)`, which deepcopies the tech + its effect and follows the `required_techs` chain; global (`civ=-1`) prerequisites are left alone. Since 2.8.0 the player picks these units in the tech tree; `get_civ_bonuses` derives the `_UNLOCK_UNIT_BONUSES` entry (405-417) that builds each one, and `retired_cards.py` moves the old cards into the tree. Primary UUs go through the KM UU path instead and are already handled.

    **`_allocate_tech` only fixes the chain UPWARD. Anything downstream still names the original.** The copy lands at a new tech id, so a tech that listed the original as a prerequisite is unaffected and stays unsatisfiable. `_add_alt_prereq(dat, original_tid, new_tid)` is the other half: it writes the copy into a spare `required_techs` slot on every tech that named the original, leaving `required_tech_count` alone so the copy reads as one more way to satisfy the same requirement (other civs can't research a civ-gated copy, so they are unaffected). Three bonuses need it and were silently broken without it: 282 Winged Hussar and 360 Heavy Cav Archer go through the `_ALT_PREREQ_BONUSES` table; 105 "eco upgrades one age earlier" has its own path in `_apply_early_eco_shims`.

10. **A type=8 opt-in tech that is never type=102-disabled leaks to the AI.** ~32 make-avail techs (Settlement 1353, Eagle Warrior 433, camels 235, Dromon, …) are `civ=-1`, gated only on an age, and appear in **no** vanilla civ's type=102 list — the engine keeps them locked until a civ opts in with type=8. Humans never see a button because the per-civ CivTechTrees JSON has no node, but **the AI does not build from that JSON**, so a civ that neither unlocked nor disabled the tech gets the unit anyway (the AI building Settlements beside Mills). `_lock_unclaimed_optin_techs` writes the explicit type=102, and has two constraints: it must run **after** `_apply_bonuses`, so the opt-ins bonuses add (type=8) are already visible and exempt; and it must key on stable tech properties (referenced by a type=8 anywhere + `civ == -1`), never the observed type=102 pool, or one civ's disables contaminate the next when `build_all` reuses a DatFile. Exempt the starting scout's make-avail tech.

    **A type=102 does not undo a type=8.** With a type=8 unlock earlier in the TT effect and a type=102 for the same tech later, the tech stays **available** — the shared Elite Battle Elephant upgrade kept its page-1 button over the Elite Steppe Lancer (confirmed in-game 2026-09-26). To switch off a tech the tree unlocked, **remove its type=8**; see the private-copy step in `_resolve_button_collisions`.

11. **Read source civs as shipped: `_original_civ(dat, i)`, never `dat.civs[i]`.** A multi-civ build applies every civ to one DAT, and a later civ reads other slots as *sources* — the Britons as its template, a vanilla civ for its architecture, castle, wonder and monk skin. After an earlier civ replaced slot i, `dat.civs[i]` is that custom civ: a plain civ built after a Britons-slot civ with card 330 got its big farms; "Western European" copied whatever civ took the Britons slot (150 building units); Unhinged's later civs copied Stormriders' castle instead of the Franks'. Overwriting rebinds the slot, so `apply_civ` keeps the original in `_original_civs(dat)`, and **any edit that must reach every civ** (a custom UU appended to all civs, the Imperial Scorpion / Royal Elephant / Royal Lancer slots) iterates `_every_civ(dat)` so the kept originals stay in line. Tech-tree scans that only read keep using `dat.civs`. `tests/test_civ_build_order.py` pins "a civ built after others = the civ built alone" (fixed 2026-10-15). This also covers the older case of replacing Byzantines while choosing Mediterranean.

12. **Monk skin is a separate axis from architecture, and needs all SIX fields.** It cuts across architecture sets, so a civ can share one without the other. Exactly three units carry it — `_MONK_SKIN_UNITS = (125, 134, 286)`; 125 is the Monk, **286 the Monk carrying a relic**, and **134 (`MONKX_D`) the corpse both leave behind** — 134 is class 11, shared with projectiles, so it can't be swept in by class and needs `_ARCH_EXTRA_UNITS` (an earlier version of this note called 134 the relic carrier; corrected 2026-10-24 from the DAT). A scenario Monk has the same trio: Priest 1023 → relic 1025, Pagan Priest 1940 → 1941. The six fields: `standing_graphic`, `dying_graphic`, `icon_id`, `dead_fish.walking_graphic`, `type_50.attack_graphic`, `bird.tasks[*].proceeding_graphic_id`. Copying a subset gives a chimera, because `_copy_architecture` runs first and has already written the *walking* graphic. **Never copy the sounds** — they vary too, but belong to the voice axis `assign_all_languages` owns. A civ with no explicit skin runs the same path against its architecture's civ.

13. **`civ.icon_set` is the DE architecture index, and `civ.resources[263]` is the starting scout.** Most buildings share one `standing_graphic` across every civ (Town Center 109, Barracks 12, House 70 are all identical) — the engine picks the art from `icon_set`, so copying graphics without it does nothing. Values match the wizard's architecture ids: 1=Central European, 2=Western European, 5=Mesoamerican, 6=Mediterranean, 12=South American. Scout values: 448 Scout Cavalry, 751 Eagle Scout, 1755 Camel Scout, 2550 Champi Runner; the unit need not be trainable by the civ (Incas start with a Champi Runner while training the Militia line).

14. **A unit has exactly 3 cost slots, and `train_time` is per train location.** `creatable.resource_costs` is a fixed 3-tuple, and most trainable units spend one slot on population (type 4, flag 0) — so a unit can charge **at most two spendable resources**. Merging a new resource into a unit that already costs two silently does nothing; treat the cost as a complete replacement, preserve non-spendable slots (type 4, and the rarer 214/215/501/514), and warn when the request needs more slots than exist. **An EC_SET on a cost attribute (103-106) only writes a slot that already holds that resource — it never retypes one.** Hussite Reforms works because the Monk ships `(gold 100, food 0, pop 1)`; a Knight zeroed then set to wood + stone came out free (confirmed in-game 2026-10-26). So the build readies slots (`cost_slots` in `_custom_bonus_resolver`): from the start it writes the new cost into the unit, mid-game it retypes an empty/0 slot, and a unit with no room is skipped with a warning. Separately, `train_time` lives on each `TrainLocation`, not on the unit, so a UU reachable from the Castle *and* an Anarchy Barracks slot *and* a Krepost has three independent copies — write all of them (issues #29/#35, both confirmed against a reporter's civ 2026-09-02).

15. **Disabling a tech-tree node needs the right one of three mechanisms, and the engine allows far more than vanilla does.** Never build the disable list from "techs some vanilla civ already switches off" — that blind spot silently ignored unticking Monks, Fish Traps, mining and fishing techs. `type=102` takes **any** tech id (`_lock_unclaimed_optin_techs` depends on that). Pick by what the DAT gives you:
    - **has a make-avail tech** (Monk 157, Fish Trap 357) → `type=102` it, but only when *every* unit that tech enables is also unticked, or a shared tech takes a kept unit down with it.
    - **no make-avail tech and ships enabled** (Militia 74, House 70, Fishing Ship 13) → nothing to disable; clear the civ's own `unit.enabled`.
    - **not an editor node at all** (Fish Trap 199 — no node in any shipped layout) → absence from the tree carries no intent, so it must NOT be swept; sweeping it removes Fish Traps from all 53 civs that have one. Needs an editor node before it can be disabled.

    The candidate universe is `_editor_nodes()` (parsed from `FULL.json`), because those are exactly the ids whose absence means "the user turned this off". `_PROTECTED_TECHS` (101/102/103 age advances), `_PROTECTED_BUILDINGS` (109 Town Center) and `_PROTECTED_UNITS` (83 Villager) are never disabled — the editor offers them but no playable civ wants them gone. Houses deliberately ARE removable (the Huns bonus is exactly that). Watch the ~189 effect-command cap: the sweep emits a command per unticked node, and `apply_civ` now surfaces the soft-limit warning to the user rather than only the console.

16. **The AI's per-civ logic is keyed on the slot, not the civ.** The Default AI is Promi's (`drs/gamedata_x2/PromiDE.per2` → `ai/Promisory/*`), and its civ-specific code sits in `#load-if-defined <data_name>` blocks (`BRITON-CIV`, `KHITANS-CIV`). A custom civ inherits its slot's blocks and no others: a civ with Pastures outside the Khitans' slot never built them. The fix is to patch the scripts per slot (`civ_overrides.patch_ai_pastures`) and ship them in the **UI mod** (`build_all.ai_script_files`, all three routes). Confirmed in game 2026-12-04. Grep the `.per2` files too when you look for what loads a script. See `llm/ai_scripts.md`.

### Key Files
The full list is in `docs/ARCHITECTURE.md`. The ones most changes touch:
- `civ_appender.py` — main dat-writing logic; bonus handlers, TT effect building, tech allocation
- `civ_overrides.py` — `apply_civ_with_overrides` (the step every build route shares) and the player's edits: stats, looks, ages, names, hero
- `added_lines.py` — "+ Add Unit" lines; `custom_bonus.py` — custom bonus cards; `retired_cards.py` — old cards moved into the tree
- `civ_schema.py` — the saved civ format; a new field goes in both `from_draft` and `to_draft`
- `app.py` — every page and API route; `static/js/builder.js` (wizard), `static/aoe2techtree/js/main.js` (tree) and `inspector.js` (its side panel)
- `bonus_catalog.py` — bonus ID → EC list definitions
- `bonus_catalog_raw.json` — raw bonus data sourced from KM
- `CivTechTrees/` — per-civ F2 tech tree JSON; **not in this repo**, read from the player's game folder beside the DAT (`dat_reader.find_civtechtrees`). The editor's own layouts are `static/aoe2techtree/data/trees/`
- `llm/` — deep modding reference (read for details beyond this summary)
- `llm/modding-notes.md` — extended reference from the companion custom mod project (new unit creation, hotkeys, debugging patterns, civ slot table)
