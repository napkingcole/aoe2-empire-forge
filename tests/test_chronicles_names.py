#!/usr/bin/env python3
"""Chronicles units in the pickers (#151): their names (405xxx) live in the
game's paphos strings file, not the main one, so a picker naming units from
the main file alone dropped them — the Hippeus from the unique unit's looks,
22 heroes (Alexander, Leonidas, Darius) from the Heroes tab.  A Chronicles hero
must also build with its name written as our own string, since a normal match
needn't load the paphos file.  DAT-gated.

    venv/bin/python tests/test_chronicles_names.py
"""
import contextlib
import io
import json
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
        print(f"  FAIL {label}" + (f" — {extra}" if extra else ""))


try:
    from dat_reader import find_game_dat, load_dat
    dat_path = find_game_dat()
except Exception:                                            # noqa: BLE001
    dat_path = None
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
    sys.exit(1 if failures else 0)

import app  # noqa: E402

LEGIONARY, HIPPEUS = 1, 2107
client = app.app.test_client()
q = f"dat_path={dat_path}"

print("=== the pickers ===")
looks = client.get(f"/api/builder/appearances?unit={LEGIONARY}&{q}").get_json()["looks"]
check("the Hippeus is a look for an infantry unique unit", any(l["id"] == HIPPEUS for l in looks),
      [l["name"] for l in looks if l["name"].startswith("H")])
heroes = client.get(f"/api/builder/heroes?{q}").get_json()["heroes"]
leonidas = next((h for h in heroes if h["name"] == "Leonidas"), None)
check("Chronicles heroes are on the Heroes tab", leonidas is not None
      and {"Alexander", "Darius"} <= {h["name"] for h in heroes})

print("\n=== a Chronicles hero, built ===")
if leonidas is not None:
    from build_all import hero_string_lines
    from civ_overrides import apply_civ_with_overrides
    from retired_cards import TREE_VERSION
    from wizard_build import _draft_to_civ_def
    units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
    hero = {"base_unit_id": leonidas["id"], "name": "Leonidas", "description": "", "overrides": {}, "flags": {}}
    draft = {"alias": "Spartans2", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
             "bonuses": [], "custom_bonuses": [], "team_bonuses": [], "unique_unit": {"km_idx": 11},
             "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
             "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
             "tree": {"units": units, "buildings": buildings, "techs": techs}, "hero_unit": hero}
    dat = load_dat(str(dat_path))
    with contextlib.redirect_stdout(io.StringIO()):
        apply_civ_with_overrides(dat, _draft_to_civ_def(draft), 1, draft)
        lines = hero_string_lines(dat, 1, hero)
    sid = dat.civs[1].units[leonidas["id"]].language_dll_name
    check("named from our own string pool, not the Chronicles file", 0 < sid < 400000, sid)
    check("and the build writes that name", any(l.startswith(f"{sid} ") and "Leonidas" in l for l in lines),
          lines[:2])

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
