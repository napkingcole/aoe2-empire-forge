#!/usr/bin/env python3
"""The 2026-12-11 overnight round: fix/issues-2026-12-11 (issues #136-#200).

  QA Kilwa (over Britons, the Italians' tree, Western European)
    TC aura     Town Centers: villagers within 8 regenerate +20 HP a minute — once, not
                four times (#182: it gave +80)
    Farm food   Farms +50% food: 262 in the Dark Age, 375 after Horse Collar (#191)
    Carry       Villagers +50% carry capacity: 15, 19 after Wheelbarrow (#188)
    Armour      cards 465/466: Scale Barding gives the Knight +2/+2, Padded Archer Armor
                the Archer +2/+2 (#196)
    Trade Cogs  card 467: after Siphons and Incendiaries (University), a sunk Trade Cog
                explodes like a Fire Ship (#192)
    High ground +50% damage from higher ground (#168)

  QA Legion (over the Romans, in their own slot, the Romans' tree)
    Legionary   researchable at the Barracks in the Imperial Age (#180: nowhere, in this slot)
    Walls       no Stone or Fortified Walls, Gates kept (#176)
    Church      the Fortified Church in the Monastery's place; a Knight line ("Templar")
                added at the Monastery trains in it (#186)
    Later age   the Elephant Archer from the Imperial Age, not the Castle Age (Mahazona)

  QA Looks (over Franks, the Spanish tree)
    Scout       the starting Scout Cavalry wears the Xolotl Warrior (#136)
    Keshik      the unique unit wears Lautaro (#187); no Elite Keshik upgrade (#179)
    Monastery   the Pagan Shrine (#198)
    Archer      dressed as the Gastraphetoros, keeps its arrow (#200); 100% accuracy and
                arrows at speed 20 — about three times an arrow's 7 (#189, #181)
    Knight      up to +100% damage against injured units, as the Kona (#193)
    Serjeant    the second unique unit (Castle); builds Watch Towers instead of the
                Donjon (#194, inferred from the DAT: where does its button sit?)

    venv/bin/python scripts/build_qa_mod_36.py [--verify]   # writes ignore/qa_36/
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

OUT = ROOT / "ignore" / "qa_36"
HUSKARL, KESHIK, SERJEANT_KM = 2, 32, 36                     # km indices
TC, FARMS, MONASTERY, CHURCH = 71, {"type": "group", "id": "farms"}, 104, 1806
STONE_WALL, FORTIFIED_WALL, GATE = 117, 155, 487
ARCHER, HC, KNIGHT, SCOUT, ELEPHANT_ARCHER, SERJEANT = 4, 5, 38, 448, 873, 1658
XOLOTL, LAUTARO, PAGAN_SHRINE, WATCH_TOWER = 1570, 2637, 1712, 79


def unit(uid, name, kind="unit"):
    return {"type": "unit", "id": uid, "name": name, "kind": kind}


def civs() -> list:
    italian = tree_from("ITALIANS.json")
    romans = tree_from("ROMANS.json")
    romans["buildings"] = [b for b in romans["buildings"] if b not in (STONE_WALL, FORTIFIED_WALL, MONASTERY)]
    romans["buildings"] += [CHURCH] + ([GATE] if GATE not in romans["buildings"] else [])
    romans["units"] = sorted(set(romans["units"]) | {ELEPHANT_ARCHER})
    spanish = tree_from("SPANISH.json")
    return [
        ("britons", civ(
            "QA Kilwa", "Kilwa",
            share_description="Test: Town Center aura once, farm food, carry %, double armour, "
                              "Incendiary Trade Cogs, high ground.",
            tree_version=TREE_VERSION, architecture=2, bonuses=B(465, 466, 467),
            castle_ut=preset(2, "castle"), imperial_ut=preset(0, "imperial"),
            unique_unit={"km_idx": HUSKARL, "name": "", "description": ""},
            tree=italian,
            custom_bonuses=[
                {"targets": [unit(TC, "Town Center", "building")],
                 "effects": [{"attr": "aura", "op": "add", "value": 20, "stat": "regen", "affects": "villagers", "range": 8}]},
                {"targets": [FARMS], "effects": [{"attr": "farm_food", "op": "mul", "value": 50}]},
                {"targets": [{"type": "group", "id": "villagers"}], "effects": [{"attr": "carry", "op": "mul", "value": 50}]},
                {"targets": [{"type": "civ"}], "effects": [{"attr": "high_ground_attack", "op": "add", "value": 50}]},
            ],
        )),
        ("romans", civ(
            "QA Legion", "Legion",
            share_description="Test: the Legionary in the Romans' own slot, Gates without walls, "
                              "a Monastery line in the Fortified Church, a late Elephant Archer.",
            tree_version=TREE_VERSION, architecture=6, bonuses=B(),
            castle_ut=preset(2, "castle"), imperial_ut=preset(0, "imperial"),
            unique_unit={"km_idx": HUSKARL, "name": "", "description": ""},
            tree=romans,
            unit_edits={str(ELEPHANT_ARCHER): {"age": 4}},
            added_lines=[{"id": 1, "building": MONASTERY, "base": KNIGHT,
                          "tiers": [{"age": 3, "name": "Templar"}]}],
        )),
        ("franks", civ(
            "QA Looks", "Looks",
            share_description="Test: looks (Scout, Lautaro, Pagan Shrine, Gastraphetoros keeping its arrow), "
                              "accuracy and projectile speed, damage vs injured, no Elite, the Serjeant's building.",
            tree_version=TREE_VERSION, architecture=2, bonuses=B(),
            castle_ut=preset(2, "castle"), imperial_ut=preset(0, "imperial"),
            unique_unit={"km_idx": KESHIK, "name": "", "description": "", "appearance": LAUTARO, "no_elite": True},
            second_uu={"km_idx": SERJEANT_KM, "name": "", "description": "", "builds": WATCH_TOWER},
            monastery_skin_building=PAGAN_SHRINE,
            tree=spanish,
            unit_edits={str(SCOUT): {"appearance": XOLOTL},
                        str(ARCHER): {"appearance": HC, "appearance_civ": "Achaemenids", "keep_projectile": True,
                                      "accuracy": 100, "proj_speed": 20},
                        str(KNIGHT): {"injured_bonus": 100}},
        )),
    ]


def verify(dat_path: Path, qa: list) -> int:
    """Re-apply each civ alone and check what the checklist promises is in its DAT."""
    from civ_overrides import apply_civ_with_overrides, enabling_tech
    from wizard_build import _draft_to_civ_def
    from civ_schema import to_draft
    from build_civ import _find_civ_slot
    bad = 0

    def ok(label, cond, extra=""):
        nonlocal bad
        print(f"  {'ok  ' if cond else 'FAIL'} {label}" + ("" if cond else f"  {extra}"))
        bad += not cond

    for replace, c in qa:
        dat = load_dat(str(dat_path))
        slot = _find_civ_slot(dat, replace)
        draft = to_draft(c)
        with contextlib.redirect_stdout(io.StringIO()):
            r, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), slot, draft)
        U = dat.civs[slot].units
        tt = dat.effects[dat.civs[slot].tech_tree_id].effect_commands
        off = {int(x.d) for x in tt if x.type == 102}
        print(f"\n{c['alias']} (slot {slot}):")
        if c["alias"] == "QA Kilwa":
            parts = [u for u in (618, 619, 620, 621) if any(t.action_type == 155 for t in U[u].bird.tasks)]
            ok("TC aura on the Town Center, none of its parts", not parts, parts)
            ok("Incendiaries (910) not switched off", 910 not in off)
        if c["alias"] == "QA Legion":
            leg = [i for i, t in enumerate(dat.techs) if t.civ == slot and t.name == "Legionary"]
            ok("Legionary at the Barracks", leg and dat.techs[leg[0]].research_locations[0].location_id == 12,
               [(i, [(x.location_id, x.button_id) for x in dat.techs[i].research_locations]) for i in leg])
            ok("Stone Walls off (189), a Gate copy on", 189 in off)
            ok("the Templar line built", bool(r.get("added_lines")), r.get("warnings"))
        if c["alias"] == "QA Looks":
            ok("Archer keeps its arrow", U[ARCHER].type_50.projectile_unit_id != load_dat(str(dat_path)).civs[0].units[HC].type_50.projectile_unit_id)
            s = r.get("second_uu") or {}
            ok("the Serjeant is the second unique unit", bool(s), r.get("warnings"))
            for uid in {s.get("unit_id"), s.get("elite_id")} - {None}:
                tasks = [t.unit_id for t in U[uid].bird.tasks if t.action_type in (101, 106)]
                ok(f"unit {uid} builds Watch Towers", tasks and all(t == WATCH_TOWER for t in tasks), tasks)
                ok(f"unit {uid}'s build button is the Watch Tower", U[uid].trait & 4 and U[uid].nothing == WATCH_TOWER,
                   (U[uid].trait, U[uid].nothing))
            ok("no Elite Keshik", r.get("km_uu_elite_tech_id") in off)
        for w in r.get("warnings") or []:
            print(f"       warning: {w}")
    return bad


def main() -> None:
    dat_path = find_game_dat()
    if dat_path is None:
        sys.exit("No game DAT found.")
    qa = civs()
    OUT.mkdir(parents=True, exist_ok=True)
    entries = []
    for replace, c in qa:
        f = OUT / f"{c['alias'].replace(' ', '_')}.civbuilder.json"
        f.write_text(json.dumps(c, indent=2) + "\n", encoding="utf-8")
        entries.append({"json": str(f), "replace": replace})
    cfg = OUT / "qa_mod_config.json"
    cfg.write_text(json.dumps({"mod_name": "QA 3.6", "prefix": "qa_36", "civs": entries}, indent=2),
                   encoding="utf-8")
    build_all.build_mod(cfg, Path(dat_path), OUT / "qa_36.zip")
    print(f"\nWrote {OUT / 'qa_36.zip'}.")
    if "--verify" in sys.argv:
        sys.exit(1 if verify(Path(dat_path), qa) else 0)


if __name__ == "__main__":
    main()
