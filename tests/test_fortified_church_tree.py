#!/usr/bin/env python3
"""The Fortified Church in the tech tree (#171): the Monastery's variant there,
as the Armenians and Georgians have it.  A tree holding it builds card 316
(get_civ_bonuses), which upgrades the Monastery into it and gives it its tower
upgrades; the Monastery stays enabled under it, and card 316 moves into the
tree (retired_cards), as card 356 did for the Pasture.  DAT-gated past the
first section.

    venv/bin/python tests/test_fortified_church_tree.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from civ_appender import UNSUPPORTED_UNIQUE_BUILDINGS, get_civ_bonuses    # noqa: E402
from civ_schema import FORMAT_KEY, to_draft                               # noqa: E402
from retired_cards import TREE_VERSION, retire_cards                      # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


CHURCH, MONASTERY, MONK = 1806, 104, 125

print("=== the saved civ ===")
check("the Fortified Church is a building the tree can grant", CHURCH not in UNSUPPORTED_UNIQUE_BUILDINGS)
check("a tree with the church builds card 316",
      [316, 1] in get_civ_bonuses({"tree": {"units": [83, MONK], "buildings": [CHURCH], "techs": []}}))
check("...a tree with a Monastery doesn't",
      not any(e[0] == 316 for e in get_civ_bonuses({"tree": {"units": [83], "buildings": [MONASTERY], "techs": []}})))
civ = {"bonuses": [{"id": 316, "multiplier": 1}, {"id": 1, "multiplier": 1}], "tree_version": TREE_VERSION,
       "tree": {"units": [83, MONK], "buildings": [68, MONASTERY], "techs": [46]}}
notes = retire_cards(civ)
check("card 316 moves into the tree", [e["id"] for e in civ["bonuses"]] == [1] and notes, (civ["bonuses"], notes))
check("...the church in the Monastery's place, the Monk and techs kept",
      sorted(civ["tree"]["buildings"]) == [68, CHURCH] and civ["tree"]["units"] == [83, MONK]
      and civ["tree"]["techs"] == [46], civ["tree"])
check("...and it still builds the church", [316, 1] in get_civ_bonuses(civ))

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from build_civ import _patch_per_civ_techtree               # noqa: E402
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
check("the template civ has a Monastery and Monks", MONASTERY in buildings and MONK in units)


def build(slot, blds, **extra):
    draft = to_draft({**extra, 
        "format": FORMAT_KEY, "alias": "Churchmen", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
        "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
        "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
        "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
        "tree": {"units": units, "buildings": blds, "techs": techs}})
    dat = load_dat(str(dat_path))
    civ_def = _draft_to_civ_def(draft)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        r, _ = apply_civ_with_overrides(dat, civ_def, slot, draft)
    return dat, civ_def, r, out.getvalue()


def f2(dat, civ_def, r, slot, name):
    with contextlib.redirect_stdout(io.StringIO()):
        data = json.loads(_patch_per_civ_techtree(Path(dat_path).parent / "CivTechTrees" / name, civ_def, dat, slot, r))
    blds = {n["Node ID"]: n["Node Status"] for n in data["civ_techs_buildings"] if n.get("Use Type") == "Building"}
    home = {n["Node ID"]: n["Building ID"] for n in data["civ_techs_units"]}
    return blds, home


SLOT = 1
dat, civ_def, r, log = build(SLOT, [b for b in buildings if b != MONASTERY] + [CHURCH])
print("\n=== the build ===")
own = [t for t in dat.techs if t.civ == SLOT and 0 <= t.effect_id < len(dat.effects)]
check("a tech of this civ's upgrades the Monastery into the church",
      any(c.type == 3 and c.a == MONASTERY and c.b == CHURCH for t in own for c in dat.effects[t.effect_id].effect_commands))
tt = dat.effects[dat.civs[SLOT].tech_tree_id].effect_commands
off = {int(c.d) for c in tt if c.type == 102}
# The Monastery ships disabled; tech 210 "Church (make avail)" switches it on
# in the Castle Age, and the church is an upgrade of it, so 210 must stay.
check("the Monastery stays: its make-avail tech (210) and the Monk's (157) not disabled, not hidden",
      210 not in off and 157 not in off and not any(c.type == 2 and c.a == MONASTERY and c.b == 0 for c in tt),
      (210 in off, 157 in off))
check("not dropped as a building the builder can't grant", "Dropped" not in log)
check("the church's arrow upgrades re-pointed at this civ's trigger", "Bonus 316:" in log and "WARNING: bonus 316" not in log)

print("\n=== the F2 tree ===")
blds, home = f2(dat, civ_def, r, SLOT, "BRITONS.json")
check("the church on, no Monastery node", blds.get(CHURCH) == "ResearchedCompleted" and MONASTERY not in blds,
      (blds.get(CHURCH), blds.get(MONASTERY)))
check("the Monk and Devotion under the church", home.get(MONK) == CHURCH and home.get(46) == CHURCH,
      (home.get(MONK), home.get(46)))

print("\n=== a line added at the Monastery (#186) ===")
# It trains in the church (civ_schema.TRAINS_AS); its F2 node hung off the
# Monastery the tree doesn't draw, so F2 showed it nowhere (qa_36).
KNIGHT = 38
dat3, civ_def3, r3, _ = build(SLOT, [b for b in buildings if b != MONASTERY] + [CHURCH],
                              added_lines=[{"id": 1, "building": MONASTERY, "base": KNIGHT,
                                            "tiers": [{"age": 3, "name": "Templar"}]}])
templar = ((r3.get("added_lines") or [{}])[0].get("units") or [None])[0]
blds, home = f2(dat3, civ_def3, r3, SLOT, "BRITONS.json")
check("the Templar shows under the church in F2", templar is not None and home.get(templar) == CHURCH,
      (templar, home.get(templar)))

print("\n=== a Monastery civ in the Armenians' slot ===")
arm = next(i for i, c in enumerate(dat.civs) if c.name == "Armenians")
dat2, civ_def2, r2, _ = build(arm, buildings)
blds, home = f2(dat2, civ_def2, r2, arm, "ARMENIANS.json")
check("their file's church gives way to a Monastery, with the Monk and techs",
      blds.get(MONASTERY) == "ResearchedCompleted" and CHURCH not in blds
      and home.get(MONK) == MONASTERY and home.get(46) == MONASTERY, (blds.get(MONASTERY), blds.get(CHURCH), home.get(MONK)))
tt2 = dat2.effects[dat2.civs[arm].tech_tree_id].effect_commands
mine2 = [t for t in dat2.techs if t.civ == arm and 0 <= t.effect_id < len(dat2.effects)]
check("...and no church in the build", not any(c.type == 3 and c.a == MONASTERY and c.b == CHURCH
                                              for t in mine2 for c in dat2.effects[t.effect_id].effect_commands))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
