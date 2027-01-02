# How Empire Forge fits together

A map of the code: how a civ becomes a mod, and which file to open. For how the *game* behaves, read [llm/](../llm/README.md). To set up and run it, read [CONTRIBUTING.md](../CONTRIBUTING.md).

## The short version

Empire Forge is a local Flask app. The browser holds a civ as a JSON *draft*. To build, Python loads the player's own `empires2_x2_p1.dat` (the "DAT": every unit, tech and effect in the game), overwrites one of the game's civs with the custom one, and zips the result.

```
wizard draft / saved .civbuilder.json / KrakenMeister JSON
        │   civ_schema (clean it)
        ▼
civ_overrides.apply_civ_with_overrides      ← once per civ, on one shared DAT
        ├─ retired_cards.retire_cards           old cards → their new home
        ├─ civ_appender.apply_civ               tree, bonuses, unique units and techs
        └─ stats, looks, ages, names, hero …    the player's edits on top
        │
        ▼
a zip holding two mods
        ├─ -data   DAT, CivTechTrees, civilizations.json   (how it plays)
        └─ -ui     strings, emblems, icons, voices, AI     (what it says and shows)
```

Both mods must be active. If the names are wrong but the civ plays correctly, the UI mod is off or low in the mod priority list.

## Three build routes

Three functions turn civs into a zip:

| Route | Used by |
|---|---|
| `app._run_build_job` | The **Build Mod** page: one or more saved civs. The one players use most. |
| `wizard_build.build_wizard_mod` | One civ from a wizard draft. No page calls it now (the wizard saves the civ, and Build Mod builds it); `/builder/build` and the tests do |
| `build_all.build_mod` | The command line and the QA scripts |

**They share the DAT work, but each writes its own strings.** `apply_civ_with_overrides` is common to all three, so a gameplay change made there reaches every route. Text shown in the game (civ description, unique tech names, tooltips) is written by each route separately: put the logic in a shared helper in `build_all.py` and call it from all three. `tests/test_ut_description_routes.py` builds through every route. Merging them is planned in [PLAN-refactor-build-pipeline.md](PLAN-refactor-build-pipeline.md).

## The shapes a civ takes

| Shape | Where | Looks like |
|---|---|---|
| **Draft** | The browser's `localStorage`, and what the build reads for edits | `tree: {units, buildings, techs}`, `bonuses: [{id, multiplier}]` |
| **Saved file** (`empireforge_v2`) | `.civbuilder.json` | The draft without its browser-only keys |
| **KM format** | KrakenMeister files, and what `_draft_to_civ_def` makes | `tree: [units, buildings, techs]`, `bonuses: [civ, uu, castle, imperial, team]` |

`civ_schema.from_draft` and `to_draft` convert between the first two, and drop or clamp anything invalid. A new field must be in both, or it is lost on save.

`apply_civ` can receive a tree or bonus list in either form. Never index `civ_def["tree"]` or `civ_def["bonuses"]` directly: use the accessors in `civ_appender` (`_tree_unit_ids`, `get_civ_bonuses`, `get_team_bonuses`, `get_ut_entries`, `get_km_uu_index`). `tests/test_no_direct_civdef_reads.py` enforces it.

## Python files

**Building**

| File | What it does |
|---|---|
| `civ_appender.py` | The core. `apply_civ` writes a civ into the DAT: architecture, tech tree effect, bonuses, unique units and techs, button layout |
| `civ_overrides.py` | `apply_civ_with_overrides`, and everything the player edits: stats, costs, looks, names, "Available from", the hero, building upgrades |
| `added_lines.py` | "+ Add Unit": new units, new lines, upgrades past a game unit |
| `custom_bonus.py` | Custom bonus cards: targets, effects, conditions, auras, on-hit effects, card text, the saved library |
| `retired_cards.py` | Moves old bonus cards to their home in the tech tree |
| `km_custom_uu.py` | KrakenMeister's invented unique units |
| `build_civ.py` | Civ slots, emblems, and the in-game (F2) tech tree JSON. Also a one-civ command line |
| `build_all.py`, `wizard_build.py` | Build routes, zip packaging, shared string helpers |
| `build_report.py` | The build report in each zip and on the results page, and the `saved_with` stamp in saved civs. Everything in it goes through `scrub`, which removes folders |

**Data**

| File | What it does |
|---|---|
| `bonus_catalog.py`, `bonus_catalog_raw.json` | Which game techs and effects each bonus card runs. `generate_ec_list.py` made the raw file's `ec_list` section |
| `bonus_names.py`, `bonus_names.json`, `team_bonus_names.json` | Card text |
| `civ_schema.py` | The saved format, and cleaning of every field |
| `heroes.py`, `unit_library.py` | The hero list, and the player's saved units |

**Reading the game**

| File | What it does |
|---|---|
| `dat_reader.py` | Finds the game and loads the DAT and its strings |
| `dat_lazy.py` | Loads a civ's units only when touched. Looping over every civ's units undoes that, and makes builds many seconds slower |
| `game_art.py`, `game_sprites.py` | Icons and unit previews |
| `voice_source.py`, `voice_wwise_map.json` | Unit voices |

**The app**

| File | What it does |
|---|---|
| `app.py` | Every page and API route, the Build Mod job, caches, the changelog |
| `fu_stats.py` | Fully upgraded stats, by simulating a finished build |
| `civ_summary.py` | The View Civ page and its text copies |
| `update_check.py`, `version.py` | Update prompt, version number |
| `diagnose_civ.py` | Command line: applies a civ and reports what it made |

## Front end

Plain JavaScript and Jinja templates, with no build step.

| File | What it does |
|---|---|
| `templates/builder_wizard.html`, `static/js/builder.js` | The wizard: steps, draft, catalogs, saving |
| `static/aoe2techtree/js/main.js` | The tech tree grid, adapted from Siege Engineers' project |
| `static/aoe2techtree/js/inspector.js` | The side panel that edits a unit, building or tech |
| `static/aoe2techtree/data/trees/` | Tree layouts. `FULL.json` lists every node the editor has |
| `static/js/custom_bonuses.js` | The custom bonus editor, on its own page and in the wizard |

## Where to make a change

| To… | Start in |
|---|---|
| Fix a bonus card that does the wrong thing | `bonus_catalog.py`, then `_apply_bonuses` in `civ_appender.py` |
| Add an effect to custom bonuses | `ATTRS` in `custom_bonus.py`; the editor reads its options from there |
| Add a field to the unit panel | `_UNIT_EDIT_FIELDS` in `civ_schema.py`, a writer in `civ_overrides.py`, the box in `inspector.js` |
| Change what a tech tree node does | `civ_appender.py` for the DAT, `build_civ.py` for the F2 tree, `main.js` for the editor. All three must agree |
| Change text shown in the game | A shared helper in `build_all.py`, called from all three routes |
| Add something the player saves | `from_draft` **and** `to_draft` in `civ_schema.py` |
| Change how the AI plays a civ | `civ_overrides.patch_ai_pastures` is the example; read [llm/ai_scripts.md](../llm/ai_scripts.md) |

## Limits to know before you start

- **About 189 commands per effect.** One more and the game crashes at startup. Custom cards and unique techs are split automatically; the tech tree and team bonus effects can't be.
- **New string ids are ignored by the game.** Names and descriptions must reuse ids from `CAMPAIGN_STRING_POOL`.
- **One DAT, many civs.** A mod's civs are applied to the same DAT one after another, so slot 1 may already be someone's custom civ. Read the game's version with `_original_civ(dat, i)`.
- **On-hit effects share one switch per unit** (Combat Ability bit 128). If a unit has poison from one card and a slow from a later unique tech, both start with the first. The build warns about it.

The full list, with the reasons, is in [CLAUDE.md](../CLAUDE.md) and [llm/known_limitations.md](../llm/known_limitations.md).

## Other documents

| Document | Status |
|---|---|
| [EXTENDING.md](EXTENDING.md) | Current: adding your own changes to a finished mod |
| [PLAN-refactor-build-pipeline.md](PLAN-refactor-build-pipeline.md) | Open plan: one build route, a bonus-handler registry |
| [PLAN-canonical-schema.md](PLAN-canonical-schema.md) | Open plan: one civ shape everywhere |
| [AUDIT-bonus-catalog-mismaps.md](AUDIT-bonus-catalog-mismaps.md) | Finished. Kept as the reason many cards are mapped as they are |
| [DLC-viking-sagas.md](DLC-viking-sagas.md) | Finished. A model for checking the next DLC |
| [archive/](archive/) | Old plans and mockups, superseded. Don't build from these |
