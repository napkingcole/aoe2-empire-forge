#!/usr/bin/env python3
"""The civ share page's summary (#57).

One summary feeds the page, the Markdown and the plain text, so they can't
disagree.  Bonus, unique-tech and team-bonus wording is the in-game wording.
The tech tree lists standard nodes a civ is missing (most civs have them) and
regional ones it has — nobody "misses" an Eagle Warrior.  The endpoint takes
an Empire Forge file, a Builder draft or a KM file.

    venv/bin/python tests/test_civ_summary.py
"""
import contextlib
import copy
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import civ_summary as cs                                    # noqa: E402
from civ_schema import FORMAT_KEY, to_draft                 # noqa: E402

failures = 0


def check(label, cond, extra=""):
    global failures
    if cond:
        print(f"  ok   {label}")
    else:
        failures += 1
        print(f"  FAIL {label}" + (f" — {extra}" if extra else ""))


TECHTREE = json.loads((ROOT / "static/aoe2techtree/data/trees/FULL.json").read_text(encoding="utf-8"))
UU_CATALOG = [{"km_idx": 3, "name": "Teutonic Knight", "icon": "/resources/uniticons/045_50730.png",
               "training_cost": "85F 30G", "elite_upgrade": {"cost": {"food": 950, "gold": 500}, "time": 50},
               "stats": {"ranged": False,
                         "base": {"hp": 90, "attack": 14, "bonuses": [["buildings", 4]]},
                         "elite": {"hp": 110, "attack": 17}}}]
STANDARD = {"units": [83, 74, 75, 77, 473, 567, 93, 358, 359, 4, 24, 492, 7, 6, 448, 546, 441, 38, 283],
            "buildings": [12, 87, 101, 49, 45, 82, 104, 109, 70, 68, 562, 584, 103, 209, 84],
            "techs": [101, 102, 103]}
CIV = {"format": FORMAT_KEY, "schema_version": 2, "alias": "Testers", "tagline": "Infantry",
       "description": "A civ for tests.",
       "bonuses": [{"id": 4, "multiplier": 1}, {"id": 14, "multiplier": 2}],
       "custom_bonuses": [{"target": {"type": "civ"}, "effects": [{"attr": "pop_cap", "op": "add", "value": 10}]}],
       "team_bonuses": [{"id": 82, "multiplier": 1}],
       "unique_unit": {"km_idx": 3, "name": "Iron Knight", "overrides": {"hp_base": 100}},
       "castle_ut": {"mode": "custom", "name": "Steel Wargear", "description": "Upgrades wargear.",
                     "effects": [{"id": 1, "multiplier": 1}]},
       "imperial_ut": {"mode": "custom", "name": "Hard Steel (Infantry +2 armor)", "description": "",
                       "effects": [{"id": 1, "multiplier": 1}]},
       "hero_unit": {"base_unit_id": 1966, "name": "Palintonon", "description": "A hero."},
       "tree": STANDARD}
names = json.loads((ROOT / "bonus_names.json").read_text(encoding="utf-8"))
team = json.loads((ROOT / "team_bonus_names.json").read_text(encoding="utf-8"))

print("=== summary ===")
s = cs.summarize(copy.deepcopy(CIV), UU_CATALOG, TECHTREE)
check("name and tagline", s["name"] == "Testers" and s["tagline"] == "Infantry civilization")
check("bonus text is the in-game text, with the multiplier",
      s["civ_bonuses"][:2] == [names["4"], names["14"] + " [x2]"], f"{s['civ_bonuses'][:2]}")
check("custom bonus cards are included", "+10 population limit" in s["civ_bonuses"])
check("team bonus text", s["team_bonuses"] == [team["82"]])
u = s["unique_unit"]
check("UU: the player's name, the base unit noted", u["name"] == "Iron Knight" and u["base_name"] == "Teutonic Knight")
hp = next(r for r in u["stats"] if r["label"] == "HP")
check("an overridden stat shows the new value, marked", hp["base"] == 100 and hp["elite"] == 110 and hp["changed"])
check("elite upgrade cost from the game", u["elite_upgrade"] == "950 food, 500 gold, 50s", u["elite_upgrade"])
check("unique techs in the game's form",
      [t["text"] for t in s["unique_techs"]] == ["Steel Wargear (Upgrades wargear)", "Hard Steel (Infantry +2 armor)"],
      f"{[t['text'] for t in s['unique_techs']]}")
check("hero", s["hero"] == {"name": "Palintonon", "description": "A hero."})
check("no second unique unit, none shown", s["second_unique_unit"] is None)
two = cs.summarize(dict(copy.deepcopy(CIV), second_uu={"km_idx": 31, "name": "Druzhina",
                                                     "overrides": {"hp_base": 123}}),
                   UU_CATALOG + [{"km_idx": 31, "name": "Konnik", "stats": {"base": {"hp": 100}, "elite": {"hp": 120}}}],
                   TECHTREE)
u2 = two["second_unique_unit"] or {}
check("a second unique unit: its name, base and overridden stats",
      u2.get("name") == "Druzhina" and u2.get("base_name") == "Konnik"
      and next(r for r in u2["stats"] if r["label"] == "HP")["base"] == 123, u2)
check("...and in the text copy", "Druzhina" in cs.to_text(two) and "UNIQUE UNITS" in cs.to_text(two))

print("\n=== tech tree ===")
tt = {b["building"]: b for b in s["tech_tree"]["buildings"]}
barracks_missing = tt.get("Barracks", {}).get("missing", [])
check("regional units aren't 'missing' (no Eagle Warrior, no Fire Lancer)",
      not ({"Eagle Scout", "Fire Lancer", "Champi Scout"} & set(barracks_missing)), f"{barracks_missing}")
check("a standard tech the civ lacks is missing (Gambesons)", "Gambesons" in barracks_missing, f"{barracks_missing}")
regional = cs.summarize(dict(copy.deepcopy(CIV), tree={**STANDARD, "units": STANDARD["units"] + [1132, 1134]}),
                        UU_CATALOG, TECHTREE)
stable = {b["building"]: b for b in regional["tech_tree"]["buildings"]}.get("Stable", {})
check("a regional unit the civ has is an extra (Battle Elephant)", "Battle Elephant" in stable.get("extras", []),
      f"{stable}")
mule = cs.summarize(dict(copy.deepcopy(CIV), tree={**STANDARD, "buildings": [b for b in STANDARD["buildings"]
                                                                            if b not in (562, 584)] + [1808]}),
                    UU_CATALOG, TECHTREE)
check("camps a Mule Cart replaces aren't listed as missing",
      not ({"Lumber Camp", "Mining Camp"} & set(mule["tech_tree"]["missing_buildings"])),
      f"{mule['tech_tree']['missing_buildings']}")

print("\n=== copy formats ===")
md, txt = cs.to_markdown(s), cs.to_text(s)
check("Markdown has the title and sections",
      md.startswith("# Testers") and "## Civilization bonuses" and "## Unique unit" in md and "## Tech tree" in md)
check("Markdown marks changed stats", "HP 100/110*" in md, md[md.find("Stats"):md.find("Stats") + 80])
check("plain text has no Markdown markup", "#" not in txt.split("\n")[0] and "**" not in txt)
check("both say the same bonuses", all(b in md and b in txt for b in s["civ_bonuses"]))

print("\n=== endpoint: three shapes in, one summary out ===")
with contextlib.redirect_stdout(io.StringIO()):
    import app as A
c = A.app.test_client()
A._uu_catalog_entries = lambda: UU_CATALOG            # keep the test DAT-free
for label, body in (("Empire Forge file", copy.deepcopy(CIV)),
                    ("Builder draft", to_draft(copy.deepcopy(CIV)))):
    r = c.post("/api/civ/summary", json={"civ": body})
    d = r.get_json()
    check(f"{label}: 200 with summary, markdown and text",
          r.status_code == 200 and d["summary"]["name"] == "Testers" and d["markdown"] and d["text"],
          f"{r.status_code} {d.get('error')}")
km_files = [f for f in sorted((ROOT / "my_civs").glob("*.json"))
            if "format" not in json.loads(f.read_text(encoding="utf-8"))]
if km_files:
    km = json.loads(km_files[0].read_text(encoding="utf-8"))
    r = c.post("/api/civ/summary", json={"civ": km})
    d = r.get_json()
    check(f"KM file ({km_files[0].name}): 200 with bonuses",
          r.status_code == 200 and d["summary"]["civ_bonuses"], f"{r.status_code} {d.get('error')}")
else:
    print("  skip  no KM-format civ in my_civs/")
print("\n=== edits and options reach the copies (/api/civ/render) ===")
shared = dict(copy.deepcopy(CIV), share_description="Raiders of the test suite.")
summ = c.post("/api/civ/summary", json={"civ": shared}).get_json()["summary"]
check("the Builder's Share description is the card's description",
      summ["description"] == "Raiders of the test suite.", summ["description"])
check("...and Share description survives a save round-trip",
      __import__("civ_schema").from_draft(to_draft(shared)).get("share_description") == "Raiders of the test suite.")
edited = dict(summ, civ_bonuses=["Retyped bonus"], unique_techs=[{"text": "Retyped tech"}],
              show_tech_tree=False, show_description=False)
out = c.post("/api/civ/render", json={"summary": edited}).get_json()
check("retyped lists are what gets copied", "- Retyped bonus" in out["markdown"] and "• Retyped tech" in out["text"],
      out["markdown"][:200])
check("hidden tech tree and description stay out", "Tech tree" not in out["markdown"]
      and "Raiders of the test suite" not in out["markdown"])
check("Show unit stats off: no stats, cost or traits in the copy",
      "Stats" not in c.post("/api/civ/render", json={"summary": dict(summ, show_unit_stats=False)}).get_json()["markdown"])

print("\n=== Save civ with this description ===")
ef = copy.deepcopy(CIV)
d = c.post("/api/civ/summary", json={"civ": ef}).get_json()
check("an Empire Forge file comes back exactly as sent, not converted",
      d["civ_file"] == ef and d["converted"] is False)
d = c.post("/api/civ/summary", json={"civ": to_draft(copy.deepcopy(CIV))}).get_json()
check("a Builder draft comes back as an Empire Forge file, flagged converted",
      d["converted"] is True and d["civ_file"].get("format") == FORMAT_KEY and d["civ_file"]["alias"] == "Testers")
check("a bad render request is a 400", c.post("/api/civ/render", json={"summary": 3}).status_code == 400)
check("no build route reads Share description",
      not any("share_description" in (ROOT / f).read_text(encoding="utf-8")
              for f in ("build_all.py", "wizard_build.py", "civ_appender.py", "build_civ.py")))
r = c.post("/api/civ/summary", json={"civ": "nonsense"})
check("not a civ: 400 with a message, not a 500", r.status_code == 400 and r.get_json().get("error"))
r = c.get("/civ/view")
check("the page renders", r.status_code == 200 and b"View a Civilization" in r.data)

print("\n=== its own units (#153) ===")
own = {"format": FORMAT_KEY, "alias": "Units", "starting_scout": 38,
       "unit_edits": {"569": {"name": "Holy Knight", "hp": 200, "attack": 16},
                      "38": {"name": "Outrider", "charge_pool": 20},
                      "93": {"needs": 22},                                    # a need: the tree's, not a unit
                      "1962": {"attack": 12, "form": {"attack": 9}}},
       "added_lines": [{"id": 1, "building": 12, "base": 361,
                        "tiers": [{"age": 2}, {"age": 3, "base": 692, "name": "Raider"}]}]}
# The page passes the game's names; the tree's cover only its own nodes.
game_names = {361: "Norse Warrior", 1962: "War Chariot (Focus Fire)"}.get
us = cs.summarize(own, [], TECHTREE, game_names)["units"]
names = [u["name"] for u in us]
check("a renamed, changed Paladin, with what was set", any(u["name"] == "Holy Knight" and u["base_name"] == "Paladin"
      and u["stats"] == ["HP 200", "Attack 16"] for u in us), us)
check("the starting unit is its renamed entry, said once", names.count("Outrider") == 1 and any(
      u["name"] == "Outrider" and "the starting unit" in u["note"] and "Charge attack +20" in u["stats"] for u in us), us)
check("a need alone isn't a unit change", not any("Spearman" in (u["name"] + u["base_name"]) for u in us), names)
check("the other form's numbers", any(u["name"] == "War Chariot (Focus Fire)" and "other form: Attack 9" in u["stats"]
      for u in us), us)
check("an added line, tier by tier, at its building", any(u["name"] == "Norse Warrior (Feudal) → Raider (Castle)"
      and u["note"].startswith("Barracks") for u in us), us)
md = cs.to_markdown(cs.summarize(own, [], TECHTREE))
check("...in the Markdown too", "## Units" in md and "**Holy Knight** (Paladin)" in md, md[md.find("## Units"):][:200])
check("a civ with none has no section", cs.summarize({"format": FORMAT_KEY, "alias": "Plain"}, [], TECHTREE)["units"] == [])

print("\n=== also trained at, and the building art ===")
also = cs.summarize({"format": FORMAT_KEY, "alias": "Also", "building_ages": [2, 2, 4, 4],
                     "unit_edits": {"38": {"also_at": [12]}, "74": {"also_at": [104]}},
                     "added_lines": [{"id": 1, "building": 104, "base": 38, "also_at": [87],
                                      "tiers": [{"age": 3, "name": "Templar"}]}]}, [], TECHTREE)
au = {u["name"]: u["note"] for u in also["units"]}
check("a tree unit with nothing but another building is listed, with its whole line",
      "also trained at the Barracks (the whole Knight line)" in au.get("Knight", ""), au)
check("...at the Monastery it counts as a Monk", "also trained at the Monastery, counts as a Monk" in au.get("Militia", ""), au)
check("an added line says where else", any("also trained at the Archery Range" in n for n in au.values()), au)
check("a custom Building Age Art in words",
      also["building_ages"].startswith("Buildings wear Feudal Age art in the Dark Age"), also["building_ages"])

print()
print("FAIL" if failures else "PASS", f"({failures} failure(s))")
sys.exit(1 if failures else 0)
