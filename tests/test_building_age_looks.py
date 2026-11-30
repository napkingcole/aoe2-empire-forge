#!/usr/bin/env python3
"""Building Age Art: buildings that wear another age's look (#146).

A building is a different unit in each age (Barracks 12 -> 498 -> 132 -> 20),
swapped by the shared age-up techs, and each civ's copy of those units carries
its own art.  So a civ keeps its Feudal look by giving its Castle and Imperial
units the Feudal art; HP still rises each age.  DAT-gated.

    venv/bin/python tests/test_building_age_looks.py
"""
import contextlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
if dat_path is None:
    print("  skip  no game DAT found")
    sys.exit(0)
import civ_appender as ca                                    # noqa: E402
from civ_schema import FORMAT_KEY, from_draft, to_draft     # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

BARRACKS = (12, 498, 132, 20)           # Dark, Feudal, Castle, Imperial
TC_PREVIEW = (621, 617, 484, 597)
SLOT = 5

print("=== the chains ===")
dat = load_dat(str(dat_path))
chains = ca.building_age_chains(dat)
check("the Barracks, age by age", list(BARRACKS) in chains, [c for c in chains if c[0] == 12])
check("the Town Center's preview piece", list(TC_PREVIEW) in chains)
check("a building with no Feudal unit keeps its Dark one there (Shipyard)", [2119, 2119, 2117, 2118] in chains)
check("a Port that upgrades from the last age's unit", [2172, 2143, 2142, 2141] in chains)

game = {uid: (dat.civs[1].units[uid].standing_graphic, dat.civs[1].units[uid].hit_points,
              [d.graphic_id for d in dat.civs[1].units[uid].damage_graphics])
        for uid in BARRACKS + TC_PREVIEW}


def build(option):
    dat = load_dat(str(dat_path))
    civ = {"alias": "Ages", "tagline": "", "architecture": 2, "language": 0, "wonder": -1, "castle": -1,
           "bonuses": [[], [], [], [], []], "tree": [[], [], []], "building_ages": option}
    with contextlib.redirect_stdout(io.StringIO()):
        ca.apply_civ(dat, civ, target_slot=SLOT)
    return dat.civs[SLOT].units, dat


def art(units, uid):
    return units[uid].standing_graphic, [d.graphic_id for d in units[uid].damage_graphics]


print("\n=== keep the Feudal look ===")
U, d = build("keep_feudal")
check("Castle and Imperial Barracks wear the Feudal art, damage art too",
      art(U, 132) == art(U, 20) == (game[498][0], game[498][2]), (art(U, 132), art(U, 20), game[498]))
check("...but keep their own HP", (U[132].hit_points, U[20].hit_points) == (game[132][1], game[20][1]))
check("the Dark Age Barracks is the game's", U[12].standing_graphic == game[12][0])
check("the Town Center too", U[484].standing_graphic == U[597].standing_graphic == game[617][0])
check("another civ is the game's", d.civs[2].units[132].standing_graphic == game[132][0])

print("\n=== the other options ===")
U, _ = build("castle_from_feudal")
check("Castle look from the Feudal Age: the Feudal Barracks wears the Castle art",
      U[498].standing_graphic == game[132][0] and U[20].standing_graphic == game[132][0]
      and U[132].standing_graphic == game[132][0])
U, _ = build("keep_castle")
check("keep the Castle look: Imperial wears Castle, Feudal its own",
      U[20].standing_graphic == game[132][0] and U[498].standing_graphic == game[498][0])
U, _ = build("feudal_from_start")
check("Feudal look from the start: the Dark Age Barracks wears it",
      U[12].standing_graphic == game[498][0] and U[12].hit_points == game[12][1])
U, _ = build(None)
check("no choice: every age its own", [U[u].standing_graphic for u in BARRACKS] == [game[u][0] for u in BARRACKS])
U, _ = build("nonsense")
check("an unknown choice changes nothing", [U[u].standing_graphic for u in BARRACKS] == [game[u][0] for u in BARRACKS])

print("\n=== the later presets and a custom choice ===")
U, _ = build("imperial_from_castle")
check("Imperial look from the Castle Age: the Castle Barracks wears the Imperial art",
      U[132].standing_graphic == game[20][0] and U[498].standing_graphic == game[498][0])
U, _ = build("keep_dark")
check("keep the Dark Age look: the Imperial Town Center wears the Dark one",
      U[597].standing_graphic == game[621][0] and U[597].hit_points == dat.civs[1].units[597].hit_points)
U, _ = build([4, 3, 2, 1])
check("custom, any order: Imperial art in the Dark Age, Dark art in the Imperial",
      U[12].standing_graphic == game[20][0] and U[20].standing_graphic == game[12][0]
      and U[498].standing_graphic == game[132][0])
U, _ = build([1, 2, 3, 5])
check("a custom list with an age that isn't one changes nothing",
      [U[u].standing_graphic for u in BARRACKS] == [game[u][0] for u in BARRACKS])

print("\n=== saved with the civ ===")
from civ_schema import building_ages_text                    # noqa: E402
rt = to_draft(from_draft({"building_ages": [2, 3, 4, 4]}))
check("a custom choice survives save and load", rt.get("building_ages") == [2, 3, 4, 4], rt.get("building_ages"))
rt = to_draft(from_draft({"building_ages": [1, 2, 4, 4]}))
check("...one that is a preset is saved as the preset", rt.get("building_ages") == "imperial_from_castle",
      rt.get("building_ages"))
rt = to_draft(from_draft({"building_ages": [1, 2, 3, 4]}))
check("...every age its own is no choice", rt.get("building_ages") is None, rt.get("building_ages"))
check("...and reaches the build", _draft_to_civ_def({"building_ages": [2, 3, 4, 4]}).get("building_ages") == [2, 3, 4, 4])
check("the civ view says a custom choice in words",
      building_ages_text([2, 2, 4, 4]) == "Buildings wear Feudal Age art in the Dark Age, Imperial Age art in "
      "the Castle Age (other ages their own)", building_ages_text([2, 2, 4, 4]))
rt = to_draft(from_draft({"building_ages": "keep_feudal"}))
check("survives save and load", rt.get("building_ages") == "keep_feudal", rt.get("building_ages"))
check("...and reaches the build", _draft_to_civ_def({"building_ages": "keep_feudal"}).get("building_ages") == "keep_feudal")

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
