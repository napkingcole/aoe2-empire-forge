#!/usr/bin/env python3
"""Cards 465/466: cavalry and archers get double Blacksmith armour (#196).

The Romans' card 305 for the other armoured lines: each armour tech's own
commands again, on a civ tech that waits for it, as the Romans' "C-Bonus,
Double Scale Mail" (889) waits for Scale Mail.  DAT-gated.

    venv/bin/python tests/test_double_armor.py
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


from bonus_names import unsupported_bonuses                  # noqa: E402

check("both cards are offered (not 'not yet implemented')",
      not {465, 466} & {b["id"] for b in unsupported_bonuses()})

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
if dat_path is None:
    print("  skip  no game DAT found")
    sys.exit(1 if failures else 0)
import civ_appender as ca                                    # noqa: E402

SLOT = 5


def build(bonuses):
    dat = load_dat(str(dat_path))
    civ = {"alias": "Armoured", "tagline": "", "architecture": 1, "language": 0, "wonder": -1, "castle": -1,
           "bonuses": [bonuses, [], [], [], []], "tree": [[], [], []]}
    with contextlib.redirect_stdout(io.StringIO()):
        ca.apply_civ(dat, civ, target_slot=SLOT)
    return dat


def cmds(dat, eff):
    return [(c.type, int(c.a), int(c.b), int(c.c), round(c.d, 3)) for c in dat.effects[eff].effect_commands]


dat = build([[465, 1], [466, 1]])
for armour in (81, 82, 80, 211, 212, 219):
    src = dat.techs[armour]
    mine = [t for t in dat.techs if t.civ == SLOT and armour in t.required_techs and t.name.startswith("C-Bonus, Double")]
    check(f"{src.name}: one civ tech waits for it and runs its commands again",
          len(mine) == 1 and cmds(dat, mine[0].effect_id) == cmds(dat, src.effect_id),
          [(t.name, list(t.required_techs)) for t in mine])
romans = dat.techs[889]
check("the shape of the Romans' own (889 waits for Scale Mail, 74)", 74 in romans.required_techs)

dat = build([[465, 2]])
mine = [t for t in dat.techs if t.civ == SLOT and 81 in t.required_techs and t.name.startswith("C-Bonus, Double")]
check("x2: the commands twice (triple armour)",
      mine and len(dat.effects[mine[0].effect_id].effect_commands) == 2 * len(dat.effects[dat.techs[81].effect_id].effect_commands))

print("\n=== card 467: Incendiaries reach Trade Cogs (#192) ===")
dat = build([[467, 1]])
mine = [t for t in dat.techs if t.civ == SLOT and 910 in t.required_techs and "Trade Cog" in t.name]
inc = cmds(dat, dat.techs[910].effect_id)
fire_ship = sorted((c[3], c[4]) for c in inc if c[1] == inc[0][1])
cog = sorted((c[3], c[4]) for c in cmds(dat, mine[0].effect_id)) if mine else None
check("a civ tech waits for Incendiaries and gives the Trade Cog (17) the Fire Ship's dead unit and attribute 73",
      len(mine) == 1 and cog == fire_ship and all(c[1] == 17 for c in cmds(dat, mine[0].effect_id)), (cog, fire_ship))
check("card 467 is offered", 467 not in {b["id"] for b in unsupported_bonuses()})

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
