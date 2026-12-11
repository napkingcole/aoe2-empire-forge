#!/usr/bin/env python3
"""A unique unit without its Elite upgrade (#179: "can only train TK, not elite").

The Elite upgrade is this civ's own copy of the tech, so switching it off is a
type=102 in its tech-tree effect (any type=8 for it dropped first, quirk 10);
no other civ loses it.  The F2 tree greys the Elite node.  DAT-gated.

    venv/bin/python tests/test_no_elite.py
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


from civ_schema import from_draft, norm_second_uu, to_draft    # noqa: E402

print("=== the draft ===")
check("the unique unit keeps it through a save",
      to_draft(from_draft({"unique_unit": {"km_idx": 11, "no_elite": True}}))["unique_unit"].get("no_elite") is True)
check("...the second one too", (norm_second_uu({"km_idx": 5, "no_elite": True}) or {}).get("no_elite") is True)

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)

from civ_overrides import apply_civ_with_overrides           # noqa: E402
from wizard_build import _draft_to_civ_def                   # noqa: E402

SLOT, TEUTONIC_KNIGHT, KONNIK = 1, 11, 31
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]


def build(first, second=None):
    draft = {"alias": "No Elites", "architecture": 2, "language": 0, "bonuses": [], "team_bonuses": [],
             "unique_unit": first, **({"second_uu": second} if second else {}),
             "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
             "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
             "tree": {"units": units, "buildings": buildings, "techs": techs}}
    dat = load_dat(str(dat_path))
    with contextlib.redirect_stdout(io.StringIO()):
        r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
    tt = dat.effects[dat.civs[SLOT].tech_tree_id].effect_commands
    off = {int(c.d) for c in tt if c.type == 102}
    on = {int(c.a) for c in tt if c.type == 8}
    return dat, r, off, on


dat, r, off, on = build({"km_idx": TEUTONIC_KNIGHT})
elite = r.get("km_uu_elite_tech_id")
check("by default the Elite upgrade stays", isinstance(elite, int) and elite not in off, (elite, elite in off))

dat, r, off, on = build({"km_idx": TEUTONIC_KNIGHT, "no_elite": True},
                        second={"km_idx": KONNIK, "no_elite": True})
elite = r.get("km_uu_elite_tech_id")
check("no_elite: this civ's Elite Teutonic Knight tech is switched off, with no type=8 left for it",
      elite in off and elite not in on, (elite, sorted(off)[-5:]))
check("...and it is this civ's own copy, so the Teutons keep theirs", dat.techs[elite].civ == SLOT)
s = r.get("second_uu") or {}
check("the second unique unit's Elite too", s.get("elite_tech") in off, s)
check("the base units still train", r.get("km_uu_make_avail_tech_id") not in off and s.get("make_avail") not in off)

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
