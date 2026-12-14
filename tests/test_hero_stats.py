#!/usr/bin/env python3
"""A hero's range, rate of fire, accuracy and sight (#177: "change range, rate
of fire" on heroes).  Written as the tree editor's unit values are — real and
displayed range and reload both.  DAT-gated.

    venv/bin/python tests/test_hero_stats.py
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
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(0)

import heroes                                                # noqa: E402
from civ_appender import _string_table                       # noqa: E402
from civ_overrides import apply_civ_with_overrides           # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

SLOT = 1
dat = load_dat(str(dat_path))
names = _string_table()
import app                                                    # noqa: E402
cat = heroes.hero_catalog(dat, app._unit_stats_block, lambda u: names.get(u.language_dll_name))
G = dat.civs[0].units
hero = next(h["id"] for h in cat if G[h["id"]].type_50 is not None and G[h["id"]].type_50.max_range > 2)
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = {"alias": "Heroic", "architecture": 2, "language": 0, "bonuses": [], "team_bonuses": [],
         "unique_unit": {"km_idx": 11},
         "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
         "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
         "tree": {"units": units, "buildings": buildings, "techs": techs},
         "hero_unit": {"base_unit_id": hero, "name": "", "description": "",
                       "overrides": {"range": 9, "reload": 1.5, "accuracy": 95, "los": 12, "hp": 400}}}
with contextlib.redirect_stdout(io.StringIO()):
    apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
u = dat.civs[SLOT].units[hero]
t = u.type_50
check(f"hero {hero}: range 9, shown and real", t.max_range == 9 and t.displayed_range == 9, (t.max_range, t.displayed_range))
check("...reload 1.5 s, shown and real", t.reload_time == 1.5 and abs(t.displayed_reload_time - 1.5) < 1e-6,
      (t.reload_time, t.displayed_reload_time))
check("...95% accuracy, sight 12", t.accuracy_percent == 95 and u.line_of_sight == 12)
check("...and the old fields still work (400 HP)", u.hit_points == 400)

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
