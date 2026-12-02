#!/usr/bin/env python3
"""Drop-off buildings (#165): a building villagers may bring resources to.
The engine reads it off the gatherer, not the building: each villager job
lists the buildings it drops at (unit.bird.drop_sites) — the game's Folwark
is on the farmers' list, the Mule Cart on the miners' and lumberjacks'.
DAT-gated past the first section.

    venv/bin/python tests/test_drop_off.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import custom_bonus                                          # noqa: E402
from civ_schema import FORMAT_KEY, norm_unit_edits, to_draft  # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


print("=== the saved civ ===")
check("kept, in a fixed order", norm_unit_edits({"82": {"drop_off": ["stone", "gold", "luck"]}})
      == {"82": {"drop_off": ["gold", "stone"]}})
check("an empty list is dropped", norm_unit_edits({"82": {"drop_off": []}}) == {})

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from retired_cards import TREE_VERSION                        # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

SLOT, CASTLE, DOCK, MARKET = 1, 82, 45, 84
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = to_draft({
    "format": FORMAT_KEY, "alias": "Haulers", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
    "unit_edits": {str(CASTLE): {"drop_off": ["gold", "stone"]}, str(MARKET): {"drop_off": ["food", "wood"]},
                   str(DOCK): {"drop_off": ["food"]}},
    "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
    "tree": {"units": units, "buildings": buildings, "techs": techs}})
dat = load_dat(str(dat_path))
game = load_dat(str(dat_path))
with contextlib.redirect_stdout(io.StringIO()):
    r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT, draft)
print("\n=== the build ===")
U, G = dat.civs[SLOT].units, game.civs[SLOT].units
J = custom_bonus.JOBS


def sites(job, civ=U):
    return [list(civ[u].bird.drop_sites) for u in J[job]["units"]]


check("gold and stone miners drop at the Castle",
      all(CASTLE in s for j in ("gold_miner", "stone_miner") for s in sites(j)))
check("...pearlers too (they gather gold)", all(CASTLE in s for s in sites("pearler")))
check("lumberjacks and every food job drop at the Market",
      all(MARKET in s for j in ("lumberjack", "farmer", "forager", "hunter", "shepherd", "herder", "fisherman")
          for s in sites(j)))
check("lumberjacks don't drop at the Castle", not any(CASTLE in s for s in sites("lumberjack")))
check("the Dock already takes fish: listed once", all(s.count(DOCK) == 1 for s in sites("fisherman")))
check("a padded list keeps its length (a repeated Town Center is used)",
      [len(s) for s in sites("lumberjack")] == [len(s) for s in sites("lumberjack", G)])
check("...and keeps everything it had", all(set(a) - {109} <= set(b) and 109 in b
                                             for a, b in zip(sites("lumberjack", G), sites("lumberjack"))))
check("a short list grows (the Market and the Dock)", [len(s) for s in sites("farmer")] == [len(s) + 2 for s in sites("farmer", G)], (sites("farmer"), sites("farmer", G)))
check("another civ's villagers are the game's",
      sites("gold_miner", dat.civs[2].units) == sites("gold_miner", game.civs[2].units))


# The DAT list alone did nothing in game (qa_32): the game reads its drop
# sites from dropsites.json, which a data mod may carry.
print("\n=== dropsites.json ===")
from build_civ import _find_adjacent_json                     # noqa: E402
from civ_overrides import patch_dropsites                     # noqa: E402
drops = {d["building"]: d["resources"] for d in r.get("drop_offs") or []}
check("the build reports the three buildings", drops == {CASTLE: ["gold", "stone"], MARKET: ["food", "wood"],
                                                          DOCK: ["food"]}, drops)
path = _find_adjacent_json(Path(dat_path), "dropsites.json")
if path is None or not path.exists():
    print("  skip  no dropsites.json beside the DAT")
else:
    doc = json.loads(path.read_text(encoding="utf-8"))
    before = len(doc["drop_site_list"])
    n = patch_dropsites(doc, {SLOT: {"drop_offs": r["drop_offs"]}})
    mine = doc["drop_site_list"][before:]
    check("one entry per building", n == 3 and sorted(e["building_id"] for e in mine) == sorted([CASTLE, MARKET, DOCK]))
    check("...for this civ only, as the game's Thracian Castle (target_civs)",
          all(e["target_civs"] == [SLOT] for e in mine))
    cas = next(e for e in mine if e["building_id"] == CASTLE)
    check("the Castle takes gold and stone: the Town Center's mines and oysters",
          sorted(t["name"] for t in cas["target_list"]) == ["Gold Mines", "Oysters", "Stone Mines"]
          and [x["resource_type"] for x in cas["update_ai_resource_types"]] == [2, 3], cas)
    mk = next(e for e in mine if e["building_id"] == MARKET)
    check("the Market takes food (livestock too) and wood",
          {t["attribute_type"] for t in mk["target_list"]} == {0, 1, 15, 16, 17} and mk.get("accepts_livestock")
          and [x["resource_type"] for x in mk["update_ai_resource_types"]] == [0, 1], mk)
    check("the game's own entries are untouched", doc["drop_site_list"][:before]
          == json.loads(path.read_text(encoding="utf-8"))["drop_site_list"])

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
