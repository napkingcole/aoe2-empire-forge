#!/usr/bin/env python3
"""The showcase civs (tests/fixtures/*.civbuilder.json), built as one mod.

Most tests build one feature into a bare draft.  These three are whole civs, as
a player saves them, with the 2.8 features side by side:

  Fenwardens   Settlement and Pastures, poison and slow on hit, a unique unit
               with edited stats and another unit's look, a building and a unit
               line an age earlier
  Hearthguard  Folwark, a new three-tier Barracks line, auras (a unique unit's
               and a unique tech's), a growing card, one that waits for a building
  Tidecallers  Harbor, Krepost and Mule Cart, two unique units, a hero, a
               stand-alone new unit, a unit past the Halberdier, Revetments,
               "also train at", a tech edit, a relic card

A new kind of choice belongs in one of them.  Edit a file in the app (Load Civ,
change, save it back) and add its check here.  DAT-gated past the first section.

    venv/bin/python tests/test_showcase_civs.py
"""
import contextlib
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from civ_fixtures import showcase, showcase_files  # noqa: E402
from civ_schema import from_draft, to_draft  # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f" — {extra}" if extra != "" else ""))


CIVS = showcase()
print("=== the saved files ===")
check("three civs", sorted(CIVS) == ["Fenwardens", "Hearthguard", "Tidecallers"], sorted(CIVS))
for alias, civ in CIVS.items():
    again = from_draft(to_draft(json.loads(json.dumps(civ))))
    check(f"{alias}: loading and saving changes nothing", again == civ,
          [k for k in again if again[k] != civ.get(k)])

from dat_reader import find_civtechtrees, find_game_dat, load_dat  # noqa: E402

dat_path = find_game_dat()
if dat_path is None:
    print("  skip  no game DAT found")
    sys.exit(1 if failures else 0)
from civ_overrides import apply_civ_with_overrides  # noqa: E402
from wizard_build import _draft_to_civ_def  # noqa: E402

VILLAGER, CASTLE_AGE, SLOT = 118, 102, {"Fenwardens": 1, "Hearthguard": 2, "Tidecallers": 3}
REPLACES = {"Fenwardens": "britons", "Hearthguard": "franks", "Tidecallers": "goths"}
STINGER, AURA, ON_HIT_BIT = 157, 155, 128
EC_ADD, COMBAT_ABILITY = 4, 63

dat = load_dat(str(dat_path))
R = {}
for alias, civ in CIVS.items():                      # one DAT for all three, as a mod is built
    draft = to_draft(json.loads(json.dumps(civ)))
    with contextlib.redirect_stdout(io.StringIO()):
        R[alias], _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), SLOT[alias], draft)


def units(alias):
    return dat.civs[SLOT[alias]].units


def techs(alias, name):
    return [t for t in dat.techs if t.civ == SLOT[alias] and t.name.startswith(name)]


def commands(alias, name):
    return [c for t in techs(alias, name) for c in dat.effects[t.effect_id].effect_commands]


def on_hit(u):
    return [(int(t.search_wait_time), round(t.work_value_1, 2), t.work_value_2)
            for t in u.bird.tasks if t.action_type == STINGER]


def places(u):
    return {tl.unit_id for tl in u.creatable.train_locations}


print("\n=== every civ ===")
for alias, r in R.items():
    check(f"{alias}: no warnings", not r["warnings"], r["warnings"])

print("\n=== Fenwardens ===")
f, r = units("Fenwardens"), R["Fenwardens"]
check("Archers carry the poison: 5 damage over 15 s", on_hit(f[4]) == [(109, -20.0, 15.0)], on_hit(f[4]))
check("...held back until the Castle Age", not int(f[4].type_50.break_off_combat) & ON_HIT_BIT
      and any(CASTLE_AGE in t.required_techs for t in techs("Fenwardens", "C-Bonus, Custom")))
check("Leech Pits switches the Spearman's slow on",
      on_hit(f[93]) == [(5, -0.15, 10.0)] and not int(f[93].type_50.break_off_combat) & ON_HIT_BIT
      and any(c.type == EC_ADD and int(c.a) == 93 and int(c.c) == COMBAT_ABILITY and c.d == ON_HIT_BIT
              for c in commands("Fenwardens", "Fenwardens Castle UT")), on_hit(f[93]))
uu, elite = f[r["uu_id"]], f[r["elite_uu_id"]]
check("the Mire Stalker's stats", (uu.hit_points, uu.type_50.max_range, elite.hit_points) == (45, 6, 55),
      (uu.hit_points, uu.type_50.max_range, elite.hit_points))
CHU_KO_NU = 73
check("...and the Chu Ko Nu's look", uu.standing_graphic == f[CHU_KO_NU].standing_graphic)
check("Monastery and Cavalry Archer in the Feudal Age", r["age_moves"] == {"Building:104": 2, "Unit:39": 2},
      r["age_moves"])

print("\n=== Hearthguard ===")
h, r = units("Hearthguard"), R["Hearthguard"]
line = r["added_lines"][0]
check("the Shieldbearer line: three tiers, three ages, at the Barracks",
      len(line["units"]) == 3 and line["ages"] == [2, 3, 4] and all(places(h[u]) == {12} for u in line["units"]), line)
check("...its HP by tier", [h[u].hit_points for u in line["units"]] == [55, 70, 90],
      [h[u].hit_points for u in line["units"]])
steps = [c.d for t in techs("Hearthguard", "C-Bonus, Custom") for c in dat.effects[t.effect_id].effect_commands
         if c.type == EC_ADD and int(c.a) == line["units"][0] and int(c.c) == 0]
check("...and the growing card: +10 HP more in each of three ages", steps == [10.0] * 3, steps)
heal = [t for t in h[r["uu_id"]].bird.tasks if t.action_type == AURA]
check("the Hearth Sworn's healing aura", heal and {t.work_value_1 for t in heal} == {30.0}
      and {t.work_range for t in heal} == {6.0}, [(t.work_value_1, t.work_range) for t in heal])
check("Rallying Horns: an aura on this civ's Castle, not another's",
      any(t.action_type == AURA for t in h[82].bird.tasks)
      and not any(t.action_type == AURA for t in dat.civs[5].units[82].bird.tasks))
check("Knight and Siege Workshop in the Feudal Age", r["age_moves"] == {"Building:49": 2, "Unit:38": 2},
      r["age_moves"])
check("the Folwark's own techs", bool(techs("Hearthguard", "C-Bonus, Enable Folwark")))

print("\n=== Tidecallers ===")
t3, r = units("Tidecallers"), R["Tidecallers"]
KREPOST = 1251
check("both unique units train at the Castle and the Krepost",
      all({82, KREPOST} <= places(t3[u]) for u in (r["uu_id"], r["second_uu"]["unit_id"])),
      [places(t3[u]) for u in (r["uu_id"], r["second_uu"]["unit_id"])])
harpooner, royal = r["added_lines"]
check("the Harpooner stands alone at the Archery Range",
      harpooner["ages"] == [3] and len(harpooner["units"]) == 1 and places(t3[harpooner["units"][0]]) == {87}, harpooner)
check("the Royal Halberdier upgrades on from the Halberdier", royal["from"] == 359
      and t3[royal["units"][0]].hit_points == 75, royal)
check("Militia also train at the Archery Range", places(t3[74]) == {12, 87}, places(t3[74]))
check("the hero is at the Castle", 82 in places(t3[432]))
check("the Harbor replaces the Dock", bool(techs("Tidecallers", "EF Harbor replaces Dock")))
check("Revetments is a building upgrade", [u["id"] for u in r["building_upgrades"]] == ["revetments"])
check("Reavers gain attack each age", len(techs("Tidecallers", f"Age gains, unit {r['uu_id']},")) == 3)

print("\n=== the mod ===")
import build_all  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    files = {json.loads(p.read_text(encoding="utf-8"))["alias"]: p for p in showcase_files()}
    cfg = tmp / "config.json"
    cfg.write_text(json.dumps({"mod_name": "Showcase", "prefix": "showcase",
                               "civs": [{"json": str(files[a]), "replace": REPLACES[a]} for a in CIVS]}),
                   encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        build_all.build_mod(cfg, Path(dat_path), tmp / "mod.zip")
    parts = {}
    with zipfile.ZipFile(tmp / "mod.zip") as z:
        for n in z.namelist():
            if n.endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(z.read(n))) as inner:
                    parts.update({m: inner.read(m) for m in inner.namelist()})
        report = z.read("showcase-build-report.txt").decode("utf-8")
    check("the build report names every civ and the one it replaces",
          all(f"{a} (replaces {REPLACES[a]})" in report for a in CIVS), report)
    dat_name = next((n for n in parts if n.endswith("empires2_x2_p1.dat")), None)
    check("it holds a DAT", dat_name is not None, sorted(parts)[:10])
    (tmp / "empires2_x2_p1.dat").write_bytes(parts[dat_name])
    back = load_dat(str(tmp / "empires2_x2_p1.dat"))
    check("...that loads again, with the same units and techs",
          (len(back.techs), len(back.civs[1].units)) == (len(dat.techs), len(dat.civs[1].units)),
          (len(back.techs), len(dat.techs), len(back.civs[1].units), len(dat.civs[1].units)))
    strings = b"".join(v for k, v in parts.items() if "/en/" in k and k.endswith(".txt")).decode("utf-8")
    for word in ("Fenwardens", "Hearthguard", "Tidecallers", "Mire Stalker", "Veteran Shieldbearer", "Harpooner",
                 "Leech Pits", "Undertow", "Captain of the Tide"):
        check(f"the English strings name {word}", word in strings)

    def camps(civ):
        doc = json.loads(next(v for k, v in parts.items() if k.upper().endswith(f"CIVTECHTREES/{civ}.JSON")))
        return {n["Node ID"] for n in doc["civ_techs_buildings"]
                if n["Use Type"] == "Building" and n["Node Status"] != "NotAvailable"}

    if find_civtechtrees(dat_path) is None:
        print("  skip  no CivTechTrees folder")
    else:
        MILL, LUMBER, MINING, DOCK = 68, 562, 584, 45
        for civ, has, lacks in (("BRITONS", {2556, 1889}, {MILL, LUMBER, MINING}),
                                ("FRANKS", {1734, LUMBER, MINING}, {MILL}),
                                ("GOTHS", {1808, KREPOST, MILL}, {LUMBER, MINING})):
            got = camps(civ)
            check(f"the F2 tree over {civ.title()}: {sorted(has)}, not {sorted(lacks)}",
                  has <= got and not lacks & got, (sorted(has - got), sorted(lacks & got)))

print("\nPASS" if not failures else "\nFAIL", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
