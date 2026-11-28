#!/usr/bin/env python3
"""Waiting on a researched tech (#144): a custom card that takes effect once a
tech is researched, and a tree unit or building that needs one, as the game's
Hand Cannoneer needs Chemistry.  DAT-gated past the first section.

A card's gate is its techs' prerequisites (the age, a building's "built"
marker), so a researched tech is one more.  A unit's make-available tech is
shared by every civ, so "also needs" gives this civ a private copy needing it
too and switches the original off for it; whatever needed the original (the
Cavalier upgrade needs the Knight) takes the copy.

    venv/bin/python tests/test_research_gates.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import custom_bonus as cb                                    # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


CHEMISTRY, LOOM, THUMB_RING = 47, 22, 437
GUNPOWDER = {"type": "group", "id": "gunpowder"}
HP = {"attr": "hp", "op": "mul", "value": 20}


def card(when, target=GUNPOWDER, effects=(HP,)):
    out = cb.normalize([{"targets": [target], "effects": list(effects), "when": when}])
    return out[0] if out else None


print("=== the card ===")
c = card({"tech": CHEMISTRY, "tech_name": "Chemistry"})
check("kept", c and c["when"] == {"tech": CHEMISTRY, "tech_name": "Chemistry"}, c and c["when"])
check("its text", cb.card_text(c) == "Gunpowder units: +20% HP once Chemistry is researched", cb.card_text(c))
check("the gate is the tech", cb.card_steps(c, lambda x: None)[0]["reqs"] == [CHEMISTRY])
both = card({"age": 102, "tech": CHEMISTRY, "tech_name": "Chemistry", "building": 209})
check("with an age and a building: all three", both and cb.card_steps(both, None)[0]["reqs"][0] == 102
      and CHEMISTRY in cb.card_steps(both, None)[0]["reqs"] and len(cb.card_steps(both, None)[0]["reqs"]) == 3)
check("an age tech isn't a researched tech", "tech" not in (card({"tech": 102}) or {}).get("when", {}))
check("not a team bonus", bool(cb.team_problem(c)))
civ = card({"tech": LOOM, "tech_name": "Loom"}, {"type": "civ", "id": "civ"},
           [{"attr": "resources", "op": "add", "value": 200, "resource": "gold"}])
check("a Civilization grant once researched: no 'at the start'", cb.card_text(civ) == "+200 gold once Loom is researched",
      cb.card_text(civ))

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from civ_overrides import apply_civ_with_overrides, enabling_tech   # noqa: E402
from retired_cards import TREE_VERSION                        # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

MILITIA, KNIGHT, HC, XBOW, CAVALIER_TECH = 74, 38, 5, 24, 209
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]


def build(extra):
    draft = {"alias": "Waiting", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
             "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
             "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
             "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
             "tree": {"units": units + [MILITIA, KNIGHT, HC, XBOW, 283], "buildings": buildings,
                      "techs": techs + [LOOM, THUMB_RING, CAVALIER_TECH]}, **extra}
    dat = load_dat(str(dat_path))
    with contextlib.redirect_stdout(io.StringIO()):
        r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), 1, draft)
    return dat, r


print("\n=== the card, built ===")
dat, r = build({"custom_bonuses": [c]})
ct = [t for t in dat.techs if t.civ == 1 and t.name == "C-Bonus, Custom"]
check("its tech waits on Chemistry", ct and CHEMISTRY in ct[0].required_techs, ct and ct[0].required_techs)
dat, r = build({"custom_bonuses": [c], "tree": {"units": units, "buildings": buildings,
                                                 "techs": [t for t in techs if t != CHEMISTRY]}})
check("Chemistry left out of the tree: a warning",
      any("Chemistry" in w and "leaves out" in w for w in r.get("warnings", [])), r.get("warnings"))

print("\n=== also needs ===")
dat, r = build({"unit_edits": {str(MILITIA): {"needs": LOOM}, str(KNIGHT): {"needs": LOOM},
                               str(HC): {"needs": THUMB_RING}, str(XBOW): {"needs": LOOM}}})
tt = dat.effects[dat.civs[1].tech_tree_id].effect_commands
locked = {int(c.d) for c in tt if c.type == 102}
k = enabling_tech(dat, 1, KNIGHT)
check("Knight: a private copy needing its age and Loom, the game's switched off for this civ",
      dat.techs[k].civ == 1 and LOOM in dat.techs[k].required_techs
      and dat.techs[k].required_tech_count == len([q for q in dat.techs[k].required_techs if q >= 0])
      and 166 in locked, (k, dat.techs[k].required_techs, dat.techs[k].required_tech_count))
cav = dat.techs[CAVALIER_TECH]
gate_ok = any(k in dat.techs[g].required_techs for g in cav.required_techs if g >= 0 and g != 166)
check("...and the Cavalier upgrade still opens from it", gate_ok, cav.required_techs)
h = enabling_tech(dat, 1, HC)
check("Hand Cannoneer: needs its own requirements (as a trigger) AND Thumb Ring",
      dat.techs[h].civ == 1 and THUMB_RING in dat.techs[h].required_techs and dat.techs[h].required_tech_count == 2,
      (dat.techs[h].required_techs, dat.techs[h].required_tech_count))
m = dat.civs[1].units[MILITIA]
mt = [t for t in dat.techs if t.civ == 1 and LOOM in t.required_techs and 0 <= t.effect_id < len(dat.effects)
      and any(c.type == 2 and int(c.a) == MILITIA for c in dat.effects[t.effect_id].effect_commands)]
check("Militia (there from the start): switched off, then given by a tech of this civ's once Loom is in",
      m.enabled == 0 and mt, (m.enabled, len(mt)))
check("Crossbowman (an upgrade gives it): left as it is, with a warning",
      any("Crossbowman" in w for w in r.get("warnings", [])) and XBOW not in (r.get("node_needs") or {}))
check("another civ's Knight is untouched", dat.techs[166].civ == -1 and 166 not in
      {int(c.d) for c in dat.effects[dat.civs[2].tech_tree_id].effect_commands if c.type == 102})

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
