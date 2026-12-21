#!/usr/bin/env python3
"""Pastures in the tech tree (#162): the Pasture is the Farm's variant there,
with the Khitans' Mill upgrades in place of the farm ones.  A tree holding it
builds bonus 356 (get_civ_bonuses), and card 356 moves into the tree
(retired_cards), as the Folwark's 280 did.  DAT-gated past the first section.

    venv/bin/python tests/test_pastures_tree.py
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from civ_appender import UNSUPPORTED_UNIQUE_BUILDINGS, get_civ_bonuses    # noqa: E402
from civ_schema import FORMAT_KEY, to_draft                               # noqa: E402
from retired_cards import TREE_VERSION, retire_cards                      # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f"\n       {extra}" if extra else ""))


PASTURE, FARM = 1889, 50
FARM_TECHS, PASTURE_TECHS = (14, 13, 12), (1014, 1013, 1012)

print("=== the saved civ ===")
check("the Pasture is a building the tree can grant", PASTURE not in UNSUPPORTED_UNIQUE_BUILDINGS)
check("a tree with the Pasture builds bonus 356",
      [356, 1] in get_civ_bonuses({"tree": {"units": [83], "buildings": [68, PASTURE], "techs": []}}))
check("...a tree with Farms doesn't",
      not any(e[0] == 356 for e in get_civ_bonuses({"tree": {"units": [83], "buildings": [68, FARM], "techs": []}})))
civ = {"bonuses": [{"id": 356, "multiplier": 1}, {"id": 1, "multiplier": 1}], "tree_version": TREE_VERSION,
       "tree": {"units": [83], "buildings": [68, FARM, 12], "techs": [14, 13, 12, 22]}}
notes = retire_cards(civ)
check("card 356 moves into the tree", [e["id"] for e in civ["bonuses"]] == [1] and notes, (civ["bonuses"], notes))
check("...the Pasture in the Farm's place", sorted(civ["tree"]["buildings"]) == [12, 68, PASTURE],
      civ["tree"]["buildings"])
check("...the Khitans' Mill upgrades in the farm ones'", civ["tree"]["techs"] == [1014, 1013, 1012, 22],
      civ["tree"]["techs"])
check("...and it still builds Pastures", [356, 1] in get_civ_bonuses(civ))
km = {"bonuses": [[[356, 1]], [], [], [], []], "tree": [[83], [68, FARM], [14, 13, 12]]}
retire_cards(km)
check("a KM-format civ too", km["bonuses"][0] == [] and PASTURE in km["tree"][1] and km["tree"][2] == [1014, 1013, 1012],
      km)
bare = {"bonuses": [{"id": 356, "multiplier": 1}]}
retire_cards(bare)
check("no tree: the card stays (the slot's own tree, and the card builds it)",
      [e["id"] for e in bare["bonuses"]] == [356])

from dat_reader import find_game_dat, load_dat              # noqa: E402

dat_path = find_game_dat()
civ_file = ROOT / "my_civs" / "19_Cannoneers.json"
if dat_path is None or not civ_file.exists():
    print("  skip  no game DAT (or my_civs/19_Cannoneers.json) found")
    sys.exit(1 if failures else 0)
from build_civ import _patch_per_civ_techtree               # noqa: E402
from civ_overrides import apply_civ_with_overrides          # noqa: E402
from wizard_build import _draft_to_civ_def                    # noqa: E402

SLOT = 1
units, buildings, techs = json.loads(civ_file.read_text(encoding="utf-8"))["tree"]
draft = to_draft({
    "format": FORMAT_KEY, "alias": "Herders", "tree_version": TREE_VERSION, "architecture": 2, "language": 0,
    "bonuses": [], "team_bonuses": [], "custom_bonuses": [], "unique_unit": {"km_idx": 11},
    "castle_ut": {"mode": "vanilla", "effects": [{"id": 3, "multiplier": 1}]},
    "imperial_ut": {"mode": "vanilla", "effects": [{"id": 12, "multiplier": 1}]},
    "tree": {"units": units, "buildings": [b for b in buildings if b != FARM] + [PASTURE],
             "techs": [dict(zip(FARM_TECHS, PASTURE_TECHS)).get(t, t) for t in techs]}})
dat = load_dat(str(dat_path))
civ_def = _draft_to_civ_def(draft)
out = io.StringIO()
with contextlib.redirect_stdout(out):
    r, _ = apply_civ_with_overrides(dat, civ_def, SLOT, draft)
print("\n=== the build ===")
tt = dat.effects[dat.civs[SLOT].tech_tree_id].effect_commands
check("the Pasture is switched on", any(c.type == 2 and c.a == PASTURE and c.b == 1 for c in tt))
off = [int(c.d) for c in tt if c.type == 102]
check("Farms and the farm upgrades are off, each once",
      all(off.count(t) == 1 for t in (216, *FARM_TECHS)), [t for t in off if t in (216, *FARM_TECHS)])
mine = {t.language_dll_name for t in dat.techs if t.civ == SLOT}
check("the Khitans' three upgrades are this civ's", all(dat.techs[k].language_dll_name in mine for k in PASTURE_TECHS))
check("not dropped as a building the builder can't grant", "Dropped" not in out.getvalue())
copies = [t for t in dat.techs if t.civ == SLOT and t.language_dll_name in
          {dat.techs[k].language_dll_name for k in PASTURE_TECHS}]
check("#209: each copy is researched at the Mill and at the Settlement (button 11), as the farm upgrades are",
      len(copies) == 3 and all(sorted((rl.location_id, rl.button_id) for rl in t.research_locations if rl.location_id >= 0)
                               == [(68, 1), (2556, 11)] for t in copies),
      [[(rl.location_id, rl.button_id, rl.research_time) for rl in t.research_locations] for t in copies])
check("...at its own research time there", all(len({rl.research_time for rl in t.research_locations}) == 1 for t in copies))

print("\n=== the F2 tree ===")
game_json = Path(dat_path).parent / "CivTechTrees" / "BRITONS.json"
with contextlib.redirect_stdout(io.StringIO()):
    f2 = json.loads(_patch_per_civ_techtree(game_json, civ_def, dat, SLOT, r))
status = {n["Node ID"]: n["Node Status"] for n in f2["civ_techs_buildings"] if n.get("Use Type") == "Building"}
check("the Pasture on, the Farm off", status.get(PASTURE) == "ResearchedCompleted" and status.get(FARM) == "NotAvailable",
      (status.get(PASTURE), status.get(FARM)))
tstat = {n["Node ID"]: (n["Node Status"], n["Building ID"]) for n in f2["civ_techs_units"] if n.get("Use Type") == "Tech"}
check("its upgrades on at the Mill, the farm ones off",
      all(tstat.get(t) == ("ResearchedCompleted", 68) for t in PASTURE_TECHS)
      and all(tstat.get(t, ("NotAvailable",))[0] == "NotAvailable" for t in FARM_TECHS),
      {t: tstat.get(t) for t in (*PASTURE_TECHS, *FARM_TECHS)})

print("\n=== the AIs (the game's farm with Pastures only in the Khitans' slot) ===")
import re                                                    # noqa: E402
from civ_overrides import AI_SCRIPTS, pasture_ai, patch_ai_pastures   # noqa: E402
mill = pasture_ai(r)
check("the build knows this civ's own Pasture upgrades", mill is not None and len(mill) == 3
      and all(dat.techs[t].civ == SLOT for t in mill)
      and [dat.techs[t].language_dll_name for t in mill] == [dat.techs[k].language_dll_name for k in PASTURE_TECHS], mill)
common = Path(dat_path).parent.parent
civs_json = common / "dat" / "civilizations.json"
# Lines a patch may add or remove; everything else must come through as it was.
_OURS = re.compile(r"^\s*$|^; Empire Forge|^#load-if-(not-)?defined [A-Z-]+-CIV$|^#end-if$|^\(defconst pasture farm\)$"
                   r"|^\(defconst (ri-horse-collar|ri-heavy-plow|ri-crop-rotation) \d+\)|^\(defconst farm pasture\)")


def rest(t):
    return [ln for ln in t.splitlines() if not _OURS.match(ln.strip())]


def block(t, sym):
    return [m.group(1) for m in re.finditer(r"#load-if-defined " + sym + r"\s*(.*?)#end-if", t, re.S)]


if not civs_json.exists():
    print("  skip  no civilizations.json beside the DAT")
for rel in AI_SCRIPTS if civs_json.exists() else ():
    f = common / rel
    if not f.exists():
        print(f"  skip  no {rel}")
        continue
    name = f.name
    civ_list = json.loads(civs_json.read_text(encoding="utf-8"))["civilization_list"]
    text = f.read_bytes().decode("latin-1")
    out_ai = patch_ai_pastures(text, civ_list, {SLOT: {"pastures": mill}})
    check(f"{name}: has a Khitans Pasture block to rewrite", out_ai is not None)
    if not out_ai:
        continue
    farmer = patch_ai_pastures(text, civ_list, {53: {"pastures": None}})
    check(f"{name}: no Pasture civ and the Khitans kept: not shipped",
          patch_ai_pastures(text, civ_list, {SLOT: {"pastures": None}}) is None)
    if "(defconst ri-horse-collar 1014)" in text:               # constants
        brit = [b for b in block(out_ai, "BRITON-CIV") if "ri-horse-collar" in b]
        check(f"{name}: the Britons' slot researches its own Mill upgrades",
              len(brit) == 1 and f"(defconst ri-horse-collar {mill[0]})" in brit[0]
              and f"(defconst ri-crop-rotation {mill[2]})" in brit[0], brit)
        check(f"{name}: ...and renames farm to the Pasture only where the game's script did",
              ("(defconst farm pasture)" in brit[0]) == ("(defconst farm pasture)" in text), brit)
        check(f"{name}: the Khitans keep theirs, once",
              sum("(defconst ri-horse-collar 1014)" in b for b in block(out_ai, "KHITANS-CIV")) == 1)
        check(f"{name}: every other slot keeps the Farm",
              re.search(r"#load-if-not-defined BRITON-CIV\s*#load-if-not-defined KHITANS-CIV\s*"
                        r"\(defconst pasture farm\)\s*#end-if\s*#end-if", out_ai) is not None)
        check(f"{name}: nothing else changes (the Khitans' unit aliases stay)", rest(out_ai) == rest(text))
        check(f"{name}: a farming civ over the Khitans farms", farmer is not None
              and "(defconst farm pasture)" not in farmer and "(defconst ri-horse-collar 1014)" not in farmer)
    else:                                                       # rules
        kh = [b for b in block(text, "KHITANS-CIV") if "pasture" in b or "ri-horse-collar" in b]
        check(f"{name}: the Khitans' Pasture rules, for the Britons' slot and the Khitans'",
              len(kh) == 1 and kh[0] in block(out_ai, "BRITON-CIV") and kh[0] in block(out_ai, "KHITANS-CIV"))
        check(f"{name}: nothing else changes", rest(out_ai.replace(kh[0], "", 2)) == rest(text.replace(kh[0], "")))
        check(f"{name}: a farming civ over the Khitans has no Pasture rules", farmer is not None and kh[0] not in farmer)

from build_all import ai_script_files                         # noqa: E402
with contextlib.redirect_stdout(io.StringIO()):
    shipped = ai_script_files(dat_path, {SLOT: {"pastures": mill}})
    none = ai_script_files(dat_path, {SLOT: {"pastures": None}})
check("the mod ships Promi's three scripts, by their path in the mod (the UI mod: qa_35)",
      {"resources/_common/ai/Promisory/customConstants.per", "resources/_common/ai/Promisory/buildings.per",
       "resources/_common/ai/Promisory/researches.per"} <= set(shipped), sorted(shipped))
check("...and none for a civ that farms", none == {}, sorted(none))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
