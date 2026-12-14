#!/usr/bin/env python3
"""A Monastery line counts as Monks (#154).

The game's own Monastery fighter, the Warrior Priest, takes the Monks' HP
(Sanctity, the Aztec "+5 monk HP"), speed (Fervor, "Monks 20% faster") and
armour (Orthodoxy) upgrades, and none of the converting ones.  A line added at
the Monastery gets the same unless unticked; a copy of a Monk gets them by
class anyway.  DAT-gated.

    venv/bin/python tests/test_monastery_as_monk.py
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

from civ_overrides import apply_civ_with_overrides           # noqa: E402
from civ_schema import from_draft, to_draft                  # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

SLOT, MONASTERY, BARRACKS = 1, 104, 12
KNIGHT, MONK = 38, 125
SANCTITY, FERVOR, BLOCK_PRINTING, ILLUMINATION = 231, 252, 230, 233
ORTHODOXY = 30                                               # the Castle UT list's index
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]


def build(lines, tree_buildings=None):
    draft = {"alias": "Templars", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
             "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
             "castle_ut": {"mode": "vanilla", "effects": [{"id": ORTHODOXY, "multiplier": 1}]},
             "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
             "tree": {"units": units, "buildings": buildings if tree_buildings is None else tree_buildings,
                      "techs": techs}, "added_lines": lines}
    dat = load_dat(str(dat_path))
    with contextlib.redirect_stdout(io.StringIO()):
        r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
    return dat, r


def on(dat, uid, attr):
    """(tech, type, value) of every HP/speed/armour command naming uid."""
    out = []
    for tid, t in enumerate(dat.techs):
        if t.civ in (-1, SLOT) and 0 <= t.effect_id < len(dat.effects):
            out += [(tid, c.type, round(c.d, 2)) for c in dat.effects[t.effect_id].effect_commands
                    if c.type in (0, 4, 5) and int(c.a) == uid and int(c.c) == attr]
    return out


def line(building, base, **kw):
    return dict({"id": 1, "building": building, "base": base, "tiers": [{"age": 3}, {"age": 4}]}, **kw)


print("=== a Knight line at the Monastery ===")
dat, r = build([line(MONASTERY, KNIGHT)])
t1, t2 = r["added_lines"][0]["units"]
check("Sanctity: +15 HP, once (it names the Monk three ways)",
      [x for x in on(dat, t1, 0) if x[0] == SANCTITY] == [(SANCTITY, 4, 15.0)], on(dat, t1, 0))
check("Fervor: +15% speed", [x for x in on(dat, t1, 5) if x[0] == FERVOR] == [(FERVOR, 5, 1.15)], on(dat, t1, 5))
orth = [x for x in on(dat, t1, 8) if dat.techs[x[0]].civ == SLOT]
check("Orthodoxy, the civ's Castle UT: the Monks' +3/+3 armour", len(orth) == 2, orth)
check("...the second tier too", [x for x in on(dat, t2, 0) if x[0] == SANCTITY] == [(SANCTITY, 4, 15.0)])
check("nothing about converting: no Block Printing range",
      not [x for a in (1, 12, 23) for x in on(dat, t1, a) if x[0] == BLOCK_PRINTING], on(dat, t1, 12))
check("...no Illumination", not [x for x in on(dat, t1, 10) if x[0] == ILLUMINATION])

print("\n=== where it doesn't apply ===")
dat, r = build([line(MONASTERY, KNIGHT, as_monk=False)])
u = r["added_lines"][0]["units"][0]
check("unticked: no Monk upgrades", not [x for x in on(dat, u, 0) if x[0] == SANCTITY], on(dat, u, 0))
dat, r = build([line(BARRACKS, KNIGHT)])
u = r["added_lines"][0]["units"][0]
check("at the Barracks: none", not [x for x in on(dat, u, 0) if x[0] == SANCTITY])
dat, r = build([line(MONASTERY, MONK, tiers=[{"age": 4, "name": "Abbot"}])])
u = r["added_lines"][0]["units"][0]
check("a Monk copy: none by id, it has them by class",
      dat.civs[SLOT].units[u].class_ == 18 and not [x for x in on(dat, u, 0) if x[0] == SANCTITY])

print("\n=== in the Fortified Church (#186) ===")
# The church IS the Monastery upgraded, as the Armenians' Monks train in it:
# a line saved at the Monastery stays when the tree swaps in the church, and
# one the editor adds under the church is kept as the Monastery's.
CHURCH = 1806
church_tree = [b for b in buildings if b != MONASTERY] + [CHURCH]
dat, r = build([line(MONASTERY, KNIGHT), dict(line(CHURCH, KNIGHT), id=2)], church_tree)
got = r.get("added_lines") or []
check("both lines built, not skipped for a missing Monastery", len(got) == 2, got)
for g in got:
    u = dat.civs[SLOT].units[g["units"][0]]
    check(f"line {g.get('id')}: trains on the Monastery's slots",
          [t.unit_id for t in u.creatable.train_locations] == [MONASTERY],
          [(t.unit_id, t.button_id) for t in u.creatable.train_locations])
    check(f"line {g.get('id')}: still counts as Monks (Sanctity)",
          [x for x in on(dat, g["units"][0], 0) if x[0] == SANCTITY] == [(SANCTITY, 4, 15.0)])
kept = to_draft(from_draft({"added_lines": [line(CHURCH, KNIGHT)]}))["added_lines"]
check("saved at the church, kept as the Monastery's", [l["building"] for l in kept] == [MONASTERY], kept)

print("\n=== saved with the civ ===")
keep = to_draft(from_draft({"added_lines": [line(MONASTERY, KNIGHT, as_monk=False)]}))["added_lines"][0]
check("the opt-out survives save and load", keep.get("as_monk") is False, keep)
on_ = to_draft(from_draft({"added_lines": [line(MONASTERY, KNIGHT, as_monk=True)]}))["added_lines"][0]
check("...and on is the default, not saved", "as_monk" not in on_, on_)

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
