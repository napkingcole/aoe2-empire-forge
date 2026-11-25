#!/usr/bin/env python3
"""The Monk line (#139): upgrades after the Monk with their own look and holy
names, and conversion on the unit panel.

A Monk carrying a relic is another unit (the Monk with Relic, 286), named in
the DAT only as a number: the Monk's pick-up task (132, aimed at the relic)
holds it in work_value_1, and its drop-off task (136) holds the Monk.  A copy
of the Monk kept the game's pair, so an added Monk tier picked a relic up as a
plain Monk with Relic and dropped it as a plain Monk.  Each tier now gets its
own carrier, upgraded with it; a Monk skin dresses the tier, its carrier and
its own corpse.  DAT-gated past the first section.

    venv/bin/python tests/test_monk_line.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import added_lines as al                                     # noqa: E402
from civ_schema import FORMAT_KEY, norm_added_lines, norm_unit_edits, to_draft   # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


print("=== holy names ===")
check("an upgrade after the Monk: Enlightened, then Ascended", al.extension_names("Monk", 2)
      == ["Enlightened Monk", "Ascended Monk"], al.extension_names("Monk", 2))
check("a new line from the Monk starts at the Acolyte", al.default_names("Monk", 3)
      == ["Acolyte", "Monk", "Enlightened Monk"], al.default_names("Monk", 3))
check("other units keep their titles", al.extension_names("Halberdier", 1) == ["Elite Halberdier"]
      and al.default_names("Knight", 2) == ["Knight", "Elite Knight"])

print("\n=== the saved civ ===")
tiers = norm_added_lines([{"id": 1, "building": 104, "base": 125, "from": 125,
                           "tiers": [{"age": 4, "monk_skin": 7}]}])[0]["tiers"]
check("a tier keeps its Monk skin", tiers[0].get("monk_skin") == 7, tiers)
e = norm_unit_edits({"125": {"convert_resist": 500, "no_convert": True, "range": 11}})
check("conversion resistance (kept to 100 s) and can't be converted", e == {"125": {"convert_resist": 100,
                                                                                   "no_convert": True, "range": 11}}, e)

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from civ_appender import monk_skin_units                     # noqa: E402
from civ_overrides import apply_civ_with_overrides, relic_partner, unit_forms   # noqa: E402
from retired_cards import TREE_VERSION                        # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

MONK, CARRIER, CORPSE, MONASTERY, ELEPHANT = 125, 286, 134, 104, 239
dat = load_dat(str(dat_path))
U0 = dat.civs[1].units
print("\n=== the game's pairs ===")
pairs = {u: relic_partner(U0, u) for u in (MONK, 1811, 1023, 1940, 775)}
check("Monk 286, Warrior Priest 1831, Priest 1400, Pagan Priest 1941, Missionary 2557",
      pairs == {MONK: CARRIER, 1811: 1831, 1023: 1400, 1940: 1941, 775: 2557}, pairs)
check("a tree edit on the Monk reaches the Monk with Relic", CARRIER in unit_forms(dat, U0, MONK))

SLOT = 1
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = to_draft({
    "format": FORMAT_KEY, "alias": "Holy", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
    "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
    "tree": {"units": units + [MONK, ELEPHANT], "buildings": buildings + [MONASTERY], "techs": techs},
    "unit_edits": {str(MONK): {"hp": 40, "convert_resist": 3}, str(ELEPHANT): {"no_convert": True}},
    "added_lines": [{"id": 1, "building": MONASTERY, "base": MONK, "from": MONK,
                     "tiers": [{"age": 4, "monk_skin": 7, "edits": {"hp": 50}}, {"age": 4}]}],
})
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
U = dat.civs[SLOT].units
line = (r.get("added_lines") or [None])[0]

print("\n=== the unit panel ===")
check("Monk: 40 HP, and its Monk with Relic too", U[MONK].hit_points == 40 and U[CARRIER].hit_points == 40,
      (U[MONK].hit_points, U[CARRIER].hit_points))
check("Monk: 3 s before a Monk can convert it (both ends, as the War Elephant's 2/2)",
      (U[MONK].creatable.min_conversion_time_mod, U[MONK].creatable.max_conversion_time_mod) == (3, 3))
check("War Elephant: can't be converted (32767, the unique unit's trait)",
      U[ELEPHANT].creatable.min_conversion_time_mod == U[ELEPHANT].creatable.max_conversion_time_mod == 32767)

print("\n=== the added tiers ===")
check("built, named Enlightened Monk and Ascended Monk", line is not None
      and line["names"] == ["Enlightened Monk", "Ascended Monk"], line and line["names"])
if line:
    t1, t2 = line["units"]
    c1, c2 = relic_partner(U, t1), relic_partner(U, t2)
    check("each tier carries a relic as its own unit", c1 not in (None, CARRIER) and c2 not in (None, CARRIER, c1),
          (c1, c2))
    from civ_appender import _OWN_STRING_NAMES
    shown = [_OWN_STRING_NAMES.get(U[c].language_dll_name) for c in (c1, c2) if c]
    check("...named for its tier", shown == ["Enlightened Monk with Relic", "Ascended Monk with Relic"], shown)
    check("...never trained anywhere, on the Monk's button (as 286)",
          all([tl.unit_id for tl in U[c].creatable.train_locations] == [-1] for c in (c1, c2) if c))
    check("...with the tier's HP (50 carried to its carrier)", c1 is not None and U[c1].hit_points == 50,
          c1 and U[c1].hit_points)
    ups = [(c.type, int(c.a), int(c.b)) for c in dat.effects[dat.techs[line["techs"][0]].effect_id].effect_commands]
    check("its upgrade turns Monks AND Monks carrying relics", (3, MONK, t1) in ups and (3, CARRIER, c1) in ups, ups)
    skin = monk_skin_units(dat, 7)
    check("tier 1 wears the Orthodox Monk: robes, walk, animations", U[t1].standing_graphic == skin[0].standing_graphic
          and U[t1].dead_fish.walking_graphic == skin[0].dead_fish.walking_graphic
          and [t.proceeding_graphic_id for t in U[t1].bird.tasks] == [t.proceeding_graphic_id for t in skin[0].bird.tasks])
    check("...carrying a relic as the Orthodox one does", c1 is not None
          and U[c1].standing_graphic == skin[2].standing_graphic)
    corpse = U[t1].dead_unit_id
    check("...and leaves an Orthodox body, a unit of its own", corpse not in (CORPSE, -1) and corpse == U[c1].dead_unit_id
          and U[corpse].standing_graphic == skin[1].standing_graphic, corpse)
    check("tier 2 keeps the civ's own Monk", U[t2].standing_graphic == U[MONK].standing_graphic)
    check("another civ has the new units too (unit lists stay aligned)",
          len(dat.civs[2].units) == len(U) and dat.civs[2].units[c1].class_ == 43)

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
