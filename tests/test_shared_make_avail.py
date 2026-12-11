#!/usr/bin/env python3
"""Unticking a unit whose make-avail tech also enables a kept one (#176).

"Wall 2 (make avail)" (189) enables the Stone Wall and the Gate; "Palisade
Wall (make avail)" (523) the Palisade Wall and Palisade Gate.  The disable
sweep can switch off only a tech whose whole enable set is unticked, so a tree
keeping gates kept Stone Walls buildable.  Now the shared tech goes off and a
private copy enables only what the tree keeps.  DAT-gated.

    venv/bin/python tests/test_shared_make_avail.py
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

from civ_appender import _is_enable                          # noqa: E402
from civ_overrides import apply_civ_with_overrides           # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

SLOT = 1
STONE_WALL, FORTIFIED_WALL, GATE, PALISADE, PALISADE_GATE = 117, 155, 487, 72, 792
WALL_TECH, PALISADE_TECH, FEUDAL = 189, 523, 101
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]


def build(drop):
    draft = {"alias": "Walls", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
             "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
             "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
             "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
             "tree": {"units": units, "buildings": [b for b in set(buildings) | {GATE, PALISADE_GATE} if b not in drop],
                      "techs": techs}, "added_lines": []}
    dat = load_dat(str(dat_path))
    with contextlib.redirect_stdout(io.StringIO()):
        apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
    off = {int(c.d) for c in dat.effects[dat.civs[SLOT].tech_tree_id].effect_commands if c.type == 102}
    return dat, off


def live_enables(dat, off, unit):
    """Techs this civ gets (its own or global, not switched off) that enable `unit`."""
    return [(i, list(t.required_techs)[:2]) for i, t in enumerate(dat.techs)
            if t.civ in (-1, SLOT) and i not in off and 0 <= t.effect_id < len(dat.effects)
            and any(_is_enable(c) and int(c.a) == unit for c in dat.effects[t.effect_id].effect_commands)]


print("=== Stone Walls off, Gates kept ===")
dat, off = build({STONE_WALL, FORTIFIED_WALL})
check("nothing this civ gets enables the Stone Wall", not live_enables(dat, off, STONE_WALL),
      live_enables(dat, off, STONE_WALL))
gate = live_enables(dat, off, GATE)
check("the Gate is still enabled, by the civ's own copy, from the Feudal Age",
      len(gate) == 1 and gate[0][0] != WALL_TECH and FEUDAL in gate[0][1], gate)

print("\n=== Palisade Walls off, Palisade Gates kept ===")
dat, off = build({PALISADE})
check("nothing enables the Palisade Wall", not live_enables(dat, off, PALISADE), live_enables(dat, off, PALISADE))
check("the Palisade Gate is still enabled", len(live_enables(dat, off, PALISADE_GATE)) == 1,
      live_enables(dat, off, PALISADE_GATE))

print("\n=== both kept: the game's own techs, untouched ===")
dat, off = build(set())
check("Stone Wall and Gate by tech 189", [t for t, _ in live_enables(dat, off, STONE_WALL)] == [WALL_TECH]
      and [t for t, _ in live_enables(dat, off, GATE)] == [WALL_TECH])

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
