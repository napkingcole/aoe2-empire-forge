#!/usr/bin/env python3
"""Units that switch modes (#143): the War Chariot's Focus Fire (1962) and
Barrage (1980) name each other in unit.nothing, as the Ratha's, Immortal's and
Jian Swordsman's forms do.

An added line copied the Focus Fire but kept the game's pair, so a switched
Elite became the vanilla Barrage, and switching back gave the vanilla base.
Each tier now has its own other mode, linked both ways, carrying the tier's
edits as differences, upgraded with it.  A tree edit or look on the vanilla
War Chariot reaches its Barrage too.  DAT-gated.

    venv/bin/python tests/test_switch_modes.py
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

from civ_overrides import apply_civ_with_overrides, switch_partner  # noqa: E402
from retired_cards import TREE_VERSION  # noqa: E402
from wizard_build import _draft_to_civ_def  # noqa: E402

SLOT = 1
FOCUS, BARRAGE, WAR_CHARIOT_CARD = 1962, 1980, 411
SERJEANT, DONJON = 1658, 1665
LIU_BIAO = 2049                  # a hero on a chariot: a look that fits
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]


def build(extra: dict, chariot: bool = True):
    """chariot: the game's own War Chariot in the tree too (card 411)."""
    draft = {"alias": "Chariots", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
             "bonuses": [{"id": WAR_CHARIOT_CARD, "multiplier": 1}] if chariot else [], "custom_bonuses": [],
             "team_bonuses": [], "unique_unit": {"km_idx": 11},
             "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
             "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
             "tree": {"units": units + ([FOCUS] if chariot else []), "buildings": buildings, "techs": techs}, **extra}
    dat = load_dat(str(dat_path))
    with contextlib.redirect_stdout(io.StringIO()):
        r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
    return dat, r


dat, r = build({"added_lines": [{"id": 1, "building": 49, "base": FOCUS,
                                 "tiers": [{"age": 3}, {"age": 4, "edits": {"hp": 200}}]}]}, chariot=False)
U = dat.civs[SLOT].units
print("=== the pair ===")
check("the game's pair names each other", switch_partner(U, FOCUS) == BARRAGE and switch_partner(U, BARRAGE) == FOCUS)
check("a one-way link is not a pair (the Serjeant names the Donjon)", switch_partner(U, SERJEANT) is None
      and U[SERJEANT].nothing == DONJON, U[SERJEANT].nothing)

print("\n=== an added War Chariot line ===")
line = (r.get("added_lines") or [None])[0]
check("the line is built", line is not None, r.get("warnings"))
base_t, elite_t = line["units"]
f_base, f_elite = U[base_t].nothing, U[elite_t].nothing
check("each tier switches into its own other mode, not the game's",
      f_base not in (BARRAGE, -1) and f_elite not in (BARRAGE, -1, f_base), (f_base, f_elite))
check("...and that one switches back to the tier", U[f_base].nothing == base_t and U[f_elite].nothing == elite_t)
check("the other modes are copies of the Barrage", U[f_base].type_50.displayed_attack == U[BARRAGE].type_50.displayed_attack
      and U[f_base].class_ == U[BARRAGE].class_)
check("the same ids in every civ", all(c.units[base_t].nothing == f_base for c in dat.civs))
check("a tier's edit reaches its other mode (HP 200)", U[f_elite].hit_points == 200 and U[f_base].hit_points == 65,
      (U[f_elite].hit_points, U[f_base].hit_points))
check("never enabled; trained where the tier is, as the game's pairs are",
      U[f_elite].enabled == 0 and [(t.unit_id, t.button_id) for t in U[f_elite].creatable.train_locations]
      == [(t.unit_id, t.button_id) for t in U[elite_t].creatable.train_locations])
up = [(c.type, int(c.a), int(c.b)) for c in dat.effects[dat.techs[line["techs"][1]].effect_id].effect_commands]
check("the Elite upgrade upgrades both modes, as the Elite Ratha's does", up == [(3, base_t, elite_t), (3, f_base, f_elite)], up)
check("the line's cards reach the other modes", set(dat._ef_added_lines[(SLOT, 1)]) == {base_t, elite_t, f_base, f_elite})
from civ_appender import _OWN_STRING_NAMES  # noqa: E402
shown = [_OWN_STRING_NAMES.get(U[i].language_dll_name) for i in (f_base, f_elite)]
check("the other modes are named for their own mode",
      shown == ["War Chariot (Barrage)", "Elite War Chariot (Barrage)"], shown)

print("\n=== the vanilla War Chariot, edited on the tree ===")
dat, r = build({"unit_edits": {str(FOCUS): {"hp": 100, "appearance": LIU_BIAO}}})
U = dat.civs[SLOT].units
check("an edit reaches the Barrage", U[BARRAGE].hit_points == 100, U[BARRAGE].hit_points)
# Liu Biao rides the same chariot art; his icon is what differs (454, not 435).
check("so does a look", U[BARRAGE].icon_id == U[FOCUS].icon_id == dat.civs[0].units[LIU_BIAO].icon_id,
      (U[BARRAGE].icon_id, U[FOCUS].icon_id))

print("\n=== the other mode's own numbers (#155) ===")
from civ_overrides import attack_delay  # noqa: E402
dat0 = load_dat(str(dat_path))
b0 = dat0.civs[SLOT].units[BARRAGE]
dat, r = build({"unit_edits": {str(FOCUS): {"attack": 20, "form": {"attack": 9, "range": 7, "attack_delay": 0.1}}}})
U = dat.civs[SLOT].units
check("the War Chariot takes its own edit", U[FOCUS].type_50.displayed_attack == 20, U[FOCUS].type_50.displayed_attack)
check("the Barrage takes the numbers set for it, not the difference",
      U[BARRAGE].type_50.displayed_attack == 9 and U[BARRAGE].type_50.max_range == 7
      and abs(attack_delay(U[BARRAGE], dat.graphics) - 0.1) < 0.03,
      (U[BARRAGE].type_50.displayed_attack, U[BARRAGE].type_50.max_range, attack_delay(U[BARRAGE], dat.graphics)))
check("...and keeps its own reload", U[BARRAGE].type_50.reload_time == b0.type_50.reload_time)
dat, r = build({"unit_edits": {str(FOCUS): {"attack": 20}}})
U = dat.civs[SLOT].units
check("without, the difference still reaches it",
      U[BARRAGE].type_50.displayed_attack == b0.type_50.displayed_attack + (20 - dat0.civs[SLOT].units[FOCUS].type_50.displayed_attack),
      U[BARRAGE].type_50.displayed_attack)
dat, r = build({"added_lines": [{"id": 1, "building": 49, "base": FOCUS,
                                 "tiers": [{"age": 3, "edits": {"form": {"attack": 11}}}]}]})
U = dat.civs[SLOT].units
t0 = dat._ef_added_lines[(SLOT, 1)][0]
check("an added tier's other mode takes its own numbers too", U[U[t0].nothing].type_50.displayed_attack == 11,
      U[U[t0].nothing].type_50.displayed_attack)
from civ_schema import norm_unit_edits  # noqa: E402
check("the schema keeps only how it fights",
      norm_unit_edits({"1962": {"form": {"attack": 9, "hp": 5, "range": "x"}}}) == {"1962": {"form": {"attack": 9}}},
      norm_unit_edits({"1962": {"form": {"attack": 9, "hp": 5, "range": "x"}}}))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
