# AI Scripts

How the game's AI decides what to build, and how a custom civ inherits (or misses) per-civ AI logic. The facts below were confirmed in game on 2026-12-04 (qa_35, using chat diagnostics) unless marked otherwise.

## Which script runs

- **The Default AI is Promi's.** `drs/gamedata_x2/PromiDE.per2` loads `ai/Promisory/*`: `customConstants.per`, `buildings.per`, `researches.per` and the rest.
- Two other scripts in the install also mention civ-specific things, but they are **not** what a Default AI player runs:
  - the elite "petersen" scripts (`randomgame.per2` → `elite petersen constants.per2`);
  - `ai/AI (HD version).per`.
- Patching only those two did nothing in game. When looking for what loads a file, **grep the `.per2` files too**. An earlier search missed Promi because it read only `.per`.

## Per-civ logic is compile-time, keyed on the slot

- Civ-specific AI code is wrapped in `#load-if-defined <SYMBOL>`. Blocks can nest, and `#else` is allowed.
- The symbol is the slot's `data_name` from civilizations.json: `BRITON-CIV` for slot 1, `KHITANS-CIV` for slot 53.
- A custom civ therefore **inherits every block of the slot it replaces and none of any other**. Two consequences:
  - a custom civ over the Khitans runs the Khitans' Pasture logic, even when it has Farms;
  - a custom civ with Pastures in any other slot never runs that logic.
- AI facts like `can-build` and `can-research` see our tech-tree effect, so `(can-build 1889)` was true for a Britons-slot civ with Pastures.
- **The AI does not read the per-civ CivTechTrees JSON.** It acts on what the DAT makes available. See CLAUDE.md quirk 10, opt-in leaks.

## Shipping patched AI files

- A mod can override the game's AI files **from the UI mod**, at `resources/_common/ai/...` and `resources/_common/drs/gamedata_x2/...`.
  - Confirmed: the chat diagnostic reported "EF1 patched script loaded: Promi via the UI mod".
  - Untested: whether a data-mod copy also works. In that test the UI mod sat above the data mod in priority.
- `build_all.ai_script_files(dat_path, civs_overrides)` reads the player's own copies of the scripts (see [[feedback_read_player_files]]), patches them, and returns a `{zip path: bytes}` dict. All three build routes merge it into the UI zip:
  - `build_all`;
  - `wizard_build`;
  - `app._run_build_job`.
- A script is shipped only when the patch changes it. A mod with no affected civ ships no AI files.

## Pastures: the worked example

The bug report was "the AI can't build Pastures unless it replaces the Khitans". Two things caused it:

1. **Promi's constants:**
   - `customConstants.per` points `farm` and the Mill techs (`ri-horse-collar` etc.) at 1889 and 1014/1013/1012 only inside `#load-if-defined KHITANS-CIV`.
   - The elite and HD scripts do the same with a `pasture farm` alias.
2. **Promi's rules:** `buildings.per` and `researches.per` have Khitans-only rule blocks for building Pastures and their upgrades.

`civ_overrides.patch_ai_pastures(text, civ_list, civs_overrides)` patches the five files in `civ_overrides.AI_SCRIPTS`:

- **Constant blocks:**
  - the Khitans' farm lines move into one block per Pasture slot;
  - the ids are the civ's own clones of 1014/1013/1012 from bonus 356, read from `tech_remaps`;
  - a custom civ over the Khitans with Farms is excluded.
- **The not-defined `pasture farm` fallback** becomes a nested exclusion over every Pasture slot.
- **Rule blocks:** each Khitans block is repeated once per Pasture slot symbol.
- **Vanilla layout:** returns None, so nothing ships.

Tests: `tests/test_pastures_tree.py`. QA build: `scripts/build_qa_mod_35.py`.

## Diagnosing "the AI doesn't do X for a custom civ"

1. Grep `ai/Promisory` (and the `.per2` files) for `#load-if-defined <CIV>-CIV` and `civ-selected` around X.
2. Patch per slot in `civ_overrides`, and ship the files from the UI mod via `ai_script_files`.
3. Verify with chat diagnostics. `scripts/build_qa_mod_35.py --chat` appends rules like these:
   ```
   (defrule (game-time > 20) => (chat-to-all "EF1 patched script loaded") (disable-self))
   (defrule (game-time > 24) => (up-chat-data-to-all "farm const = %d" c: farm) (disable-self))
   (defrule (game-time > 26) (can-build 1889) => (chat-to-all "can build Pasture") (disable-self))
   ```
   Tag each copy with which file and which mod it came from. That shows in one game:
   - whether the file is read at all;
   - which slot symbol is defined;
   - what the constants resolved to;
   - what the AI thinks it can build.

## Related

- Custom UUs and the AI: the AI reads `civilizations.json` (`my-unique-research` = the Imperial UT) and `unitlines.json`. A patched `unitlines.json` lets the AI train custom UUs (confirmed in game; shipped in 2.6.2).
- Opt-in leaks to the AI: CLAUDE.md quirk 10 (`_lock_unclaimed_optin_techs`).
