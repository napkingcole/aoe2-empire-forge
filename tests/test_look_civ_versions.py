#!/usr/bin/env python3
"""Looks from another unit's civ version, on any ranged unit (#159).

The Gastraphetoros is the Athenians' Hand Cannoneer: the same slot (5) in
their art.  A line copied from the Hand Cannoneer is a new unit id, so the
per-slot skins never reached it, and the Hand Cannoneer's kind (44) wasn't a
look kind at all.  Now a look may be one civ's version of a unit
(`appearance_civ`), and the ranged kinds share looks (the user's call
2026-12-01), the selection box still keeping archers off horses.  A look from
the other ranged kind brings its missile (a gun fires bullets).  DAT-gated.

    venv/bin/python tests/test_look_civ_versions.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from civ_schema import norm_added_lines, norm_unit_edits    # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


HC, ARBALESTER, ARCHER, CAV_ARCHER, BOLT = 5, 492, 4, 39, 2307

print("=== the saved civ ===")
ln = norm_added_lines([{"id": 1, "building": 87, "base": HC, "appearance": HC, "appearance_civ": "Athenians\n",
                        "tiers": [{"age": 3, "appearance": ARCHER, "appearance_civ": "Achaemenids"}]}])[0]
check("a line's look keeps its civ", ln.get("appearance_civ") == "Athenians", ln)
check("...and a tier's", ln["tiers"][0].get("appearance_civ") == "Achaemenids", ln["tiers"][0])
check("no look, no civ", "appearance_civ" not in norm_added_lines(
    [{"id": 1, "building": 87, "base": HC, "appearance_civ": "Athenians", "tiers": [{"age": 3}]}])[0])
check("a tree unit's look keeps its civ",
      norm_unit_edits({str(ARBALESTER): {"appearance": HC, "appearance_civ": "Athenians"}})[str(ARBALESTER)]
      == {"appearance": HC, "appearance_civ": "Athenians"})

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
import app                                                   # noqa: E402
from civ_appender import appearance_ok, skin_source_civ     # noqa: E402
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from retired_cards import TREE_VERSION                        # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

print("\n=== the picker ===")
client = app.app.test_client()


def looks(uid):
    return client.get(f"/api/builder/unit-catalog?dat_path={dat_path}&look_for={uid}").get_json()["units"]


gastra = lambda rows: [r for r in rows if r["id"] == HC and r.get("skin")]   # noqa: E731
check("the Hand Cannoneer may wear the Gastraphetoros (its own slot, another civ)", gastra(looks(HC)), len(looks(HC)))
check("...and any foot archer may too", gastra(looks(ARBALESTER)))
check("the Hand Cannoneer may wear an archer's look", any(r["id"] == ARCHER and not r.get("skin") for r in looks(HC)))
check("but no horse fits a foot archer", not any(r["id"] == CAV_ARCHER for r in looks(ARBALESTER)))
d0 = app._get_dat(str(dat_path)).civs[0].units
check("a unit still can't wear itself", not appearance_ok(d0[HC], d0[HC]))

print("\n=== the build ===")
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = {"alias": "Gastra", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
         "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
         "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
         "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
         "tree": {"units": units + [ARBALESTER], "buildings": buildings + [87], "techs": techs},
         "unit_edits": {str(ARBALESTER): {"appearance": HC, "appearance_civ": "Athenians"}},
         "added_lines": [{"id": 1, "building": 87, "base": HC, "appearance": HC, "appearance_civ": "Athenians",
                          "tiers": [{"age": 4}]}]}
dat = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), 1, draft)
ath = skin_source_civ(dat, "Athenians").units[HC]
U = dat.civs[1].units
line = (r.get("added_lines") or [None])[0]
new = U[line["units"][0]] if line else None
check("the added Hand Cannoneer line wears the Gastraphetoros",
      new is not None and list(new.standing_graphic) == list(ath.standing_graphic)
      and new.type_50.attack_graphic == ath.type_50.attack_graphic, line)
arb = U[ARBALESTER]
check("the Arbalester wears it too", list(arb.standing_graphic) == list(ath.standing_graphic))
check("...and, a gunner's look on an archer, fires its missile (the bolt)",
      arb.type_50.projectile_unit_id == ath.type_50.projectile_unit_id == BOLT, arb.type_50.projectile_unit_id)
check("the Arbalester keeps its own stats", arb.hit_points == dat.civs[2].units[ARBALESTER].hit_points)

print(f"\n{'FAILED: ' + str(failures) if failures else 'all passed'}")
sys.exit(1 if failures else 0)
