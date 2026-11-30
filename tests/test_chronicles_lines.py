#!/usr/bin/env python3
"""Chronicles units as lines of their own (#145): the Chronicles civs' own
versions of the game's units — the Achaemenids' Bowman, Laminated Bowman and
Recurve Bowman are the Archer line's slots in their art and names, with the
same stats — were offered only as a Look on the vanilla unit.  "+ Add Unit"
now lists them, and a line with `skin` copies the unit and wears that civ's
version tier by tier, under its names.  DAT-gated.

    venv/bin/python tests/test_chronicles_lines.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from civ_schema import norm_added_lines                     # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


print("=== the saved civ ===")
ln = norm_added_lines([{"id": 1, "building": 87, "base": 4, "skin": " Achaemenids\n", "tiers": [{"age": 2}]}])
check("a line keeps its civ's version", ln and ln[0].get("skin") == "Achaemenids", ln)
check("no skin, no key", "skin" not in norm_added_lines([{"id": 1, "building": 87, "base": 4,
                                                          "tiers": [{"age": 2}]}])[0])

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
import app                                                   # noqa: E402
from civ_appender import skin_source_civ                     # noqa: E402
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from retired_cards import TREE_VERSION                        # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

print("\n=== the picker ===")
rows = app.app.test_client().get(f"/api/builder/unit-catalog?dat_path={dat_path}").get_json()["units"]
mine = {(r["id"], r["name"]): r for r in rows if r.get("skin")}
check("the Bowman line is offered, as the Archer line's slots",
      {(4, "Bowman"), (24, "Laminated Bowman"), (492, "Recurve Bowman")} <= set(mine), sorted(mine)[:6])
bow = mine.get((4, "Bowman"), {})
check("...in the Chronicles group, naming its civ and where its picture comes from",
      bow.get("group") == "chronicles" and bow.get("skin") == "Achaemenids" and isinstance(bow.get("civ_index"), int))
check("the Archer itself is still there, once", sum(1 for r in rows if r["id"] == 4 and not r.get("skin")) == 1)
check("a version under the unit's own name says whose it is",
      any(r.get("skin") and r["name"] == f"Mangonel ({r['skin']})" for r in rows))

print("\n=== the build ===")
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = {"alias": "Bows", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
         "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
         "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
         "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
         "tree": {"units": units, "buildings": buildings + [87], "techs": techs},
         "added_lines": [{"id": 1, "building": 87, "base": 4, "skin": "Achaemenids",
                          "tiers": [{"age": 2}, {"age": 3, "base": 24}, {"age": 4, "base": 492}]},
                         {"id": 2, "building": 87, "base": 5, "skin": "Athenians", "tiers": [{"age": 4}]}]}
dat = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), 1, draft)
line = (r.get("added_lines") or [None])[0]
check("named for the Achaemenids' versions", line and line["names"] == ["Bowman", "Laminated Bowman", "Recurve Bowman"],
      line and line["names"])
if line:
    ach, U = skin_source_civ(dat, "Achaemenids"), dat.civs[1].units
    worn = [(U[u].standing_graphic == ach.units[b].standing_graphic and U[u].icon_id == ach.units[b].icon_id)
            for u, b in zip(line["units"], (4, 24, 492))]
    check("each tier in their art and icon", all(worn), worn)
    check("...not the civ's own Archer line's", U[line["units"][0]].standing_graphic != U[4].standing_graphic)
gas = (r.get("added_lines") or [None, None])[1]
check("a Gastraphetoros line fires the bolt, not the Hand Cannoneer's bullet (#156)",
      gas and dat.civs[1].units[gas["units"][0]].type_50.projectile_unit_id == 2307,
      gas and dat.civs[1].units[gas["units"][0]].type_50.projectile_unit_id)

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
