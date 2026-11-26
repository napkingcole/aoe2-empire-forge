#!/usr/bin/env python3
"""Any unit as the starting scout (#134).

civ.resources[263] is the unit a civ starts with beside its Villagers, and the
engine spawns it whether or not the civ can train it — the Incas start with a
Champi Runner.  Only the game's four were offered; now any land unit is, and,
as for those four, the build never locks the opt-in tech that makes it
available.  DAT-gated.

    venv/bin/python tests/test_starting_scout_any.py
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

KNIGHT, GALLEY, TOWN_CENTER, BATTLE_ELEPHANT = 38, 539, 109, 1132
dat = load_dat(str(dat_path))

print("=== who may start ===")
ok = {u: ca.starting_scout_ok(dat, u) for u in (448, 2550, KNIGHT, 83, GALLEY, TOWN_CENTER, 99999)}
check("land units: the game's scouts, a Knight, a Villager", ok[448] and ok[2550] and ok[KNIGHT] and ok[83], ok)
check("not a ship, a building or no unit at all", not (ok[GALLEY] or ok[TOWN_CENTER] or ok[99999]), ok)
check("not a non-number", not ca.starting_scout_ok(dat, "38") and not ca.starting_scout_ok(dat, True))


def build(slot, scout):
    civ = {"alias": f"Scout {slot}", "tagline": "", "architecture": 1, "language": 0, "wonder": -1, "castle": -1,
           "bonuses": [[], [], [], [], []], "tree": [[], [], []], "starting_scout": scout}
    with contextlib.redirect_stdout(io.StringIO()):
        ca.apply_civ(dat, civ, target_slot=slot)
    return dat.civs[slot].resources[ca.STARTING_SCOUT_RESOURCE]


print("\n=== the build ===")
check("a Knight to start with", build(5, KNIGHT) == KNIGHT)
check("a Galley is refused: Scout Cavalry stays", build(6, GALLEY) == 448)
got = build(7, BATTLE_ELEPHANT)
check("a Battle Elephant to start with", got == BATTLE_ELEPHANT, got)
tt = dat.effects[dat.civs[7].tech_tree_id].effect_commands
locked = {int(c.d) for c in tt if c.type == 102}
enabling = {i for i, t in enumerate(dat.techs) if t.civ == -1 and 0 <= t.effect_id < len(dat.effects)
            and any(c.type == 2 and int(c.a) == BATTLE_ELEPHANT and int(c.b) == 1
                    for c in dat.effects[t.effect_id].effect_commands)}
check("...and its opt-in make-available tech isn't locked", enabling and not (enabling & locked),
      (sorted(enabling), sorted(enabling & locked)))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
