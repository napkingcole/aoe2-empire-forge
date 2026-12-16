"""Units the player adds to a building on the tech tree page ("+ Add Unit").

A line is 1-4 tiers.  Every tier is a fresh copy of the same base unit,
appended to every civ (as km_custom_uu does for a custom UU) and enabled only
for the civ that added it:

  * tier 1 is made available by a hidden, civ-owned tech at its age;
  * each later tier has its own upgrade button at the building (EC_UPGRADE from
    the tier before), and only that: the vanilla upgrades leave it alone.  An
    earlier version also hung each tier on its AI role's vanilla upgrade
    (Pikeman upgraded the Guard line), since the game's AI researches upgrades
    only by name; in game that confused the player, who expects Pikeman to be
    about Spearmen (2026-11-09).  So an AI playing the civ trains tier 1 and
    never upgrades it.
  * all tiers share one (building, button) slot — EC_UPGRADE redirects the
    train button only then (quirk 3) — the building's first free column (1-4;
    the fifth column is the building's own commands, the rally point), with the
    upgrade one row below when that is free, else in any free tech slot.

Stats: a tier's edit carries to every later tier that doesn't set that field
itself, so an upgrade never makes a unit worse.  Names come from the mod-wide
editor string block (civ_appender._editor_sid).

Built inside apply_civ BEFORE the bonus cards, so class-targeted and "Trained
at" cards reach the new units.  The AI half (joining the role's unit line in
unitlines.json) is patch_unitline_roles, run by build_all.dat_json_files; the
F2 tree nodes are build_civ._added_line_nodes.
"""
from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path

from genieutils.effect import Effect, EffectCommand
from genieutils.tech import ResearchLocation, ResearchResourceCost
from genieutils.unit import TrainLocation

EC_ENABLE, EC_UPGRADE = 2, 3
AGE_TECHS = {1: 104, 2: 101, 3: 102, 4: 103}   # Dark (fires at the start) .. Imperial Age

# The game's own building upgrades a tree "+" offers under a building (#141).
# Revetments is in the DAT, unused: effect 580 upgrades Palisade Wall (72) to
# Fortified Palisade Wall (119, double the HP) and doubles the Palisade Gates'
# HP, and its name, button label and tooltip are game strings (7164, 8164,
# 28164) on tech 525, a slot DE left behind.  Researched at the Town Center;
# the price is the user's (2026-11-25), Fortified Wall's research time.
#
# The gates become Fort Gates instead of doubling (the user, 2026-11-28): the
# game's 16 Palisade Gate parts (789-804: four directions of stack, open and
# closed pieces and head) match its 16 Fort Gate parts (2679-2694) one for one,
# with the same footprint, armour, build time and building animation.  The
# Fort Gate's 3250 HP is set to 500 and its 40 stone to the Palisade Gate's
# price; it has a name in the game (21298) but no button label or tooltip.
#
# Fort Walls comes after it (the user, 2026-12-01): the game's unused Fort Wall
# (2678, palisades stacked three high) trains from the same Villager slot, so
# the upgrade moves the button as Revetments' does.  There is no tech, effect
# or tooltip for it in the DAT, so ours are our own.  Its numbers step up from
# the Fortified Palisade Wall as City Walls (bonus 400) does from the
# Fortified Wall: HP +60% (300 -> 480; 3000 -> 4800), armour +1/3 (2/5 -> 3/7;
# 12 -> 16), and the Fort Gates +60% (500 -> 800).  Its price is City Walls'
# 350 in food and wood, a piece costs 5 wood for walls built late, and its
# research time is City Walls' (Fortified Wall's, 50 s).  Castle Age, so
# it comes right after Revetments' Feudal (the user, 2026-12-01).
BUILDING_UPGRADES: dict[str, dict] = {
    "revetments": {"from": 72, "to": 119, "template": 525, "effect": 580, "at": 109,
                   "name": "Fortified Palisade Wall", "tech": "Revetments",
                   "age": 2, "cost": {"food": 150, "wood": 100}, "time": 40,
                   "gates": {"from": 789, "to": 2679, "parts": 16, "hp": 500, "name": "Fort Gate"},
                   "summary": "every Palisade Wall becomes a Fortified Palisade Wall (twice the HP), and "
                              "every Palisade Gate a Fort Gate (500 HP, a Palisade Gate's price)"},
    "fort_walls": {"from": 119, "to": 2678, "after": "revetments", "at": 109,
                   "name": "Fort Wall", "tech": "Fort Walls",
                   "age": 3, "cost": {"food": 200, "wood": 150}, "time": 50,
                   "upgrades": (72, 119),
                   "wall": {"hp": 480, "armour": {4: 3, 3: 7, 31: 3}, "cost": {"wood": 5},
                            "help": "Wooden wall stacked three high: strong, and still built from wood."},
                   "gate_hp": {"from": 2679, "parts": 16, "hp": 800},
                   "hover": "Upgrades your Fortified Palisade Walls to Fort Walls, stacked three high "
                            "(480 HP), and makes your Fort Gates stronger (800 HP).",
                   "summary": "every Fortified Palisade Wall becomes a Fort Wall (480 HP, 3/7 armour, "
                              "5 wood a piece), and every Fort Gate goes to 800 HP. Needs Revetments"},
    # The game's unused City Wall (cards 239 and 400 until 2.8.0, which move
    # here): researched at the University after Fortified Wall (194), on the
    # button that frees; civ_appender.city_wall_commands readies the wall and
    # its 16 gate pieces and upgrades both tiers into them.
    "city_walls": {"from": 155, "to": 370, "at": 209, "needs": 194, "button_of": 194, "city_walls": True,
                   "name": "City Wall", "tech": "City Walls",
                   "age": 4, "cost": {"stone": 350}, "time": 50,
                   "hover": "Upgrades your Stone and Fortified Walls and Gates to City Walls and Gates "
                            "(4800 HP, 16 armour).",
                   "summary": "every Stone and Fortified Wall becomes a City Wall (4800 HP, 16/16 armour, "
                              "5 stone a piece), and every gate a City Gate. Needs Fortified Wall"},
}
# Tech ids a custom bonus card names these upgrades by (#173): their techs
# are made at build time (civ_overrides._apply_building_upgrades), after the
# cards, so a card carries a placeholder that civ_overrides.retarget_upgrade_cards
# swaps for this civ's own tech, or drops when the tree has no such upgrade.
# Past every tech id the game ships, and inside an effect command's 16 bits.
UPGRADE_CARD_TECHS = {"revetments": 32001, "fort_walls": 32002, "city_walls": 32003}
_AGE_OF_TECH = {v: k for k, v in AGE_TECHS.items()}
ELITE_UPGRADE_ICON = 105                         # the gold medal every elite UU tech uses
# An upgrade's default cost and time when the role has no vanilla upgrade at
# that age: the Militia line's (Man-at-Arms, Long Swordsman, Two-Handed
# Swordsman), the most ordinary upgrades in the game.
_DEFAULT_UPGRADE = {1: ({0: 75, 3: 25}, 30), 2: ({0: 100, 3: 40}, 40), 3: ({0: 150, 3: 65}, 40), 4: ({0: 200, 3: 100}, 45)}
_RES = {"food": 0, "wood": 1, "stone": 2, "gold": 3}
# Train buttons a line may take, page 1 then page 2; its upgrade goes +5.  No
# vanilla unit or tech uses the fifth column at the Barracks, Archery Range or
# Stable (DAT survey 2026-11-09): it is the building's commands — a Knight put
# on button 5 answered the rally point's hotkey in game.  15 (35 on page 2)
# is the page button once the building has a second page (the user,
# 2026-11-13): a Castle with a second unique unit always has one, and an Elite
# Petard's upgrade landed there.
_TRAIN_BUTTONS = (1, 2, 3, 4, 21, 22, 23, 24)
_RESERVED = {5, 10, 15, 25, 30, 35}
_ANY_BUTTONS = tuple(b for b in (*range(1, 16), *range(21, 36)) if b not in _RESERVED)


# ── The AI's unit lines (unitlines.json) ─────────────────────────────────────

_LINES_CACHE: dict = {}


def game_unit_lines(dat_path=None) -> list[dict]:
    """unitlines.json's UnitLines, from beside `dat_path` (default: the DAT
    being built) — [] if there is none."""
    import dat_reader
    from build_civ import _find_adjacent_json
    if dat_path is None:
        dat_path = dat_reader.last_loaded
    key = str(dat_path)
    if key not in _LINES_CACHE:
        lines: list = []
        if dat_path is not None:
            path = _find_adjacent_json(Path(dat_path), "unitlines.json")
            try:
                if path is not None and path.exists():
                    lines = json.loads(path.read_text(encoding="utf-8")).get("UnitLines", [])
            except (OSError, ValueError):
                lines = []
        _LINES_CACHE.clear()
        _LINES_CACHE[key] = lines
    return _LINES_CACHE[key]


# ── The unit picker's catalog ────────────────────────────────────────────────

NAVAL_CLASSES = (2, 20, 21, 22)      # trade cog, transport, fishing ship, warship
_CIVILIAN, _ANIMAL = 4, 10
# Class 61: horses, camels and alpacas, and the scenario Repairers, villagers
# that can fight in the DAT, which the picker offered as scenario units (the
# user, 2026-11-11).
_LIVESTOCK = 61
CATALOG_GROUPS = ("standard", "regional", "unique", "chronicles", "scenario", "hero")


def _tree_availability(dat_path) -> tuple[dict[int, set[str]], dict[str, str], set[int], dict[int, str]]:
    """From the player's own files: unit id -> the civs whose tree has it
    (CivTechTrees/*.json), civ -> era ("base", "antiquity") and the unique
    units civilizations.json names, with the civ each belongs to."""
    from build_civ import _find_adjacent_json
    avail: dict[int, set[str]] = {}
    era: dict[str, str] = {}
    uus: dict[int, str] = {}
    civs_json = _find_adjacent_json(Path(dat_path), "civilizations.json")
    try:
        for c in json.loads(civs_json.read_text(encoding="utf-8"))["civilization_list"]:
            name = c.get("tech_tree_name") or c.get("internal_name")
            if not name or c.get("internal_name") == "Gaia":
                continue
            era[name.upper()] = c.get("era") or "base"
            for k in ("unique_unit_id", "elite_unique_unit_id"):
                if isinstance(c.get(k), int) and c[k] >= 0:
                    uus[c[k]] = name.upper()
    except (AttributeError, OSError, ValueError, KeyError):
        pass
    folder = civs_json.parent / "CivTechTrees" if civs_json is not None else None
    for f in sorted(folder.glob("*.json")) if folder is not None and folder.is_dir() else ():
        civ = f.stem.upper()
        try:
            nodes = json.loads(f.read_text(encoding="utf-8")).get("civ_techs_units") or []
        except (OSError, ValueError):
            continue
        for n in nodes:
            if n.get("Use Type") == "Unit" and n.get("Node Status") != "NotAvailable":
                avail.setdefault(int(n["Node ID"]), set()).add(civ)
    return avail, era, set(uus), uus


_CHRONICLES_STRINGS: dict = {}


def chronicles_strings() -> dict[int, str]:
    """The Chronicles units' names (405xxx), which live in the game's paphos
    key-value file rather than the main one _string_table reads."""
    from civ_appender import _STRING_LINE_RE, _strings_source
    src = _strings_source()
    key = str(src)
    if key not in _CHRONICLES_STRINGS:
        table: dict[int, str] = {}
        path = src.parent / "key-value-paphos-strings-utf8.txt" if src else None
        try:
            if path is not None and path.exists():
                with open(path, encoding="utf-8") as fh:
                    for line in fh:
                        m = _STRING_LINE_RE.match(line)
                        if m:
                            table[int(m.group(1))] = m.group(2)
        except OSError:
            pass
        _CHRONICLES_STRINGS.clear()
        _CHRONICLES_STRINGS[key] = table
    return _CHRONICLES_STRINGS[key]


def is_military(unit) -> bool:
    """A unit that fights (or converts and heals): what "+ Add Unit" offers."""
    from heroes import can_fight
    return bool(unit is not None and unit.type == 70 and unit.creatable is not None
                and unit.hit_points > 0 and unit.class_ not in (_CIVILIAN, _ANIMAL, _LIVESTOCK)
                and can_fight(unit))


def unit_catalog(dat, dat_path, name_of) -> list[dict]:
    """Every military unit a line can copy, one per name, grouped for the
    picker: standard (most civs have it), regional (a few), unique (one civ, or
    a civ's unique unit), chronicles (only the Chronicles civs), scenario (no
    civ trains it) and hero.  [{id, name, group, cls, at, naval}]"""
    from heroes import is_hero
    avail, era, uus, uu_civ = _tree_availability(dat_path)
    chron = chronicles_strings()
    base_civs = {c for c, e in era.items() if e == "base"} or set().union(*avail.values()) if avail else set()
    half = max(2, len(base_civs) // 2)
    units = dat.civs[0].units
    rows = []
    for uid, u in enumerate(units):
        if not is_military(u):
            continue
        name = name_of(u)
        if not name:
            continue
        at = sorted({tl.unit_id for tl in u.creatable.train_locations if tl.unit_id >= 0})
        civs = avail.get(uid, set())
        if is_hero(u):
            group = "hero"
        elif uid in uus:
            group = "chronicles" if era.get(uu_civ[uid]) == "antiquity" else "unique"
        elif civs:
            mine = civs & base_civs
            group = ("chronicles" if not mine else "standard" if len(mine) >= half
                     else "unique" if len(mine) == 1 else "regional")
        elif u.hide_in_editor:
            continue            # campaign-only copies ("Alexander's Peltast")
        elif u.language_dll_name in chron:
            group = "chronicles"    # its name is in the Chronicles strings (mercenaries)
        else:
            group = "scenario"      # no civ trains it: War Dog, Ninja, Xolotl Warrior
        rows.append({"id": uid, "name": name, "group": group, "cls": u.class_, "at": at,
                     "naval": u.class_ in NAVAL_CLASSES, "in_tree": bool(civs),
                     "icon": u.icon_id})
    # One per name: a tree's unit before a copy of it, then the lowest id.
    rows.sort(key=lambda r: (r["name"].casefold(), not r["in_tree"], r["id"]))
    out, seen = [], set()
    for r in rows:
        if r["name"].casefold() in seen:
            continue
        seen.add(r["name"].casefold())
        out.append(r)
    return out + chronicles_versions(dat, out, seen)


def chronicles_versions(dat, rows: list[dict], seen: set) -> list[dict]:
    """The Chronicles civs' own versions of the game's units, as units of their
    own for a line (#145): the Achaemenids' Bowman is the Archer's slot with
    their art and name (the same stats), offered until now only as a Look on
    the Archer.  A line with `skin` copies the unit and wears that civ's
    version of it, tier by tier (Bowman, Laminated Bowman, Recurve Bowman).
    A version under the unit's own name (their Mangonel) is named for its civ."""
    from civ_appender import _CHRONICLES_CIVS, unit_skins
    out = []
    for r in rows:
        if r["group"] not in ("standard", "regional", "unique"):
            continue
        for s in unit_skins(dat, r["id"]):
            if s["civ"] not in _CHRONICLES_CIVS:
                continue
            name = s["name"] if s["name"].casefold() not in seen else f"{s['name']} ({s['civ']})"
            seen.add(name.casefold())
            out.append({**r, "name": name, "group": "chronicles", "in_tree": False, "icon": s["icon_id"],
                        "skin": s["civ"], "civ_index": s["civ_index"]})
    return out


def suggested_upgrades(dat, frm: int, catalog: list[dict], tier: bool = False) -> list[dict]:
    """What the "+" under a vanilla unit offers first: the bonus cards' units
    past it (Royal Battle Elephant after the Elite Battle Elephant), with their
    stats, upgrade price and look, then the game's own upgrades out of it that
    only a few civs get (Houfnice, Imperial Camel Rider, Imperial Skirmisher),
    at their own price.  An upgrade the tree has a node for (Paladin) is left
    to that node — except for a `tier` of an added line, which has no node to
    leave it to (a copied Man-at-Arms is offered the Long Swordsman).
    [{base, name, edits?, appearance?, upgrade: {cost, time}, source}]"""
    from civ_appender import CARD_UPGRADE_UNITS, _display_name, _editor_nodes
    nodes = set(_editor_nodes()["units"])
    out = [{"base": frm, "name": c["name"], "edits": dict(c["edits"]),
            "appearance": c.get("appearance"), "upgrade": c["upgrade"], "source": "card"}
           for c in CARD_UPGRADE_UNITS.values() if c["from"] == frm]
    rows = {r["id"]: r for r in catalog if not r.get("skin")}   # a Chronicles version shares its id (#145)
    res = {0: "food", 1: "wood", 2: "stone", 3: "gold"}
    replacements = real_replacements(dat, catalog)
    seen = {frm}
    for t in dat.techs:
        loc = next((rl for rl in t.research_locations if rl.location_id >= 0), None)
        if loc is None or not 0 <= t.effect_id < len(dat.effects):
            continue
        for c in dat.effects[t.effect_id].effect_commands:
            to = int(c.b)
            if c.type != EC_UPGRADE or int(c.a) != frm or to in seen:
                continue
            rep = next((r for r in replacements if r["base"] == to), None)
            if rep is not None:
                seen.add(to)
                out.append(dict(rep))       # the game's own unit in the line's place
                continue
            row = rows.get(to)
            if row is None or (to in nodes and not tier):
                continue
            seen.add(to)
            out.append({"base": to, "name": row["name"], "source": "game",
                        "tech": _display_name(t.language_dll_name, t.name) or t.name,
                        "upgrade": {"cost": {res[rc.type]: int(rc.amount) for rc in t.resource_costs
                                             if rc.type in res and rc.amount > 0},
                                    "time": loc.research_time}})
    return out


# The game's own units a civ can add from the tree, beyond the layout's nodes:
# the ones a card used to unlock (regional units locked to their owner civ, the
# KM catalog's), and the two only a team bonus gave.  Each is [base, elite?].
# Replacements (Legionary, Savar, Scythian Horse Archer) are not here: they
# take a line's place rather than adding one.
_TEAM_BONUS_UNITS = ((1010, 1012), (882,))       # Genitour, Condottiero


def real_unit_lines() -> list[tuple[int, ...]]:
    from civ_appender import KM_UNIT_CARDS, _UNLOCK_UNIT_BONUSES
    out = [tuple(spec["units"]) for spec in _UNLOCK_UNIT_BONUSES.values() if not spec.get("replaces")
           and not {1793, 1813} & set(spec["units"])]
    out += [tuple(ids) for ids in KM_UNIT_CARDS.values()]
    return out + list(_TEAM_BONUS_UNITS)


def _make_avail_age(dat, unit: int) -> int:
    """The age a unit becomes available in: its make-avail tech's age
    requirement (101-103 → 2-4), else Dark."""
    ages = {101: 2, 102: 3, 103: 4}
    for t in dat.techs:
        if 0 <= t.effect_id < len(dat.effects) and any(
                c.type == EC_ENABLE and int(c.a) == unit and int(c.b) != 0
                for c in dat.effects[t.effect_id].effect_commands):
            got = [ages[r] for r in t.required_techs if r in ages]
            if got:
                return max(got)
    return 1


def real_units(dat, building: int | None, catalog: list[dict]) -> list[dict]:
    """The "+" at a building offers first the game's own units it can train
    there that only a card or a team bonus used to give (Missionary at the
    Monastery, Genitour at the Archery Range): added as themselves, with their
    own Elite upgrade, not as a copy.  `building` None: every building's, one
    entry per building a unit trains at (the Temple Guard has two).
    [{base, elite, units, name, age, building, ...row}]"""
    from civ_appender import unit_label
    rows = {r["id"]: r for r in catalog if not r.get("skin")}   # a Chronicles version shares its id (#145)
    out = []
    for ids in real_unit_lines():
        u = dat.civs[0].units[ids[0]]
        if u is None or u.creatable is None:
            continue
        at = list(dict.fromkeys(tl.unit_id for tl in u.creatable.train_locations if tl.unit_id >= 0))
        for b in at if building is None else [building] if building in at else []:
            row = dict(rows.get(ids[0]) or {"id": ids[0], "icon": u.icon_id,
                                            "name": unit_label(dat, 0, ids[0]).split(" (", 1)[-1][:-1]})
            row.update(base=ids[0], elite=ids[1] if len(ids) > 1 else None, units=list(ids),
                       age=_make_avail_age(dat, ids[0]), building=b, source="real",
                       elite_icon=(dat.civs[0].units[ids[1]].icon_id if len(ids) > 1 else None),
                       elite_name=((rows.get(ids[1]) or {}).get("name")
                                   or unit_label(dat, 0, ids[1]).split(" (", 1)[-1][:-1]) if len(ids) > 1 else None)
            out.append(row)
    return sorted(out, key=lambda r: (r["building"], r["age"], r["name"]))


def real_replacements(dat, catalog: list[dict]) -> list[dict]:
    """The game's own units that take a line's place (civ_appender.
    LINE_REPLACEMENTS): the Savar for the Paladin, the Scythian Horse Archer
    for the Cavalry Archer line (the Dock's siege ship variants are nodes of
    their own since 2.8.0, not replacements).  The tree
    draws the unit on the replaced node, and offers it from that node's
    "Replace" and from the "+" under the unit before it.  [{card, base, units,
    replaces, line, building, name, names, icons, source: "real"}]"""
    from civ_appender import LINE_REPLACEMENTS, unit_label
    rows = {r["id"]: r for r in catalog if not r.get("skin")}   # a Chronicles version shares its id (#145)
    name = lambda u: (rows.get(u) or {}).get("name") or unit_label(dat, 0, u).split(" (", 1)[-1][:-1]  # noqa: E731
    out = []
    for bid, spec in LINE_REPLACEMENTS.items():
        units = list(spec["units"])
        u = dat.civs[0].units[units[0]]
        if u is None or u.creatable is None or not u.creatable.train_locations:
            continue
        out.append({"card": bid, "base": units[0], "units": units, "replaces": list(spec["replaces"]),
                    "line": bool(spec.get("line")), "building": u.creatable.train_locations[0].unit_id,
                    "name": name(units[0]), "icon": u.icon_id, "source": "real",
                    "names": {str(x): name(x) for x in units},
                    "icons": {str(x): dat.civs[0].units[x].icon_id for x in units}})
    return out


def default_role(unit_lines: list[dict], base: int) -> int | None:
    """The LineID of the AI line holding the base unit, or None."""
    return next((int(l["LineID"]) for l in unit_lines
                 if base in (l.get("IDChain") or []) and "LineID" in l), None)


def role_chain(unit_lines: list[dict], role: int | None) -> list[int]:
    return next((list(l.get("IDChain") or []) for l in unit_lines
                 if role is not None and l.get("LineID") == role), [])


def role_upgrades(dat, chain: list[int]) -> dict[int, int]:
    """{age: tech} — the role's first upgrade in each age (Pikeman -> 3,
    Halberdier -> 4).  See role_upgrades_by_age."""
    return {age: tids[0] for age, tids in role_upgrades_by_age(dat, chain).items()}


def role_upgrades_by_age(dat, chain: list[int], after: int | None = None) -> dict[int, list[int]]:
    """{age: [techs]} — the global, researchable techs upgrading one unit of the
    role's line to another, by the age they need, in line order: Imperial is
    [Cavalier, Paladin] for the knight line.  `after` (a unit of the line)
    keeps only the upgrades past it, for an extension's defaults."""
    members = set(chain)
    pos = {u: i for i, u in enumerate(chain)}
    found: dict[int, list[tuple[int, int]]] = {}
    for tid, t in enumerate(dat.techs):
        if t.civ != -1 or not any(rl.location_id >= 0 for rl in t.research_locations):
            continue
        if not 0 <= t.effect_id < len(dat.effects):
            continue
        into = next((int(c.b) for c in dat.effects[t.effect_id].effect_commands
                     if c.type == EC_UPGRADE and int(c.a) in members and int(c.b) in members), None)
        if into is None or (after in pos and pos[into] <= pos[after]):
            continue
        age = next((_AGE_OF_TECH[r] for r in t.required_techs if r in _AGE_OF_TECH), None)
        if age is not None:
            found.setdefault(age, []).append((pos[into], tid))
    return {age: [tid for _, tid in sorted(v)] for age, v in found.items()}


# ── Names ────────────────────────────────────────────────────────────────────

# The Monk line's titles (the user, 2026-11-25): a holy man rises, he isn't
# made "Elite".  A new line from the Monk starts at the Acolyte; an upgrade
# after the Monk is the Enlightened Monk, then the Ascended Monk.
HOLY_LADDER = ("Acolyte", "Monk", "Enlightened Monk", "Ascended Monk")


def default_names(base_name: str, n: int) -> list[str]:
    """Tier 1 is the base's name; the last tier of two or more is "Elite …";
    tiers between are "Veteran …" (and "Heavy …" for a fourth).  A line of
    Monks climbs HOLY_LADDER from the Acolyte instead."""
    if base_name in HOLY_LADDER and n <= len(HOLY_LADDER):
        return list(HOLY_LADDER[:n])
    if n == 1:
        return [base_name]
    middle = ["Veteran", "Heavy"][: n - 2]
    return [base_name] + [f"{m} {base_name}" for m in middle] + [f"Elite {base_name}"]


_EXTEND_PREFIXES = ("Elite", "Imperial", "Royal", "Legendary")


def extension_names(from_name: str, n: int) -> list[str]:
    """Default names for tiers added after a vanilla unit: the next title it
    hasn't got — Halberdier -> Elite Halberdier, Elite Skirmisher -> Imperial
    Skirmisher (the game's own), then Royal, Legendary.  After a Monk, the
    next rungs of HOLY_LADDER."""
    if from_name in HOLY_LADDER:
        rest = list(HOLY_LADDER[HOLY_LADDER.index(from_name) + 1:])
        if len(rest) >= n:
            return rest[:n]
    words = from_name.split()
    stem = " ".join(w for w in words if w not in _EXTEND_PREFIXES) or from_name
    free = [p for p in _EXTEND_PREFIXES if p not in words]
    return [f"{p} {stem}" for p in free[:n]] + [f"{stem} {i}" for i in range(len(free) + 1, n + 1)]


def _will_own(dat, civ_index: int, civ_def: dict):
    """tid -> can this civ research it?  Global and its own techs, and the
    techs its unlock cards will copy for it: those are copied with the
    bonuses, after the lines are built, so a regional unit (the War Chariot)
    read as absent and its extension was skipped.  relink_card_techs points
    the lines at the copies afterwards."""
    from civ_appender import card_unlock_techs
    pending = card_unlock_techs(civ_def)
    return lambda tid: dat.techs[tid].civ in (-1, civ_index) or tid in pending   # noqa: E731


def _producer(dat, civ_index: int, unit: int, building: int, own=None) -> int | None:
    """The researchable tech upgrading INTO `unit` (Halberdier's tech for the
    Halberdier), preferring one at `building`."""
    own = own or (lambda tid: dat.techs[tid].civ in (-1, civ_index))   # noqa: E731
    found = []
    for tid, t in enumerate(dat.techs):
        if not own(tid) or not 0 <= t.effect_id < len(dat.effects):
            continue
        locs = [rl.location_id for rl in t.research_locations if rl.location_id >= 0]
        if locs and any(c.type == EC_UPGRADE and int(c.b) == unit
                        for c in dat.effects[t.effect_id].effect_commands):
            found.append((building not in locs, t.civ != civ_index, tid))
    return min(found)[2] if found else None


def _button_given(dat, tech: int) -> int | None:
    """The research button some civ's effect gives `tech` (type 8, mode 5), or None."""
    for e in dat.effects:
        for c in e.effect_commands:
            if c.type == 8 and int(c.a) == tech and int(c.b) == 5 and c.d > 0:
                return int(c.d)
    return None


def _earlier(dat, unit: int) -> list[int]:
    """Every unit the game upgrades into `unit`, all the way down (Militia,
    Man-at-Arms, Long Swordsman and Two-Handed Swordsman for the Champion).
    The game's own upgrades name each of them, never just the step before:
    Champion (264) converts 74, 75, 77 and 473; Imperial Skirmisher (655)
    7 and 6.  Naming only the step before left Battle Elephants trained
    before the Elite upgrade unconverted by an added Royal one (in game,
    2026-11-10)."""
    into: dict[int, set[int]] = {}
    for t in dat.techs:
        if 0 <= t.effect_id < len(dat.effects):
            for c in dat.effects[t.effect_id].effect_commands:
                if c.type == EC_UPGRADE and int(c.a) != int(c.b):
                    into.setdefault(int(c.b), set()).add(int(c.a))
    seen: list[int] = []
    todo = [unit]
    while todo:
        for a in sorted(into.get(todo.pop(), ())):
            if a != unit and a not in seen:
                seen.append(a)
                todo.append(a)
    return seen


def _upgrades(sources: list[int], to: int) -> list:
    """One EC_UPGRADE per source, each once, in order."""
    return [EffectCommand(type=EC_UPGRADE, a=a, b=to, c=-1, d=0.0)
            for a in dict.fromkeys(sources) if a != to]


def _unlocker(dat, civ_index: int, unit: int, own=None) -> int | None:
    """The tech that makes `unit` available (Bombard Cannon 188), for a unit
    no tech upgrades into.  The game's own Houfnice (787) requires it, so an
    extension can't be researched before the unit exists."""
    own = own or (lambda tid: dat.techs[tid].civ in (-1, civ_index))   # noqa: E731
    found = [(t.civ != civ_index, tid) for tid, t in enumerate(dat.techs)
             if own(tid) and 0 <= t.effect_id < len(dat.effects)
             and any(c.type == EC_ENABLE and int(c.a) == unit and int(c.b) == 1
                     for c in dat.effects[t.effect_id].effect_commands)]
    return min(found)[1] if found else None


def _later_upgrade(dat, civ_index: int, civ_def: dict, unit: int) -> int | None:
    """A tech this civ can still research that upgrades `unit` onward
    (Halberdier while extending the Pikeman): the line doesn't end there."""
    from civ_appender import _civ_present_units
    tt = dat.effects[dat.civs[civ_index].tech_tree_id]
    off = {int(c.d) for c in tt.effect_commands if c.type == 102}
    present = _civ_present_units(civ_def, dat, civ_index)
    own = _will_own(dat, civ_index, civ_def)
    for tid, t in enumerate(dat.techs):
        if not own(tid) or tid in off or not 0 <= t.effect_id < len(dat.effects):
            continue
        if not any(rl.location_id >= 0 for rl in t.research_locations):
            continue
        for c in dat.effects[t.effect_id].effect_commands:
            # Into a unit the tree has: an unticked Halberdier doesn't count.
            if c.type == EC_UPGRADE and int(c.a) == unit and int(c.b) in present:
                return tid
    return None


def _tooltip(dat, base: int, name: str, desc: str = "") -> str | None:
    """The base unit's own Castle tooltip, renamed, without its grey
    "Upgrades: ..." line (that names the base's line, not this one), and with
    the line's own description in place of the base's when it has one."""
    from build_civ import rich_unit_tooltip
    rich = rich_unit_tooltip(dat, base, name, desc)
    if rich is None:
        return None
    return "\\n".join(l for l in rich.split("\\n") if not l.startswith("<GREY>"))


def _plain_tooltip(name: str, desc: str = "") -> str:
    """For a base with no tooltip of its own to copy (a hero, Richard the
    Lionheart): the vanilla shape, whose tokens the engine fills from the unit
    — cost with resource icons, and the stat line, as in our copied ones."""
    return "\\n".join([f"Create <b>{name}<b> (<cost>)"] + ([desc] if desc else [])
                       + ["<hp> <attack> <armor> <piercearmor> <range>"])


# ── Building the lines ───────────────────────────────────────────────────────

def _upgrades_into_absent(dat, tech, present: set[int]) -> bool:
    """A unit upgrade (Heavy Camel, Elite Battle Elephant) whose units the civ
    has none of.  The tree page draws these as unit nodes, not tech nodes, so
    the tech list never says they are off."""
    if not 0 <= tech.effect_id < len(dat.effects):
        return False
    ups = [c for c in dat.effects[tech.effect_id].effect_commands if c.type == EC_UPGRADE]
    return bool(ups) and not any(int(c.b) in present or int(c.a) in present for c in ups)


_KREPOST, _DONJON = 1251, 1665


def _occupied(dat, civ_index: int, civ_def: dict, building: int) -> set[int]:
    """Buttons the civ already uses at `building`: its units' and the techs it
    can research there.  A tech the tree page draws counts only when the tree
    has it: opt-in techs (Heavy Camel, Elite Battle Elephant) are never switched
    off explicitly, and counting them kept the Stable's camel and elephant
    columns from a civ with neither."""
    from civ_appender import _civ_present_units, _editor_nodes, _tree_tech_ids
    units = dat.civs[civ_index].units
    used: set[int] = set()
    # An ally's team bonus can bring a unit in mid-game (the Italians'
    # Condottiero on Barracks 3, the Berbers' Genitour), whatever this civ's
    # tree says: a line put there overlapped it (#128).
    for line in _TEAM_BONUS_UNITS:
        u = units[line[0]] if line[0] < len(units) else None
        if u is not None and u.creatable is not None:
            used |= {tl.button_id for tl in u.creatable.train_locations if tl.unit_id == building}
    for uid in _civ_present_units(civ_def, dat, civ_index):
        u = units[uid] if 0 <= uid < len(units) else None
        if u is not None and u.creatable is not None:
            used |= {tl.button_id for tl in u.creatable.train_locations if tl.unit_id == building}
    # The Krepost's and Donjon's unique units arrive after the lines
    # (civ_appender._castle_twins copies the Castle's buttons): keep theirs free.
    if building in (_KREPOST, _DONJON):
        from civ_appender import SECOND_UU_BUTTON
        used |= {1, SECOND_UU_BUTTON}
    tt = dat.effects[dat.civs[civ_index].tech_tree_id]
    disabled = {int(c.d) for c in tt.effect_commands if c.type == 102}
    drawn, tree = _editor_nodes()["techs"], _tree_tech_ids(civ_def)
    present = _civ_present_units(civ_def, dat, civ_index)
    own = _will_own(dat, civ_index, civ_def)
    for tid, t in enumerate(dat.techs):
        if not own(tid) or tid in disabled:
            continue
        if tid in drawn and tree and tid not in tree and t.civ == -1:
            continue
        if _upgrades_into_absent(dat, t, present):
            continue
        used |= {rl.button_id for rl in t.research_locations if rl.location_id == building}
    return used


def _pick_buttons(used: set[int], tiers: int) -> tuple[int | None, int | None]:
    """(train button, upgrade button): the first free column, its upgrade one
    row below when that is free, else in any free slot."""
    train = next((b for b in (*_TRAIN_BUTTONS, *_ANY_BUTTONS) if b not in used), None)
    if train is None or tiers == 1:
        return train, None
    below = train + 5
    if below not in used and below not in _RESERVED:
        return train, below
    # The top row of each page is for units; an upgrade never goes there.
    return train, next((b for b in _ANY_BUTTONS
                        if b not in used and b != train and (b - 1) % 20 >= 5), None)


def _hotkey(grid: tuple, building: int, button: int, fallback: int) -> int:
    """The hotkey of whatever sits at that grid position (_grid_hotkeys)."""
    by_bldg, by_pos = grid
    pos = button - 20 if button > 20 else button
    return by_bldg.get((building, pos), by_pos.get(pos, fallback))


def tier_bases(line: dict) -> list[int]:
    """The unit each tier copies: its own `base`, else the tier before's (the
    line's base for tier 1).  Norse Warrior, Berserk, Elite Berserk."""
    out, cur = [], line["base"]
    for t in line["tiers"]:
        cur = t.get("base", cur)
        out.append(cur)
    return out


def _flowed_edits(tiers: list[dict], bases: list[int] | None = None) -> list[dict]:
    """Each tier's edits with every earlier tier's carried forward — within one
    unit: a tier that switches unit starts from that unit's own stats, so a
    Norse Warrior's +2 attack doesn't shape the Berserk after it."""
    out, carried = [], {}
    for i, t in enumerate(tiers):
        if bases and i and bases[i] != bases[i - 1]:
            carried = {}
        carried = {**carried, **(t.get("edits") or {})}
        out.append(dict(carried))
    return out


def _segments(bases: list[int]) -> list[tuple[int, int]]:
    """(start, length) of each run of tiers copying one unit."""
    out: list[tuple[int, int]] = []
    for i, b in enumerate(bases):
        if i and b == bases[i - 1]:
            out[-1] = (out[-1][0], out[-1][1] + 1)
        else:
            out.append((i, 1))
    return out


_ICON_CACHE: dict = {}


def _upgrade_icon(dat, unit_icon: int, role_tech: int | None) -> int:
    """An upgrade's icon (techs have their own icon set): the icon of a vanilla
    upgrade INTO a unit that looks like this tier (a Savar-looking tier gets the
    Savar's), else the role's vanilla upgrade at that age (Pikeman's), else the
    gold medal every elite unique-unit upgrade wears."""
    key = id(dat)
    if key not in _ICON_CACHE:
        units, by_look = dat.civs[0].units, {}
        for t in dat.techs:
            if not any(rl.location_id >= 0 for rl in t.research_locations):
                continue
            if not 0 <= t.effect_id < len(dat.effects):
                continue
            for c in dat.effects[t.effect_id].effect_commands:
                b = int(c.b)
                # Units only: building icons are another sheet, so the Guard
                # Tower's number is the Mangonel's (a built Mangonel line wore
                # a tower on its upgrade, 2026-11-18).
                if (c.type == EC_UPGRADE and 0 <= b < len(units) and units[b] is not None
                        and units[b].type != 80):
                    by_look.setdefault(units[b].icon_id, t.icon_id)
        _ICON_CACHE.clear()
        _ICON_CACHE[key] = by_look
    by_look = _ICON_CACHE[key]
    if unit_icon in by_look:
        return by_look[unit_icon]
    return dat.techs[role_tech].icon_id if role_tech is not None else ELITE_UPGRADE_ICON


def _write_edits(u, e: dict, graphics=None) -> None:
    from civ_overrides import write_armours, write_bonus_attacks, write_unit_cost, write_unit_stats
    stats = {k: v for k, v in e.items() if k not in ("cost", "bonus", "armour", "name", "form", "age_gains")}
    if stats:
        write_unit_stats(u, stats, graphics)
    if "cost" in e:
        write_unit_cost(u, e["cost"], f"added unit {u.id}")
    if e.get("bonus"):
        write_bonus_attacks(u, e["bonus"])
    if e.get("armour"):
        write_armours(u, e["armour"])


def _costs(cost: dict) -> tuple:
    pairs = [(r, a) for r, a in sorted(cost.items()) if a > 0][:3]
    return tuple(ResearchResourceCost(type=r, amount=a, flag=1) for r, a in pairs) + tuple(
        ResearchResourceCost(type=-1, amount=0, flag=0) for _ in range(3 - len(pairs)))


def apply_added_lines(dat, civ_index: int, civ_def: dict, warnings: list) -> list[dict]:
    """Build civ_def["added_lines"] for this civ.  Returns one record per line
    built: {id, building, role, units, techs, names, sids, tech_sids, ages,
    button, strings: (extra_unit_strings, extra_tech_strings)}."""
    from civ_appender import (_OWN_STRING_NAMES, _append_effect, _append_tech, _display_name,
                              _editor_sid, _every_civ, _make_tech, appearance_ok, copy_unit_look, look_units,
                              copy_monk_look, copy_unit_skin, look_elite, monk_skin_units,
                              skin_source_civ, unit_label)
    from civ_overrides import (carry_to_form, form_look, form_partner, link_relic_pair, read_unit_stats,
                               relic_partner, write_attack_delay, write_unit_cost, write_unit_stats)
    from civ_schema import norm_added_lines
    lines = norm_added_lines(civ_def.get("added_lines"))
    if not lines:
        return []
    unit_lines = game_unit_lines()
    target = dat.civs[civ_index].units
    template = dat.civs[0].units                      # Gaia: never a build target
    built: list[dict] = []
    used_by_building: dict[int, set[int]] = {}
    from civ_appender import _grid_hotkeys
    grid = _grid_hotkeys(dat)
    if not hasattr(dat, "_ef_added_units"):
        dat._ef_added_units = {}
    added_units = dat._ef_added_units.setdefault(civ_index, set())
    from civ_appender import tree_trains_at
    have = tree_trains_at(civ_def)
    replaced: dict[int, tuple[int, list]] = {}      # vanilla unit -> (ours, its techs)
    # The Castle takes one extra unit beside its unique unit (the user,
    # 2026-11-13): a second unique unit, or one line added here.
    from civ_appender import get_second_uu_index
    castle_taken = get_second_uu_index(civ_def) is not None
    owns = _will_own(dat, civ_index, civ_def)
    for line in lines:
        base, building, tiers = line["base"], line["building"], line["tiers"]
        if building == 82 and line.get("from") is None and line.get("replaces") is None:
            if castle_taken:
                msg = (f"Added line {line['id']}: the Castle already has its second unique unit "
                       f"({'a standard one' if get_second_uu_index(civ_def) is not None else 'another built one'}) — skipped")
                print(f"       WARNING: {msg}")
                warnings.append(msg)
                continue
            castle_taken = True
        # The tree page hides a line whose building is off; the build agrees.
        # (The Town Center is always on; a tree with no buildings listed is a
        # KM file that never chose, so it keeps them.)
        if have and building != 109 and building not in have:
            print(f"       Added line {line['id']}: {unit_label(dat, 0, building)} isn't in the tree — skipped")
            continue
        bases = tier_bases(line)
        bad = next((b for b in dict.fromkeys(bases) if not (0 <= b < len(target)) or target[b] is None
                    or target[b].creatable is None), None)
        if bad is not None:
            msg = f"Added line {line['id']}: unit {bad} can't be trained, so it can't be copied — skipped"
            print(f"       WARNING: {msg}")
            warnings.append(msg)
            continue
        used = used_by_building.setdefault(building, _occupied(dat, civ_index, civ_def, building))
        frm = line.get("from")              # an extension: tiers upgrade on from this vanilla unit
        rep = line.get("replaces")          # a replacement: this vanilla unit's upgrade gives ours
        hk_train = None
        if rep is not None:
            from civ_appender import _civ_present_units
            ru = target[rep] if 0 <= rep < len(target) else None
            tl = next((t for t in (ru.creatable.train_locations if ru is not None and ru.creatable else ())
                       if t.unit_id == building), None)
            producer = _producer(dat, civ_index, rep, building, owns)
            why = ("isn't in the tree" if rep not in _civ_present_units(civ_def, dat, civ_index)
                   else "isn't trained at this building" if tl is None
                   else "isn't an upgrade (only an upgrade can be replaced)" if producer is None else None)
            if why:
                msg = f"Added line {line['id']}: {unit_label(dat, 0, rep)} {why} — skipped"
                print(f"       WARNING: {msg}")
                warnings.append(msg)
                continue
            # Later tiers continue the line past the unit it replaced, so that
            # unit must end its line (the Halberdier, not the Cavalier).
            later = _later_upgrade(dat, civ_index, civ_def, rep) if len(tiers) > 1 else None
            if later is not None:
                msg = (f"Added line {line['id']}: {unit_label(dat, 0, rep)} still upgrades further "
                       f"({dat.techs[later].name}), so its replacement can't take more tiers — kept the first")
                print(f"       WARNING: {msg}")
                warnings.append(msg)
                tiers = tiers[:1]
            # Ours takes the unit's button, so the upgrade moves the button to it
            # (quirk 3); a later tier's upgrade follows the upgrade into it on
            # its button, as the game's chained upgrades do (it waits for that
            # one, so the two never show together; the user, 2026-11-18), else
            # one row below, as an added line's.
            train_btn, hk_train, up_btn = tl.button_id, tl.hot_key_id, None
            prod_btn = next((rl.button_id for rl in dat.techs[producer].research_locations
                             if rl.location_id == building and rl.button_id > 0), None)
            if len(tiers) > 1 and prod_btn is not None:
                up_btn = prod_btn
            elif len(tiers) > 1:
                below = train_btn + 5
                up_btn = below if below not in used and below not in _RESERVED else next(
                    (b for b in _ANY_BUTTONS if b not in used and (b - 1) % 20 >= 5), None)
        elif frm is not None:
            fu = target[frm] if 0 <= frm < len(target) else None
            tl = next((t for t in (fu.creatable.train_locations if fu is not None and fu.creatable else ())
                       if t.unit_id == building), None)
            later = _later_upgrade(dat, civ_index, civ_def, frm)
            from civ_appender import _civ_present_units
            gone = frm not in _civ_present_units(civ_def, dat, civ_index)
            if tl is None or later is not None or gone:
                why = ("isn't in the tree" if gone else "isn't trained at this building" if tl is None
                       else f"still upgrades further ({dat.techs[later].name}), so it isn't the end of its line")
                msg = f"Added line {line['id']}: {unit_label(dat, 0, frm)} {why} — skipped"
                print(f"       WARNING: {msg}")
                warnings.append(msg)
                continue
            # The new tiers take the unit's own button (quirk 3: an upgrade
            # moves the train button only when the target trains there too);
            # their upgrades take the button of the upgrade into it, one after
            # the other (Elite Skirmisher -> Imperial Skirmisher share button 7).
            producer = _producer(dat, civ_index, frm, building, owns)
            prod_btn = next((rl.button_id for rl in (dat.techs[producer].research_locations if producer is not None else ())
                             if rl.location_id == building), None)
            if prod_btn == 0:
                # No button of its own: the game gives it one per civ (the
                # Winged Hussar ships on button 0, and the Poles' and
                # Lithuanians' techs move it to the Hussar's 6 with a type-8
                # mode-5 command).  Button 0 is no button, so the tier after it
                # couldn't be researched (#127).
                prod_btn = _button_given(dat, producer)
            train_btn, hk_train = tl.button_id, tl.hot_key_id
            if prod_btn is not None:
                up_btn = prod_btn
            else:
                below = train_btn + 5
                up_btn = below if below not in used and below not in _RESERVED else next(
                    (b for b in _ANY_BUTTONS if b not in used and (b - 1) % 20 >= 5), None)
        else:
            producer = None
            train_btn, up_btn = _pick_buttons(used, len(tiers))
        # A replacement or an extension also trains wherever its unit does
        # besides this building, on the same button: the Spearman line at the
        # Donjon, the Petard at the Krepost (#132).
        kin = rep if rep is not None else frm
        kin_u = target[kin] if kin is not None else None
        also = [deepcopy(t) for t in (kin_u.creatable.train_locations if kin_u is not None and kin_u.creatable else ())
                if t.unit_id >= 0 and t.unit_id != building]
        if train_btn is None or ((len(tiers) > 1 or frm is not None) and up_btn is None):
            msg = (f"Added line {line['id']}: {unit_label(dat, 0, building)} has no free "
                   f"button left — skipped")
            print(f"       WARNING: {msg}")
            warnings.append(msg)
            continue
        used |= {train_btn} | ({up_btn} if up_btn else set())
        extra = []
        for b in (line.get("also_at") or ()) if frm is None and rep is None else ():
            got = _also_slot(dat, civ_index, civ_def, have, used_by_building, target[base], b, len(tiers))
            if isinstance(got, str):
                msg = f"Added line {line['id']}: {got} — not trained there"
                print(f"       WARNING: {msg}")
                warnings.append(msg)
            else:
                extra.append(got)

        # One copy per tier of the tier's unit, in every civ (ids must line up).
        first = len(template)
        ids = [first + i for i in range(len(tiers))]
        for civ in _every_civ(dat):
            for uid, b in zip(ids, bases):
                own = civ.units[b] if b < len(civ.units) else None
                u = deepcopy(own if own is not None else target[b])
                u.id, u.base_id, u.copy_id, u.enabled = uid, uid, uid, 0
                civ.units.append(u)
        for b in bases:
            if b < len(dat.unit_headers):
                dat.unit_headers.append(deepcopy(dat.unit_headers[b]))
        added_units.update(ids)
        # A unit that switches modes (the War Chariot's Focus Fire and Barrage)
        # names its other mode in unit.nothing, and that one names it back.  A
        # copy kept the game's own pair, so switching an added tier gave the
        # vanilla other mode, and switching back the vanilla base (#143).  Each
        # such tier gets its own other mode, after the tiers.
        # A Monk's relic carrier is its other form too (#139): each tier
        # carries a relic as its own Monk with Relic, linked through the
        # pick-up and drop-off tasks rather than unit.nothing.
        partners = [form_partner(target, b) for b in bases]
        carriers = {uid for uid, b in zip(ids, bases) if relic_partner(target, b) is not None}
        pairs = [(uid, p) for uid, p in zip(ids, partners) if p is not None]
        form_of = {uid: len(template) + k for k, (uid, _) in enumerate(pairs)}
        for civ in _every_civ(dat):
            for uid, p in pairs:
                own = civ.units[p] if p < len(civ.units) else None
                u = deepcopy(own if own is not None else target[p])
                fid = form_of[uid]
                u.id, u.base_id, u.copy_id, u.enabled = fid, fid, fid, 0
                if uid in carriers:
                    link_relic_pair(civ.units[uid], u, uid, fid)
                else:
                    u.nothing, civ.units[uid].nothing = uid, fid
                civ.units.append(u)
        for _, p in pairs:
            if p < len(dat.unit_headers):
                dat.unit_headers.append(deepcopy(dat.unit_headers[p]))
        # A Monk tier with a skin of its own leaves its own corpse: the skin's,
        # a unit of its own in every civ (a civ's 134 is that civ's art).
        corpse_of: dict[int, int] = {}
        for uid, tier in zip(ids, tiers):
            src = (monk_skin_units(dat, tier["monk_skin"])
                   if tier.get("monk_skin") is not None and uid in carriers else None)
            if src is None or src[1] is None:
                continue
            cid = len(template)
            for civ in _every_civ(dat):
                c = deepcopy(src[1])
                c.id = c.base_id = c.copy_id = cid
                civ.units.append(c)
            if src[1].id < len(dat.unit_headers):
                dat.unit_headers.append(deepcopy(dat.unit_headers[src[1].id]))
            corpse_of[uid] = cid

        def partner(x: int) -> int | None:
            return form_of.get(x, form_partner(target, x))

        def mode_ups(sources: list[int], to: int) -> list:
            """_upgrades, and each source's other mode into the other mode of
            `to` (or `to` itself), as the game's Elite Ratha does both."""
            to_p = partner(to)
            return _upgrades(sources, to) + _upgrades(
                [p for p in (partner(s) for s in sources) if p is not None],
                to_p if to_p is not None else to)
        if not hasattr(dat, "_ef_added_lines"):
            dat._ef_added_lines = {}
        # custom cards' "line" target, each tier's other mode too
        dat._ef_added_lines[(civ_index, line["id"])] = list(ids) + list(form_of.values())

        # Unnamed tiers follow tier 1's name: "Guard" -> "Elite Guard".  A tier
        # that switches unit starts its own run, named for that unit (Elite
        # Berserk after a Norse Warrior is the game's own name).
        from civ_appender import _string_table

        # A Chronicles civ's version (#145): its names and art, tier by tier.
        skin_civ = skin_source_civ(dat, line["skin"]) if line.get("skin") else None
        if line.get("skin") and skin_civ is None:
            warnings.append(f"Added line {line['id']}: no {line['skin']} civ in this game to take its look from — kept the game's")

        def game_name(uid: int) -> str:
            if skin_civ is not None and uid < len(skin_civ.units) and skin_civ.units[uid] is not None:
                s = skin_civ.units[uid].language_dll_name
                if got := _string_table().get(s) or chronicles_strings().get(s):
                    return got
            s = target[uid].language_dll_name
            return (_string_table().get(s) or chronicles_strings().get(s)
                    or _display_name(s, target[uid].name) or unit_label(dat, 0, uid))
        segs = _segments(bases)
        k0 = segs[0][1]                                   # tiers copying the line's own base
        stem = tiers[0]["name"] or game_name(base)
        if frm is not None:
            fname = game_name(frm)
            # Tier 1 is named for its unit when that isn't the one extended
            # (Bombard Cannon -> Houfnice, not "Elite Bombard Cannon").
            first = tiers[0]["name"] or (stem if base != frm else None)
            defaults = ([first] + extension_names(first, k0 - 1) if first   # "Sergeant" -> "Elite Sergeant"
                        else extension_names(fname, k0))
        else:
            defaults = default_names(stem, k0)
        for start, length in segs[1:]:
            defaults += default_names(tiers[start]["name"] or game_name(bases[start]), length)
        names = [t["name"] or d for t, d in zip(tiers, defaults)]
        look = line.get("appearance")
        look_civ = line.get("appearance_civ")             # one civ's version of the look (#159)
        look_last = look_elite(dat, look) if look is not None else None
        desc = (line.get("description") or "").replace("\\", " ").replace('"', '\\"')
        if hk_train is None:
            hk_train = _hotkey(grid, building, train_btn, -1)
        unit_strings, sids = [], []
        for n, (uid, tier, edits) in enumerate(zip(ids, tiers, _flowed_edits(tiers, bases))):
            u = target[uid]
            tsrc = target[bases[n]]
            tl0 = tsrc.creatable.train_locations[0] if tsrc.creatable.train_locations else None
            u.creatable.train_locations = [TrainLocation(
                train_time=tl0.train_time if tl0 else 30, unit_id=building,
                button_id=train_btn, hot_key_id=hk_train)]
            for t in also:
                u.creatable.train_locations.append(deepcopy(t))
                u.creatable.train_locations[-1].train_time = tl0.train_time if tl0 else 30
            for b, tb, _ in extra:                       # "Also train at"
                u.creatable.train_locations.append(TrainLocation(
                    train_time=tl0.train_time if tl0 else 30, unit_id=b,
                    button_id=tb, hot_key_id=_hotkey(grid, b, tb, -1)))
            # A hero's copy is a unit like any other: no gold border, no
            # regeneration, convertible (hero status is creatable.hero_mode).
            u.creatable.hero_mode = 0
            before = read_unit_stats(u, dat.graphics)
            _write_edits(u, edits, dat.graphics)
            if "proj_speed" in edits:                        # #181
                from civ_overrides import write_projectile_speed
                write_projectile_speed(dat, civ_index, u, edits["proj_speed"])
            if "injured_bonus" in edits:                     # #193
                from civ_overrides import write_injured_bonus
                write_injured_bonus(dat, u, edits["injured_bonus"])
            if "builds" in edits:                            # #207, as a tree unit's (#194)
                from civ_overrides import write_builds
                write_builds(u, edits["builds"], target)
            if edits.get("age_gains"):                       # +X per age reached (#160)
                from civ_overrides import write_age_gains
                write_age_gains(dat, civ_index, [uid] + ([form_of[uid]] if uid in form_of else []),
                                edits["age_gains"], f"added unit {uid}")
            fid = form_of.get(uid)
            fu = target[fid] if fid is not None else None
            if fu is not None:
                # The other mode takes the tier's edits as differences, so it
                # keeps its own attack and range.  Never enabled, so never
                # trained, it shares the tier's train location as the game's
                # own pairs do (Ratha, Immortal, Jian Swordsman).
                fu.creatable.hero_mode = 0
                fu.creatable.train_locations = deepcopy(u.creatable.train_locations)
                if uid in carriers:
                    # Never trained anywhere, on the Monk's button, as the
                    # game's own carrier (286: building -1).
                    for tl in fu.creatable.train_locations:
                        tl.unit_id = -1
                stats = {k: v for k, v in edits.items() if k not in ("cost", "bonus", "armour", "name", "form")}
                carry_to_form(fu, {k: v - before[k] for k, v in stats.items() if k in before}, edits, dat.graphics)
                if edits.get("form") and uid not in carriers:      # #155: its own numbers, over the difference
                    write_unit_stats(fu, edits["form"], dat.graphics)
                if "cost" in edits:
                    write_unit_cost(fu, edits["cost"], f"added unit {fid}")
            # A Monk tier's look is a whole Monk skin (#139): the Monk, its
            # relic carrier and its corpse, as the identity step's choice.
            skin = monk_skin_units(dat, tier["monk_skin"]) if tier.get("monk_skin") is not None else None
            if skin is not None and uid in corpse_of:
                copy_monk_look(skin[0], u)
                copy_monk_look(skin[2], fu)
                u.dead_unit_id = fu.dead_unit_id = corpse_of[uid]
            if skin_civ is not None:
                for unit, src_id in ((u, bases[n]), (fu, partners[n])):
                    ref = skin_civ.units[src_id] if unit is not None and src_id is not None \
                        and src_id < len(skin_civ.units) else None
                    if ref is not None:
                        copy_unit_skin(ref, unit)
                if "attack_delay" in edits:          # in seconds of the Chronicles version's animation
                    write_attack_delay(u, dat.graphics, edits["attack_delay"])
                if fu is not None and "attack_delay" in (edits.get("form") or {}):
                    write_attack_delay(fu, dat.graphics, edits["form"]["attack_delay"])
            wear = tier.get("appearance")                 # this tier's own look, else the line's
            wear_civ = tier.get("appearance_civ")
            if wear is None and n < k0:                   # a tier of another unit wears its own
                wear = look_last if (n == k0 - 1 and look_last is not None) else look
                wear_civ = look_civ
            lu = look_units(dat, wear_civ) if wear is not None else None
            if wear is not None and lu is None:
                warnings.append(f"{names[n]}: no {wear_civ} civ in this game to take its look from — kept its own")
            elif wear is not None:
                if appearance_ok(lu[wear], u):
                    keep = bool(line.get("keep_projectile"))         # #200
                    copy_unit_look(lu[wear], u, dat.graphics, keep)
                    if fu is not None and appearance_ok(lu[form_look(lu, wear)], fu):
                        copy_unit_look(lu[form_look(lu, wear)], fu, dat.graphics, keep)
                else:
                    warnings.append(f"{names[n]}: {unit_label(dat, 0, wear)}'s look doesn't fit "
                                    "(not the same kind and size) — kept its own")
            # The other mode's name: the tier's, with its own mode where the
            # name is the game's ("Elite War Chariot (Barrage)").
            own_name = [(uid, names[n], bases[n])]
            if fu is not None:
                g, gp = game_name(bases[n]), game_name(partners[n])
                own_name.append((fid, names[n].replace(g, gp) if g in names[n] else names[n], partners[n]))
            for k, (unit_id, nm, src) in enumerate(own_name):
                sid = _editor_sid(dat)
                _OWN_STRING_NAMES[sid] = nm
                if k == 0:
                    sids.append(sid)
                for unit in (target[unit_id], template[unit_id]):   # Gaia's copy names it in the UI too
                    unit.language_dll_name, unit.language_dll_creation = sid, sid + 1000
                    unit.language_dll_help = sid + 100000
                kv = nm.replace('"', '\\"')
                hover = _tooltip(dat, src, kv, desc) or _plain_tooltip(kv, desc)
                unit_strings.append({"sid": sid, "name": kv, "desc_sid": sid + 100000,
                                     "help_text": hover, "ext_sid": sid + 21000, "ext_text": hover})

        # Tier 1: available at its age; later tiers researched.  The role's
        # vanilla upgrade at an age only supplies the defaults: cost, time and,
        # failing a better match, the icon.
        role = line.get("role")
        if role is None:
            role = default_role(unit_lines, rep if rep is not None else frm if frm is not None else base)
        vanilla = role_upgrades_by_age(dat, role_chain(unit_lines, role), after=frm) if role is not None else {}
        tech_strings, tech_sids = [], []
        hk_up = _hotkey(grid, building, up_btn, -1) if up_btn else -1
        if rep is not None:
            # The vanilla upgrade stays (the AI researches it by name); a hidden
            # tech that waits on it upgrades the result into ours, the way the
            # game's own Fast Fire Ship (246) follows Galleon.  The upgrade
            # button keeps its picture, but takes our name.
            eff = _append_effect(dat, Effect(name=f"{names[0]} replaces {unit_label(dat, 0, rep)}",
                                             effect_commands=mode_ups([rep] + _earlier(dat, rep), ids[0])))
            h1 = _make_tech(f"{names[0]} replaces {unit_label(dat, 0, rep)}", eff, civ_index)
            h1.required_techs, h1.required_tech_count = (producer, -1, -1, -1, -1, -1), 1
            techs = [_append_tech(dat, h1)]
            ptech = dat.techs[producer]
            before = next((int(c.a) for c in dat.effects[ptech.effect_id].effect_commands
                           if c.type == EC_UPGRADE and int(c.b) == rep), None)
            bsid = target[before].language_dll_name if before is not None else -1
            prev = (_string_table().get(bsid) or chronicles_strings().get(bsid)
                    or (unit_label(dat, 0, before) if before is not None else "units"))
            sid = _editor_sid(dat)
            _OWN_STRING_NAMES[sid] = names[0]
            kv, pkv = names[0].replace('"', '\\"'), prev.replace('"', '\\"')
            tech_strings.append({"sid": sid, "name": kv, "label": f"Upgrade to {kv} (<cost>)",
                                 "hover": f"Upgrade to <b>{kv}<b> (<cost>)\\nUpgrades your {pkv} to {kv}."})
            tech_sids.append(sid)
            renames = _append_effect(dat, Effect(name=f"{names[0]}: upgrade name", effect_commands=[
                EffectCommand(type=8, a=producer, b=7, c=-1, d=float(sid)),
                EffectCommand(type=8, a=producer, b=8, c=-1, d=float(sid + 1000))]))
            techs.append(_append_tech(dat, _make_tech(f"{names[0]}: upgrade name", renames, civ_index)))
            replaced[rep] = (ids[0], techs)
        elif frm is None:
            avail = _append_effect(dat, Effect(name=f"{names[0]} (available)", effect_commands=[
                EffectCommand(type=EC_ENABLE, a=ids[0], b=1, c=-1, d=0.0)]))
            avail_tech = _make_tech(f"{names[0]} (available)", avail, civ_index,
                                    age_req=AGE_TECHS.get(tiers[0]["age"], -1))
            # "Also needs" (#161), as a tree unit's (#144): the line waits for
            # that tech too.  Our own tech, so no private copy is needed.
            need = (tiers[0].get("edits") or {}).get("needs")
            if need is not None and 0 <= need < len(dat.techs):
                from civ_overrides import _with_need
                _with_need(dat, civ_index, avail_tech, need)
                print(f"       {names[0]}: waits for {dat.techs[need].name} ({need})")
            techs = [_append_tech(dat, avail_tech)]
        else:
            techs = []
            if producer is not None:
                hk_up = next((rl.hot_key_id for rl in dat.techs[producer].research_locations
                              if rl.location_id == building), hk_up)
        # A replacement's tier 1 comes from the hidden tech (techs[0]), and its
        # later tiers are upgraded from there like an added line's.
        chain = ([frm] if frm is not None else []) + ids
        below = _earlier(dat, frm) if frm is not None else []     # the vanilla line under frm
        all_names = ([fname] if frm is not None else []) + names
        for n in range(1, len(chain)):
            k = n if frm is None else n - 1          # index into ids / tiers / names
            age = tiers[k]["age"]
            # The role's own upgrade at this age; a second tier in one age
            # takes the age's second (Paladin's price after Cavalier's).
            same = sum(1 for j in range(k) if tiers[j]["age"] == age)
            ups = vanilla.get(age) or []
            ride = ups[min(same, len(ups) - 1)] if ups else None
            up = tiers[k].get("upgrade") or {}
            if ride is not None:
                rt = dat.techs[ride]
                d_cost = {rc.type: rc.amount for rc in rt.resource_costs if rc.type in (0, 1, 2, 3) and rc.amount > 0}
                d_time = next((rl.research_time for rl in rt.research_locations if rl.location_id >= 0), 40)
            else:
                d_cost, d_time = _DEFAULT_UPGRADE[age]
            cost = ({_RES[r]: a for r, a in up["cost"].items()} if "cost" in up else d_cost)
            time = up.get("time", d_time)
            # From every earlier unit of the line, as the game's own upgrades do.
            eff = _append_effect(dat, Effect(name=f"Upgrade to {names[k]}",
                                             effect_commands=mode_ups(chain[n - 1::-1] + below, chain[n])))
            sid = _editor_sid(dat)
            _OWN_STRING_NAMES[sid] = names[k]
            tech = _make_tech(f"Upgrade to {names[k]}", eff, civ_index, age_req=AGE_TECHS[age],
                              location=building, button=up_btn, research_time=time,
                              icon_id=_upgrade_icon(dat, target[chain[n]].icon_id, ride),
                              lang_name=sid, lang_desc=sid + 1000, lang_help=sid + 21000,
                              lang_tech_tree=sid + 150000, hot_key_id=hk_up)
            # Researched at the other buildings too, as the game's Elite Konnik
            # is at the Krepost as well as the Castle.
            for b, _, ub in extra:
                if ub is not None:
                    tech.research_locations.append(ResearchLocation(
                        location_id=b, research_time=time, button_id=ub, hot_key_id=_hotkey(grid, b, ub, -1)))
            # After the age and the step before: our previous upgrade, or for an
            # extension's first, the vanilla upgrade into the unit (if it has one).
            # A unit nothing upgrades into waits for the tech that unlocks it.
            before = (techs[0] if rep is not None and n == 1 else techs[-1]) if techs else producer if producer is not None else (
                _unlocker(dat, civ_index, frm, owns) if frm is not None else None)
            tech.required_techs = (AGE_TECHS[age], before if before is not None else -1, -1, -1, -1, -1)
            tech.required_tech_count = 2 if before is not None else 1
            tech.resource_costs = _costs(cost)
            tid = _append_tech(dat, tech)
            techs.append(tid)
            tech_sids.append(sid)
            kv, prev = all_names[n].replace('"', '\\"'), all_names[n - 1].replace('"', '\\"')
            tech_strings.append({"sid": sid, "name": kv, "label": f"Upgrade to {kv}",
                                 "hover": f"Upgrade to <b>{kv}<b> (<cost>)\\nUpgrades your {prev} to {kv}."})
        print(f"       Added line: {' -> '.join(names)} at {unit_label(dat, 0, building)} "
              f"button {train_btn}"
              + "".join(f", {unit_label(dat, 0, b)} button {tb}" for b, tb, _ in extra)
              + f" (units {ids}"
              + (f", AI line {role}" if role else "") + ")")
        built.append({"id": line["id"], "building": building, "base": base, "bases": bases, "role": role,
                      "from": frm, "from_is_upgrade": producer is not None, "replaces": rep,
                      "as_monk": line.get("as_monk", True),
                      "also_at": [{"building": b, "button": tb, "upgrade_button": ub} for b, tb, ub in extra],
                      "units": ids, "techs": techs, "names": names, "sids": sids,
                      "tech_sids": tech_sids, "ages": [t["age"] for t in tiers],
                      "button": train_btn, "upgrade_button": up_btn,
                      "strings": (unit_strings, tech_strings)})
    _replacements_onward(dat, civ_index, civ_def, replaced)
    if not hasattr(dat, "_ef_added_line_techs"):
        dat._ef_added_line_techs = {}
    dat._ef_added_line_techs.setdefault(civ_index, []).extend(t for ln in built for t in ln["techs"])
    return built


def _also_slot(dat, civ_index: int, civ_def: dict, have: set, used_by_building: dict,
               unit, building: int, tiers: int):
    """(building, train button, upgrade button or None) for "Also train at",
    with the buttons marked used — or why it can't train there.  One train
    button for every tier: an upgrade turns a building's button into the next
    tier only when that tier trains on the same button (quirk 3)."""
    from civ_appender import unit_label
    name = unit_label(dat, 0, building)
    if have and building != 109 and building not in have:
        return f"the {name} isn't in the tree"
    if (building == 45) != (unit.class_ in NAVAL_CLASSES):
        return (f"the {name} can't launch a land unit" if building == 45
                else f"a ship can't be trained at the {name}")
    used = used_by_building.setdefault(building, _occupied(dat, civ_index, civ_def, building))
    train, up = _pick_buttons(used, tiers)
    if train is None:
        return f"the {name} has no free button left"
    used |= {train} | ({up} if up else set())
    return building, train, up


def apply_also_train_at(dat, civ_index: int, civ_def: dict, warnings: list) -> list[dict]:
    """"Also train at" on the tree's own units: an edit's `also_at` on a unit
    trains it and every later unit of its line (the Knight, Cavalier and
    Paladin) at those buildings too, the way Anarchy trains the Huskarl at the
    Barracks — the same units, so every upgrade and bonus reaches them.  Each
    building gets one button for the whole line (quirk 3), and every form of
    the unit trained at its own building trains there too (a Ratha's other
    mode).  The upgrades stay at the line's own building: they are the game's
    techs, shared by every civ, so a button for them at the Barracks would be
    there for everyone.  Before the added lines, so an upgrade added after
    the Paladin trains wherever it does.  Returns
    [{unit, units, building, button, as_monk}]."""
    from civ_appender import _civ_present_units, _grid_hotkeys, tree_trains_at, unit_label
    from civ_overrides import _descendants, unit_forms, upgrade_successors
    from civ_schema import norm_unit_edits
    edits = {int(k): e for k, e in norm_unit_edits(civ_def.get("unit_edits")).items() if e.get("also_at")}
    if not edits:
        return []
    units = dat.civs[civ_index].units
    present = _civ_present_units(civ_def, dat, civ_index)
    have, grid, succ = tree_trains_at(civ_def), _grid_hotkeys(dat), upgrade_successors(dat)
    used_by_building: dict[int, set[int]] = {}
    out = []
    for uid, e in sorted(edits.items()):
        u = units[uid] if 0 <= uid < len(units) else None
        if u is None or u.creatable is None or uid not in present:
            continue
        home = next((tl.unit_id for tl in u.creatable.train_locations if tl.unit_id >= 0), None)
        if home is None:
            continue
        line = [uid, *sorted(_descendants(succ, uid))]
        for b in e["also_at"]:
            if b == home:
                continue
            got = _also_slot(dat, civ_index, civ_def, have, used_by_building, u, b, 1)
            if isinstance(got, str):
                msg = f"{unit_label(dat, civ_index, uid)}: {got} — not trained there"
                print(f"       WARNING: {msg}")
                warnings.append(msg)
                continue
            _, btn, _ = got
            hk = _hotkey(grid, b, btn, -1)
            for x in line:
                for f in (unit_forms(dat, units, x) if 0 <= x < len(units) and units[x] is not None else ()):
                    fu = units[f]
                    if fu is None or fu.creatable is None:
                        continue
                    at = next((tl for tl in fu.creatable.train_locations if tl.unit_id == home), None)
                    if at is not None and not any(tl.unit_id == b for tl in fu.creatable.train_locations):
                        fu.creatable.train_locations.append(TrainLocation(
                            train_time=at.train_time, unit_id=b, button_id=btn, hot_key_id=hk))
            print(f"       Also trained at: {unit_label(dat, civ_index, uid)}'s line at "
                  f"{unit_label(dat, 0, b)} button {btn}")
            out.append({"unit": uid, "units": line, "building": b, "button": btn,
                        "as_monk": e.get("as_monk", True)})
    return out


def relink_card_techs(dat, civ_index: int) -> int:
    """After the bonuses: the lines' techs that wait on an unlock card's tech
    (an extension of the War Chariot waits on its make-available tech 1065)
    named the game's, which is gated to another civ or never fires; point them
    at this civ's copy.  Returns the number of requirements changed."""
    from civ_appender import _card_tech_copies
    copies = _card_tech_copies(dat, civ_index)
    n = 0
    for tid in getattr(dat, "_ef_added_line_techs", {}).get(civ_index, ()):
        t = dat.techs[tid]
        req = list(t.required_techs)
        new = [copies.get(r, r) for r in req]
        if new != req:
            t.required_techs = tuple(new)
            n += sum(a != b for a, b in zip(req, new))
    return n


def _replacements_onward(dat, civ_index: int, civ_def: dict, replaced: dict) -> None:
    """A replaced unit's next vanilla upgrade (Paladin, after a replaced
    Cavalier) upgrades the vanilla unit, which no longer exists: ours must
    follow it, straight to the next one's replacement if it has one."""
    from civ_appender import _append_effect, _append_tech, _make_tech, unit_label
    for rep, (ours, techs) in replaced.items():
        nxt = _later_upgrade(dat, civ_index, civ_def, rep)
        if nxt is None:
            continue
        to = next(int(c.b) for c in dat.effects[dat.techs[nxt].effect_id].effect_commands
                  if c.type == EC_UPGRADE and int(c.a) == rep)
        dest = replaced.get(to, (to,))[0]
        eff = _append_effect(dat, Effect(name=f"{unit_label(dat, 0, ours)} onward", effect_commands=[
            EffectCommand(type=EC_UPGRADE, a=ours, b=dest, c=-1, d=0.0)]))
        h2 = _make_tech(f"{unit_label(dat, 0, ours)} onward", eff, civ_index)
        h2.required_techs, h2.required_tech_count = (nxt, -1, -1, -1, -1, -1), 1
        techs.append(_append_tech(dat, h2))


# ── The AI: join the role's line ─────────────────────────────────────────────

def patch_unitline_roles(unit_lines: list[dict], civs_overrides: dict) -> int:
    """Append each added line's units to its role's IDChain, so the AI's
    "train spearman-line" can pick them.  The chain is global, but no other civ
    can train these units, so only the civ that added them is affected.
    Returns the number of units added."""
    n = 0
    for ov in civs_overrides.values():
        for line in ov.get("added_lines") or []:
            entry = next((l for l in unit_lines if l.get("LineID") == line.get("role")), None)
            if entry is None:
                continue
            chain = entry.setdefault("IDChain", [])
            for uid in line["units"]:
                if uid not in chain:
                    chain.append(uid)
                    n += 1
    return n


# ── Line membership: what names the role's units reaches the line ────────────

# Unit attributes a membership copy may carry: stats, costs and timings — never
# names (50), graphics (71, 73, ...), button placement (42, 43, 158), the dead
# unit (57) or hero flags (126, 127).
MEMBER_ATTRIBUTES = frozenset({
    0, 1, 5, 8, 9, 10, 11, 12, 13, 14, 19, 20, 22, 23, 24,   # combat, LOS, work, carry
    46, 48, 49,                                              # the shown attack/armour
    59, 60, 61, 62, 63,                                      # charge attack, heal aura
    100, 101, 102, 103, 104, 105, 106, 107, 109,             # costs, train time, projectiles, regen
})


def extend_line_membership(dat, civ_index: int, lines: list[dict], unit_lines: list[dict] | None = None) -> int:
    """An added line joins its AI role's line for effects too (the user's
    rule, 2026-11-09: "if a unit was added to a line, add it to the bonus
    targets").  Every stat command that names a unit of the role's line by id —
    in the civ's tech tree and team bonus effects and in every tech it can
    research or gets (cards, UTs, Blacksmith, Supplies) — is copied for each of
    the line's units.  One copy per distinct command, not per vanilla unit it
    named: a "Spearmen +25% HP" card multiplies 93, 358 and 359 alike, and three
    copies would compound to +95%.  Returns the number of commands added."""
    if unit_lines is None:
        unit_lines = game_unit_lines()
    effects = _member_effects(dat, civ_index, lines)
    added = 0
    for group, members in _member_groups(dat, unit_lines, lines):
        if not members:
            continue
        for eid in sorted(e for e in effects if 0 <= e < len(dat.effects)):
            cmds = dat.effects[eid].effect_commands
            have = {(c.type, int(c.a), c.b, c.c, c.d) for c in cmds}
            wanted = {(c.type, c.b, c.c, c.d) for c in cmds
                      if c.type in (0, 4, 5) and int(c.a) in members and c.c in MEMBER_ATTRIBUTES}
            for typ, b, attr, d in sorted(wanted):
                for uid in group:
                    if (typ, uid, b, attr, d) not in have:
                        cmds.append(EffectCommand(type=typ, a=uid, b=b, c=attr, d=d))
                        added += 1
            # A train slot a tech inserts: MULTIPLY attr 158 adds an entry and
            # the SETs after it fill it in (where, button, hotkey).  The
            # Mapuche Settlement card trains the Spearmen there this way, and
            # a tier replacing the Halberdier had none (#132).  One per
            # building per unit, copied from a member's.
            blocks = _slot_blocks(cmds)
            held = {(u, bldg) for u, bldg, _ in blocks}
            for u, bldg, block in blocks:
                if u not in members:
                    continue
                for uid in group:
                    if (uid, bldg) not in held:
                        held.add((uid, bldg))
                        cmds.extend(EffectCommand(type=c.type, a=uid, b=c.b, c=c.c, d=c.d) for c in block)
                        added += len(block)
    units = dat.civs[civ_index].units
    added += _monastery_as_monk(dat, civ_index, [
        uid for line in lines if line.get("as_monk", True) and (
            line["building"] == 104 or any(a["building"] == 104 for a in line.get("also_at", ())))
        for uid in line["units"] if units[uid] is not None], effects)
    return added


def _member_effects(dat, civ_index: int, lines: list[dict]) -> set[int]:
    """The effects a civ's units take stat commands from: its tech tree and
    team bonus, and every tech it can research or gets, but the lines' own."""
    civ = dat.civs[civ_index]
    ours = {t for line in lines for t in line["techs"]}
    return {civ.tech_tree_id, civ.team_bonus_id} | {
        t.effect_id for tid, t in enumerate(dat.techs) if t.civ in (-1, civ_index) and tid not in ours}


def also_as_monk(dat, civ_index: int, also: list[dict], lines: list[dict]) -> int:
    """A tree line also trained at the Monastery counts as Monks too (#154),
    unless unticked: it is the same unit everywhere, so it has the Monk
    upgrades at every building it trains at.

    Unlike an added line's units, these are the game's own, in every civ: a
    Militia +15 HP written into Sanctity's effect, which every civ shares,
    would reach every civ that researches it.  So the civ's own effects (its
    tech tree, its own techs) take the commands directly, and a shared tech
    gets a hidden follower for this civ alone that waits on it, as the game's
    own civ bonuses do.  The team bonus is left out: it reaches the allies."""
    from civ_appender import _append_effect, _append_tech, _make_tech
    units = dat.civs[civ_index].units
    ids = [uid for uid in dict.fromkeys(u for a in also if a["building"] == 104 and a["as_monk"] for u in a["units"])
           if 0 <= uid < len(units) and units[uid] is not None and units[uid].class_ not in (MONK_CLASS, 43)]
    if not ids:
        return 0
    civ = dat.civs[civ_index]
    users: dict[int, set[int]] = {}
    for t in dat.techs:
        if 0 <= t.effect_id < len(dat.effects):
            users.setdefault(t.effect_id, set()).add(t.civ)
    ours = {t for line in lines for t in line["techs"]}

    def wanted(cmds) -> list:
        return sorted({(c.type, int(c.c), c.d) for c in cmds
                       if c.type in (0, 4, 5) and int(c.c) in AS_MONK_ATTRIBUTES
                       and ((int(c.a) == -1 and int(c.b) == MONK_CLASS) or int(c.a) == MONK_ID)})
    added, followed = 0, set()
    own = [civ.tech_tree_id] + [t.effect_id for tid, t in enumerate(dat.techs)
                                if t.civ == civ_index and tid not in ours and users.get(t.effect_id) == {civ_index}]
    for eid in dict.fromkeys(e for e in own if 0 <= e < len(dat.effects)):
        cmds = dat.effects[eid].effect_commands
        have = {(c.type, int(c.a), int(c.c), c.d) for c in cmds}
        for typ, attr, d in wanted(cmds):
            for uid in ids:
                if (typ, uid, attr, d) not in have:
                    cmds.append(EffectCommand(type=typ, a=uid, b=-1, c=attr, d=d))
                    added += 1
    for tid, t in enumerate(list(dat.techs)):
        if t.civ not in (-1, civ_index) or tid in ours or not 0 <= t.effect_id < len(dat.effects):
            continue
        if users.get(t.effect_id) == {civ_index} or t.effect_id in followed:
            continue
        want = wanted(dat.effects[t.effect_id].effect_commands)
        if not want:
            continue
        followed.add(t.effect_id)
        cmds = [EffectCommand(type=typ, a=uid, b=-1, c=attr, d=d) for typ, attr, d in want for uid in ids]
        eff = _append_effect(dat, Effect(name=f"{t.name}: also the units trained at the Monastery", effect_commands=cmds))
        f = _make_tech(f"{t.name}: also the units trained at the Monastery", eff, civ_index)
        f.required_techs, f.required_tech_count = (tid, -1, -1, -1, -1, -1), 1
        _append_tech(dat, f)
        added += len(cmds)
    return added


# A Monastery line counts as Monks for what the game gives its own Monastery
# fighter: the Warrior Priest takes Sanctity and the Aztec "+5 monk HP" (HP),
# Fervor and "Monks 20% faster" (speed) and Orthodoxy (armour), and nothing
# about converting — Block Printing's +3 range would arm an archer (#154).
MONK_CLASS, MONK_ID = 18, 125
AS_MONK_ATTRIBUTES = frozenset({0, 5, 8})                   # HP, speed, armour


def _monastery_as_monk(dat, civ_index: int, unit_ids: list[int], effects: set) -> int:
    """Copy each Monk HP, speed and armour command onto a Monastery line's
    units that aren't Monks already (a Monk copy takes them by class).  The
    game writes them by class 18, and some also name the Warrior Priest or
    the relic carrier, so one copy per distinct (type, attribute, value) in an
    effect: Sanctity's three +15s are one +15, not +45."""
    units = dat.civs[civ_index].units
    ours = [uid for uid in dict.fromkeys(unit_ids)
            if 0 <= uid < len(units) and units[uid] is not None and units[uid].class_ not in (MONK_CLASS, 43)]
    if not ours:
        return 0
    added = 0
    for eid in sorted(e for e in effects if 0 <= e < len(dat.effects)):
        cmds = dat.effects[eid].effect_commands
        wanted = sorted({(c.type, int(c.c), c.d) for c in cmds
                         if c.type in (0, 4, 5) and int(c.c) in AS_MONK_ATTRIBUTES
                         and ((int(c.a) == -1 and int(c.b) == MONK_CLASS) or int(c.a) == MONK_ID)})
        have = {(c.type, int(c.a), int(c.c), c.d) for c in cmds}
        for typ, attr, d in wanted:
            for uid in ours:
                if (typ, uid, attr, d) not in have:
                    cmds.append(EffectCommand(type=typ, a=uid, b=-1, c=attr, d=d))
                    added += 1
    return added


def _member_groups(dat, unit_lines: list[dict], lines: list[dict]) -> list[tuple[list[int], set[int]]]:
    """(our units, the game units whose effects they take) per run of tiers
    copying one unit.  The line's own run joins its AI role's line; an
    extension continues its unit's line, and a replacement takes its unit's
    place: either way what names that unit, or the ones before it, names ours
    too — with or without an AI line (the Hand Cannoneer has none, so
    "Gunpowder units cost -20%" skipped its Elite, #130).  A run of another
    unit (the Berserk after a Norse Warrior) joins that unit's own line, and
    takes what names it and the units before it (Elite Berserk: the Berserk's)."""
    out = []
    for line in lines:
        units = line["units"]
        bases = line.get("bases") or [line["base"]] * len(units)
        for start, length in _segments(bases):
            run = units[start:start + length]
            if start == 0:
                members = set(role_chain(unit_lines, line.get("role")))
                for own in (line.get("from"), line.get("replaces")):
                    if own is not None:
                        members |= {own, *_earlier(dat, own)}
            else:
                b = bases[start]
                members = set(role_chain(unit_lines, default_role(unit_lines, b))) | {b, *_earlier(dat, b)}
            out.append((run, members - set(units)))
    return out


def _slot_blocks(cmds) -> list[tuple[int, int, list]]:
    """(unit, building, commands) for each train slot the commands insert."""
    out = []
    for i, c in enumerate(cmds):
        if not (c.type == 5 and int(c.c) == 158 and c.d >= 32767):
            continue
        block, bldg = [c], None
        for n in cmds[i + 1:]:
            if n.type != 0 or int(n.a) != int(c.a) or int(n.c) == 158:
                break
            block.append(n)
            if int(n.c) == 42:
                bldg = int(n.d)
        if bldg is not None:
            out.append((int(c.a), bldg, block))
    return out
