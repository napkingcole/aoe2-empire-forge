#!/usr/bin/env python3
"""The 2026-12-21 issues round, before 2.8.0: two civs.

  Orialans (handbringer's own file, #205) over Britons.  The Castle UT "Relay
        Shelters" gives military buildings a +60 HP/min aura on infantry
        (range 3).  The build holds it back on resource 103 (0 at the start,
        the UT sets it to 1).  Question: before the UT, is it only the range
        ring that shows, or does it heal?
  QA Settle over Franks:
    #209  a Settlement and Pastures: the three Pasture upgrades researchable at
          the Settlement (button 11) as well as the Mill; the F2 tree
    #210  the unique unit is the Composite Bowman with "Attack Ignores Armor"
          unticked (no_ignore_armor): its arrows respect armor now, where the
          Armenians' own Composite Bowman ignores it.  Plus a "Unique unit
          +1.5 blast radius" card it can't take: the build warns.

    venv/bin/python scripts/build_qa_mod_39.py [--verify]   # writes ignore/qa_39/
"""
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_all                                            # noqa: E402
from build_qa_mod_branch import B, civ, preset, tree_from   # noqa: E402
from dat_reader import find_game_dat, load_dat              # noqa: E402
from retired_cards import TREE_VERSION                      # noqa: E402

OUT = ROOT / "ignore" / "qa_39"
ORIALANS = Path.home() / ".claude/uploads/4ef5bbb6-6816-4a1e-b296-43448e29ab7a/a213b528-orialans.civbuilder_28.json"
COMPOSITE_BOWMAN = 81                                        # km index (units 1800, 1802)
MILL, LUMBER, MINING, FARM, SETTLEMENT, PASTURE = 68, 562, 584, 50, 2556, 1889
FARM_TECHS, PASTURE_TECHS = (14, 13, 12), (1014, 1013, 1012)
AOE = {"targets": [{"type": "group", "id": "unique_unit"}], "text": "Marksman blast",
       "effects": [{"attr": "blast_radius", "op": "add", "value": 1.5}]}


def civs() -> list:
    orialans = json.loads(ORIALANS.read_text(encoding="utf-8"))
    t = tree_from("FRANKS.json")
    t["buildings"] = sorted((set(t["buildings"]) - {MILL, LUMBER, MINING, FARM}) | {SETTLEMENT, PASTURE})
    t["techs"] = [x for x in t["techs"] if x not in FARM_TECHS] + list(PASTURE_TECHS)
    settle = civ(
        "QA Settle", "Settle",
        share_description="Test: Pasture upgrades at the Settlement (#209); a Composite Bowman that respects "
                          "armor (#210).",
        tree_version=TREE_VERSION, architecture=2, bonuses=B(), custom_bonuses=[AOE],
        castle_ut=preset(0, "castle"), imperial_ut=preset(0, "imperial"),
        unique_unit={"km_idx": COMPOSITE_BOWMAN, "name": "Marksman", "description": "",
                     "advanced_flags": {"no_ignore_armor": True}},
        tree=t)
    return [("britons", orialans), ("franks", settle)]


def verify(dat_path: Path, qa: list) -> int:
    from civ_overrides import apply_civ_with_overrides
    from wizard_build import _draft_to_civ_def
    from civ_schema import to_draft
    bad = 0

    def ok(label, cond, extra=""):
        nonlocal bad
        print(f"  {'ok  ' if cond else 'FAIL'} {label}" + ("" if cond else f"  {extra}"))
        bad += not cond

    dat = load_dat(str(dat_path))                  # one DAT, both civs, as build_all does
    for replace, c in qa:
        slot = {"britons": 1, "franks": 2}[replace]
        n = len(dat.techs)
        draft = to_draft(json.loads(json.dumps(c)))
        with contextlib.redirect_stdout(io.StringIO()):
            r, uu = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), slot, draft)
        U = dat.civs[slot].units
        print(f"\n{c['alias']}")
        for w in r.get("warnings") or []:
            print(f"       warning: {w}")
        if replace == "britons":
            gated = {uid: {t.enabled for t in U[uid].bird.tasks if t.action_type == 155}
                     for uid in (12, 87, 101, 49)}
            gates = set().union(*gated.values())
            ut = [i for i in range(n, len(dat.techs)) if dat.techs[i].civ == slot
                  and dat.techs[i].name.endswith("Castle UT")]
            setters = [(i, x.d) for i in ut for x in dat.effects[dat.techs[i].effect_id].effect_commands
                       if x.type == 1 and int(x.a) in gates]
            ok("#205 Barracks, Range, Stable, Workshop: the aura waits on one gate, 0 at the start",
               len(gates) == 1 and -1 not in gates and all(dat.civs[slot].resources[g] == 0 for g in gates), gated)
            ok("#205 ...and only Relay Shelters sets it to 1",
               len(setters) == 1 and setters[0][1] == 1.0
               and sum(x.type == 1 and int(x.a) in gates for e in dat.effects for x in e.effect_commands) == 1,
               setters)
            continue
        tech = {i: dat.techs[i] for i in range(len(dat.techs)) if dat.techs[i].civ == slot}
        names = {dat.techs[k].language_dll_name for k in PASTURE_TECHS}
        copies = [t for t in tech.values() if t.language_dll_name in names]
        ok("#209 the three Pasture upgrades: at the Mill and the Settlement (button 11)",
           len(copies) == 3 and all(sorted((rl.location_id, rl.button_id) for rl in t.research_locations
                                           if rl.location_id >= 0) == [(MILL, 1), (SETTLEMENT, 11)] for t in copies),
           [[(rl.location_id, rl.button_id) for rl in t.research_locations] for t in copies])
        b, e = uu["unit_id"], uu["elite_id"]
        ok("#210 the Marksman and its Elite: Combat Ability without flag 1",
           all(not int(U[u].type_50.break_off_combat) & 1 for u in (b, e)),
           [U[u].type_50.break_off_combat for u in (b, e)])
        ok("#210 ...the Armenians' own Composite Bowman keeps it",
           all(int(dat.civs[44].units[u].type_50.break_off_combat) & 1 for u in (1800, 1802))
           if dat.civs[44].name == "Armenians" else False, dat.civs[44].name)
        ok("#210 the blast card warns that the unit can't take it",
           any("can't take blast radius" in w for w in r.get("warnings") or []), r.get("warnings"))
    return bad


def main() -> None:
    dat_path = find_game_dat()
    if dat_path is None:
        sys.exit("No game DAT found.")
    qa = civs()
    if "--verify" in sys.argv:
        sys.exit(1 if verify(Path(dat_path), qa) else 0)
    OUT.mkdir(parents=True, exist_ok=True)
    entries = []
    for replace, c in qa:
        f = OUT / f"{c['alias'].replace(' ', '_')}.civbuilder.json"
        f.write_text(json.dumps(c, indent=2) + "\n", encoding="utf-8")
        entries.append({"json": str(f), "replace": replace})
    cfg = OUT / "qa_mod_config.json"
    cfg.write_text(json.dumps({"mod_name": "QA 3.9", "prefix": "qa_39", "civs": entries}, indent=2),
                   encoding="utf-8")
    build_all.build_mod(cfg, Path(dat_path), OUT / "qa_39.zip")
    print(f"\nWrote {OUT / 'qa_39.zip'}.")


if __name__ == "__main__":
    main()
