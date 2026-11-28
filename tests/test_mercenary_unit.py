#!/usr/bin/env python3
"""The Cuman Mercenaries' free Elites (#142).

The UT trains its free units from a slot of their own (1261, as the Cumans'
own MKIPCHAK 1260 beside the Elite Kipchak), a copy of the civ's Elite unique
unit paid in the UT's token (resource 214).  The copy was made before the
unique unit's look, its tab's stats and its name were written, so a Gbeto
dressed as the Chakram Thrower trained as a plain Elite Gbeto.  It is now
copied from the finished unit, cards on the unique unit reach it, and a cost
card leaves its token alone.  DAT-gated.

    venv/bin/python tests/test_mercenary_unit.py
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

from civ_overrides import apply_civ_with_overrides  # noqa: E402
from retired_cards import TREE_VERSION  # noqa: E402
from wizard_build import _draft_to_civ_def  # noqa: E402

SLOT, MERC = 1, 1261
GBETO_KM, CHAKRAM = 25, 1741                # Chakram Thrower: the unit, not its tech
CUMAN_MERCENARIES = 9                       # the Imperial UT entry
TOKEN = 214
UU = {"type": "group", "id": "unique_unit"}
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = {
    "alias": "Mercs", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [], "team_bonuses": [],
    "custom_bonuses": [{"target": UU, "effects": [{"attr": "hp", "op": "add", "value": 10}]},
                       {"target": UU, "effects": [{"attr": "cost_set", "op": "set", "value": 60, "resource": "food"}]}],
    "unique_unit": {"km_idx": GBETO_KM, "name": "Warlord", "appearance": CHAKRAM},
    "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": CUMAN_MERCENARIES, "multiplier": 1}]},
    "tree": {"units": units, "buildings": buildings, "techs": techs},
}
dat = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
U = dat.civs[SLOT].units
ELITE_GBETO = r["elite_uu_id"]
m, e = U[MERC], U[ELITE_GBETO]

print("=== the free Elites ===")
check("the Elite has its new look (not the Gbeto's)", e.standing_graphic != dat.civs[0].units[ELITE_GBETO].standing_graphic)
check("the Mercenaries' unit wears it too", m.standing_graphic == e.standing_graphic
      and m.dead_fish.walking_graphic == e.dead_fish.walking_graphic and m.icon_id == e.icon_id,
      (m.standing_graphic, e.standing_graphic))
check("...and the Elite's name", m.language_dll_name == e.language_dll_name, (m.language_dll_name, e.language_dll_name))
check("still the Mercenaries' own: Castle button 4, paid in the token, hidden until researched",
      [(t.unit_id, t.button_id) for t in m.creatable.train_locations] == [(82, 4)]
      and [c.type for c in m.creatable.resource_costs] == [TOKEN, -1, 4] and m.enabled == 0,
      ([(t.unit_id, t.button_id) for t in m.creatable.train_locations], [c.type for c in m.creatable.resource_costs]))

print("\n=== cards on the unique unit ===")
cmds = [c for t in dat.techs if t.civ == SLOT and t.name == "C-Bonus, Custom"
        for c in dat.effects[t.effect_id].effect_commands]
check("+10 HP reaches the free Elites", any(int(c.a) == MERC and int(c.c) == 0 and c.type == 4 for c in cmds))
check("a cost card leaves their token alone", not any(int(c.a) == MERC and int(c.c) in (103, 104, 105, 106) for c in cmds),
      [(c.type, int(c.c), c.d) for c in cmds if int(c.a) == MERC])

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
