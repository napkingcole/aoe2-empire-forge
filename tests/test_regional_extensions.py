#!/usr/bin/env python3
"""Added lines on a unit an unlock card brings (a tree node stands in for the
card): the War Chariot, the Immortal, the Hoplite.

The lines are built before the bonuses, and the card's techs are copied for
the civ with the bonuses, so the lines read the unit as absent: an extension
of the War Chariot was skipped ("isn't in the tree"), a new line took the War
Chariot's button, and the Immortal's Elite upgrade wasn't seen.  The civ now
counts the card's techs as its own while the lines are built, and the lines'
requirements are moved to the civ's copies afterwards — the game's own are
gated to another civ (1065, Wu... the Three Kingdoms civs) or never fire
(the Hoplite's rebuilt 1136/1137).  DAT-gated.

    venv/bin/python tests/test_regional_extensions.py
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

SLOT = 1
WORKSHOP, CASTLE = 49, 82
FOCUS, BARRAGE, CHARIOT_TECH = 1962, 1980, 1065
IMMORTAL, ELITE_IMMORTAL, ELITE_IMMORTAL_TECH = 2101, 2102, 1115
HOPLITE, ELITE_HOPLITE, ELITE_HOPLITE_TECH = 2110, 2111, 1137
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = {
    "alias": "Regionals", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [{"id": b, "multiplier": 1} for b in (411, 447, 455)], "custom_bonuses": [],
    "team_bonuses": [], "unique_unit": {"km_idx": 11},
    "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
    "tree": {"units": units + [FOCUS, IMMORTAL, HOPLITE], "buildings": buildings, "techs": techs},
    "added_lines": [
        {"id": 1, "building": WORKSHOP, "base": FOCUS, "from": FOCUS, "tiers": [{"age": 4}]},
        {"id": 2, "building": CASTLE, "base": IMMORTAL, "from": IMMORTAL, "tiers": [{"age": 4}]},   # still upgrades
        {"id": 3, "building": CASTLE, "base": ELITE_IMMORTAL, "from": ELITE_IMMORTAL, "tiers": [{"age": 4}]},
        {"id": 4, "building": WORKSHOP, "base": FOCUS, "tiers": [{"age": 3}]},                      # a new line
    ],
}
dat = load_dat(str(dat_path))
out = io.StringIO()
with contextlib.redirect_stdout(out):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
U = dat.civs[SLOT].units
lines = {l["id"]: l for l in (r.get("added_lines") or [])}
warn = r.get("warnings") or []


def enables(tid, unit):
    return any(c.type == 2 and int(c.a) == unit and int(c.b) == 1
               for c in dat.effects[dat.techs[tid].effect_id].effect_commands)


def upgrades(tid, unit):
    return any(c.type == 3 and int(c.b) == unit
               for c in dat.effects[dat.techs[tid].effect_id].effect_commands)


print("=== the War Chariot, extended ===")
ext = lines.get(1)
check("built, not skipped as \"isn't in the tree\"", ext is not None, [w for w in warn if "Added line 1" in w])
if ext:
    req = [q for q in dat.techs[ext["techs"][0]].required_techs if q >= 0]
    mine = [q for q in req if q != 103]
    check("its upgrade waits on this civ's own War Chariot tech, not the game's 1065",
          len(mine) == 1 and mine[0] != CHARIOT_TECH and dat.techs[mine[0]].civ == SLOT and enables(mine[0], FOCUS),
          [(q, dat.techs[q].name, dat.techs[q].civ) for q in req])
    check("it trains on the War Chariot's own button",
          [(t.unit_id, t.button_id) for t in U[ext["units"][0]].creatable.train_locations][:1]
          == [(t.unit_id, t.button_id) for t in U[FOCUS].creatable.train_locations][:1])

print("\n=== the Immortal ===")
check("the Immortal still upgrades (to the Elite), so its extension is skipped",
      2 not in lines and any("Added line 2" in w and "upgrades further" in w for w in warn),
      [w for w in warn if "Added line 2" in w])
eim = lines.get(3)
check("the Elite Immortal's extension is built", eim is not None, [w for w in warn if "Added line 3" in w])
if eim:
    req = [q for q in dat.techs[eim["techs"][0]].required_techs if q >= 0]
    mine = [q for q in req if q != 103]
    check("...after this civ's own Elite Immortal upgrade, not the game's 1115",
          len(mine) == 1 and mine[0] != ELITE_IMMORTAL_TECH and dat.techs[mine[0]].civ == SLOT
          and upgrades(mine[0], ELITE_IMMORTAL), [(q, dat.techs[q].name, dat.techs[q].civ) for q in req])

print("\n=== a new line at the Siege Workshop ===")
new = lines.get(4)
chariot_btn = U[FOCUS].creatable.train_locations[0].button_id
check("doesn't take the War Chariot's button", new is not None and new["button"] != chariot_btn,
      (new and new["button"], chariot_btn))

print("\n=== the Hoplite (a rebuilt card: the game's techs never fire) ===")
draft2 = {**draft, "added_lines": [
    {"id": 5, "building": 12, "base": ELITE_HOPLITE, "from": ELITE_HOPLITE, "tiers": [{"age": 4}]}]}
dat = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft2), SLOT, draft2)
hop = next(iter(r.get("added_lines") or []), None)
check("the Elite Hoplite's extension is built", hop is not None, r.get("warnings"))
if hop:
    req = [q for q in dat.techs[hop["techs"][0]].required_techs if q >= 0]
    mine = [q for q in req if q != 103]
    check("...after this civ's rebuilt Elite Hoplite, not the game's 1137",
          len(mine) == 1 and mine[0] != ELITE_HOPLITE_TECH and dat.techs[mine[0]].civ == SLOT
          and upgrades(mine[0], ELITE_HOPLITE), [(q, dat.techs[q].name, dat.techs[q].civ) for q in req])

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
