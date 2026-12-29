# Tests

```
./tests/run_all.sh --quick                  # data checks, one build, and any test files you changed
./tests/run_all.sh test_added_lines.py      # just the files named
./tests/run_all.sh -j 2                     # everything, two at a time (the default is six)
```

Plain scripts, with no pytest and no `node_modules`. The Python side needs the
project venv (for `genieutils`), which the runner picks up by itself; three
tests of the editor's JavaScript need Node. `SKIP_SMOKE=1` leaves out the tests
that build a civ, and `ROUNDTRIP=1` adds the build-route comparison.

**Most tests need the game.** They read the player's own files, found as the app
finds them, or set with `EMPIREFORGE_DAT`. Without a game they skip.

| Result | Means |
|---|---|
| `PASS` | Every check ran and passed |
| `SKIP` | Nothing failed, but the test printed a `  skip  <reason>` line: some or all of its checks didn't run |
| `FAIL` | A check failed; its output follows |

## Adding a test

1. Write `tests/test_<name>.py`: a script that prints a line per check and exits 1 if any failed. Copy a short one, such as `test_builder_unit.py`.
2. Add it to `TESTS` in `run_tests.py`, as `data` (seconds, builds nothing) or `build`. A file that isn't listed never runs.
3. If it can't run without something, print `  skip  <reason>` rather than failing.
4. For a bug fix, check that the test fails on the old code.

### The civs tests build

`civ_fixtures.py` hands them out from `fixtures/`:

- **`base_tree()`**: a plain tech tree, for a test that builds its own small draft. It holds every node more than half the game's civs have. A test that needs something rarer names it: `base_tree(PALADIN)`.
- **`showcase()`**: three whole civs using the newer features together: *Fenwardens* (poison, Settlement, Pastures), *Hearthguard* (a new unit line, auras, Folwark) and *Tidecallers* (Harbor, Krepost, two unique units, a hero). `test_showcase_civs.py` builds them into one mod. They are ordinary saved civs, so they open in the app too.
- **`km_civ()`**: a civ in KrakenMeister's list format.

Don't read `my_civs/` or `ignore/` in a new test. Both are gitignored, so the
test would only check anything on one computer. (Two older tests use extra game
files kept in `ignore/`, and skip without them.)

### Before a release only: Windows-style file encoding

```
LC_ALL=C LANG=C PYTHONUTF8=0 PYTHONIOENCODING=utf-8 ./tests/run_all.sh
```

Every test runs on a Mac, where Python reads text files as UTF-8 by default;
the Windows exe reads them as cp1252. That gap shipped a broken civ-bonus
screen in v2.5.0 (one non-ASCII name). This pass makes the default ASCII for
files (stricter than cp1252, so it catches every case) while keeping the console
UTF-8 as a Windows console is. `test_explicit_encoding.py` lints for the cause
on every run; this pass catches anything the lint can't see.

### Before a release only: the previous game version

```
EMPIREFORGE_DAT="$PWD/ignore/6-6-26/empires2_x2_p1.dat" ./tests/run_all.sh
```

A second pass against the DAT from before the latest DLC. It guards the code
that only offers what the player's own game has (a player who hasn't updated
must not see the new civs' cards, and builds must not name effect ids their
DAT lacks). Players on an old patch are rare once Steam has updated everyone,
so this is **not needed for everyday changes — run it before tagging a
release.** When the next DLC lands, swap `ignore/6-6-26/` for the current
(Viking Sagas) DAT: right after a patch is when this pass matters most.

## Why these exist

The expensive way to find a bug in this project is to package a mod, move it to
a Windows box, launch AoE2, start a game and look. These cover the parts that
can be checked without any of that — the tech tree the wizard *draws* and the
tech tree the game *ships*, both of which are pure data transforms.

They earn their keep by sweeping **every civ against every option combination**.
Almost every bug they have caught was a single civ out of 54 behaving unlike the
other 53, which is exactly what spot-checking misses:

- `POLES` ships no Mill column in either data set — the Folwark replaced it — so
  switching a Poles-slot civ back to the standard camps dropped Horse Collar,
  Heavy Plow and Crop Rotation on the floor.
- `BURGUNDIANS` put their fishing techs in a column of their own, shifting the
  whole Dock one column right, so the Cannon Galleon wraps to column 1 instead
  of sitting in column 6 like everyone else.
- `DRAVIDIANS` park the Thirisadai in the cell the siege-ship variant wants.
- Folding a regional column back rebuilt the camps from an empty source, blanking
  their techs on every layout that was already using the standard camps.

The other cheap-to-check surface is the **civ_def format split**. Two shapes of
civ_def reach `apply_civ` — the wizard's dicts and the older KM lists — and the
accessors in `civ_appender` are the entire compatibility layer between them. A
reader written against one shape works fine until someone builds from the other,
which is a release boundary, not a code path you stumble into locally.

## Three of them in detail

Every test file opens with a comment saying what it covers. These three are the
ones whose design needs more room.

**`test_editor_layout.js`** — loads `static/aoe2techtree/js/main.js` into Node
with the browser globals stubbed, then calls its transforms directly.

- `_applyBuildingVariantLayout`: Settlement / Folwark / Mule Cart against the
  standard Mill, Lumber Camp and Mining Camp. Folwark + Mule Cart may be active
  together (they replace different camps); the Settlement takes all three and so
  evicts both. Sweeps 54 layouts x 5 combinations.
- `_applySiegeShipLayout`: the Dock's siege ship, which belongs to the wizard's
  picker rather than to the tree. Sweeps 54 layouts x 5 ship choices.
- Click semantics: eviction, coexistence, locked nodes, hint text.

The core invariant in both sweeps: **no node is lost, duplicated, or left
pointing at a column that disagrees about owning it**, and every item in
`units_techs` has exactly one grid cell.

**`test_civtechtrees.py`** — runs `build_civ._apply_regional_camp_swaps` over every
file in the game's `CivTechTrees/` folder x 5 combinations. Same invariant, plus: every
building that ends up owning a tech has to actually exist as a node in the file.

**`test_civ_def_formats.py`** — the format-agnostic accessors in `civ_appender`
(`_tree_unit_ids`, `get_civ_bonuses`, `get_team_bonuses`, `get_ut_entries`,
`get_km_uu_index`), over both civ_def shapes.

- Writes one civ twice, wizard and KM, and asserts all six accessors return the
  same thing. Anything that reads civ_def directly instead of through these will
  drift out from under this check, which is the point.
- Sweeps the saved civ files (`fixtures/`, `*.civbuilder.json`,
  `civbuilder_civs/`, and `my_civs/` where there is one) through every accessor,
  and asserts the corpus still contains both shapes — a fixture set that quietly
  becomes all-wizard stops testing the split.
- Malformed input degrades rather than crashes: absent / `null` / empty / wrongly
  typed `tree` and `bonuses`. These accessors sit on every read path and their
  input arrives from user uploads and hand edits.
- The derived "Unlock ..." cards (405-417) are recomputed from the tree on each
  read, never written back into civ_def — drop the unit and the card goes with
  it; a hand-ticked card survives and is not duplicated.

Both bugs it has caught so far were the same mistake at different sites:
`civ_def["tree"][0]` on a dict (`KeyError: 0`, shipped in v2.0.0-beta.1.3), and
`civ_def.get("bonuses", [])` returning `None` for a key present with a `null`
value, so the `len()` on the next line raised.

## Notes

- `test_civtechtrees.py` prints a `note` line for three known-dead entries in
  `_OPT_IN_UNIT_NODE_SOURCES` (1133, 1371, 1302). Those are reported rather than
  asserted — see the comment there for why they never resolve.
- Tech ids and unit ids share a namespace in these files (13 is Heavy Plow *and*
  Fishing Ship; 279 is Stone Shaft Mining *and* Scorpion), so anything matching
  on node id must also filter on `Use Type` / `use_type`. Both tests do.
