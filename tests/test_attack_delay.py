#!/usr/bin/env python3
"""Attack delay as a stat (#148).

The delay before a ranged unit's shot is type_50.frame_delay (attribute 41): a
count of frames of its attack animation, so it is set in seconds and written in
that animation's frames (u/-Icewind-'s 2019 research, ignore/reddit-thread-eg0619.md).
No vanilla effect writes attribute 41, so it is unit data only: the tree's
unit edits, an added line's tier edits and the unique unit's overrides.  A new
look brings its own animation, and keeps the delay in seconds.  DAT-gated.

    venv/bin/python tests/test_attack_delay.py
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

from civ_overrides import (apply_civ_with_overrides, attack_delay, attack_delay_max,  # noqa: E402
                           write_attack_delay)
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402
import json                                                  # noqa: E402

ARCHER, ARBALESTER, CAV_ARCHER, LONGBOW, MANGUDAI, RANGE = 4, 492, 39, 8, 11, 87
dat = load_dat(str(dat_path))
U = dat.civs[1].units

print("=== seconds from frames ===")
check("the Archer's 15 frames are about 0.35 s", abs(attack_delay(U[ARCHER], dat.graphics) - 0.35) < 0.02,
      attack_delay(U[ARCHER], dat.graphics))
check("the Cavalry Archer's are longer than the Mangudai's",
      attack_delay(U[CAV_ARCHER], dat.graphics) > attack_delay(U[MANGUDAI], dat.graphics))
check("no graphics, no number", attack_delay(U[ARCHER], None) is None)
from copy import deepcopy                                     # noqa: E402
a = deepcopy(U[ARCHER])
write_attack_delay(a, dat.graphics, 99)
gr = dat.graphics[a.type_50.attack_graphic]
check("never past the animation's last frame", a.type_50.frame_delay == gr.frame_count - 1, a.type_50.frame_delay)
check("...which is the most the panel offers",
      abs(attack_delay_max(U[ARCHER], dat.graphics) - (gr.frame_count - 1) * gr.frame_duration) < 0.002)

print("\n=== the build ===")
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = {"alias": "Quickdraw", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
         "bonuses": [], "team_bonuses": [], "custom_bonuses": [],
         "unique_unit": {"km_idx": 11, "overrides": {"attack_delay_base": 0.2}},
         "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
         "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
         "tree": {"units": units + [CAV_ARCHER], "buildings": buildings, "techs": techs},
         "unit_edits": {str(CAV_ARCHER): {"attack_delay": 0.5},
                        # the Longbowman's look and a delay: counted in ITS frames
                        str(ARCHER): {"appearance": LONGBOW, "attack_delay": 0.2},
                        # a look alone keeps the Arbalester's 0.34 s
                        str(ARBALESTER): {"appearance": LONGBOW}},
         "added_lines": [{"id": 1, "building": RANGE, "base": ARCHER,
                          "tiers": [{"age": 2, "name": "Snapshot", "edits": {"attack_delay": 0.1}}]}]}
before_arb = attack_delay(U[ARBALESTER], dat.graphics)
dat = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, uu = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), 1, draft)
U = dat.civs[1].units


def secs(u):
    return attack_delay(u, dat.graphics)


check("Cavalry Archer: 0.5 s", abs(secs(U[CAV_ARCHER]) - 0.5) < 0.03, secs(U[CAV_ARCHER]))
check("another civ's Cavalry Archer is the game's", abs(secs(dat.civs[2].units[CAV_ARCHER]) - 0.91) < 0.03,
      secs(dat.civs[2].units[CAV_ARCHER]))
arch = U[ARCHER]
check("Archer in the Longbowman's look: 0.2 s of the Longbowman's animation",
      arch.type_50.attack_graphic == dat.civs[0].units[LONGBOW].type_50.attack_graphic
      and abs(secs(arch) - 0.2) < 0.03, (arch.type_50.attack_graphic, secs(arch)))
check("Arbalester in the Longbowman's look keeps its own seconds",
      abs(secs(U[ARBALESTER]) - before_arb) < 0.03, (before_arb, secs(U[ARBALESTER])))
uid = uu["unit_id"] if uu else None
check("the unique unit's override: 0.2 s", uid is not None and abs(secs(U[uid]) - 0.2) < 0.03,
      (uid, secs(U[uid]) if uid is not None else None))
line = next((l for l in r.get("added_lines") or []), None)
snap = U[line["units"][0]] if line else None
check("an added line's tier: 0.1 s", snap is not None and abs(secs(snap) - 0.1) < 0.03,
      secs(snap) if snap is not None else r.get("added_lines"))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
