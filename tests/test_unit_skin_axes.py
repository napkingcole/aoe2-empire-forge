#!/usr/bin/env python3
"""Trade Cart, King and Villager looks (#157): separate from architecture, as
the Monk's is (civ_appender.UNIT_SKIN_AXES).  Unset is the architecture's;
picked is one civ's, as shipped — the units, their corpses and, for the
villagers, every job's carrying and working art.

    venv/bin/python tests/test_unit_skin_axes.py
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

game = load_dat(str(dat_path))
names = [c.name for c in game.civs]
ACH, JAP = names.index("Achaemenids"), names.index("Japanese")

print("=== the options ===")
opts = {a: ca.skin_axis_options(game, a) for a in ca.UNIT_SKIN_AXES}
check("five Trade Carts, ten Kings, two Villagers",
      [len(opts[a]) for a in ("trade_cart_skin", "king_skin", "villager_skin")] == [5, 10, 2],
      {a: len(o) for a, o in opts.items()})
check("every civ wears exactly one look of each",
      all(sorted(i for o in os_ for i in o["civs"]) == list(range(1, len(game.civs))) for os_ in opts.values()))
cart = ca.skin_axis_units(game.civs[1].units, "trade_cart_skin")
check("the Trade Cart: empty and loaded, and their corpses", sorted(cart) == sorted({128, 204, 178, 205}), cart)
vill = ca.skin_axis_units(game.civs[1].units, "villager_skin")
check("the Villager: every job and its corpse",
      {83, 293, 123, 214, 579, 124, 56}.issubset(vill) and 219 in vill and len(vill) > 40, len(vill))


def build(**skins):
    dat = load_dat(str(dat_path))
    civ = {"alias": "Skins", "tagline": "", "architecture": 2, "language": 0, "wonder": -1, "castle": -1,
           "bonuses": [[], [], [], [], []], "tree": [[], [], []], **skins}
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ca.apply_civ(dat, civ, target_slot=1)
    return dat, out.getvalue()


def looks(units, ids):
    return [(units[i].standing_graphic, units[i].dying_graphic,
             units[i].dead_fish.walking_graphic if units[i].dead_fish else None,
             [(t.working_graphic_id, t.carrying_graphic_id, t.moving_graphic_id) for t in units[i].bird.tasks]
             if units[i].bird else None) for i in ids]


print("\n=== picked ===")
dat, log = build(king_skin=ACH, villager_skin=ACH, trade_cart_skin=JAP)
U = dat.civs[1].units
check("the King is the Achaemenids'",
      looks(U, ca.skin_axis_units(U, "king_skin")) == looks(game.civs[ACH].units, ca.skin_axis_units(U, "king_skin")))
check("every villager job, corpses and task art, is the Achaemenids'",
      looks(U, vill) == looks(game.civs[ACH].units, vill))
check("the Trade Cart is the Japanese one", looks(U, cart) == looks(game.civs[JAP].units, cart))
check("the build says so", "King look: 'Achaemenids'" in log and "Trade Cart look: 'Japanese'" in log, log[-400:])
print("\n=== unset ===")
dat2, _ = build()
U2 = dat2.civs[1].units
check("the villagers' voices are left alone (the voice axis): as with no pick",
      [U[i].selection_sound for i in vill] == [U2[i].selection_sound for i in vill])
check("the architecture's (Western European = Britons') King and Trade Cart",
      looks(U2, [434, 128]) == looks(game.civs[1].units, [434, 128]))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
