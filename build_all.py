#!/usr/bin/env python3
"""
build_all.py — Build a multi-civ mod from a config JSON.

Usage:
    python build_all.py wololo_warlords_config.json
    python build_all.py wololo_warlords_config.json --dat /path/to/empires2_x2_p1.dat
    python build_all.py wololo_warlords_config.json --out my_mod.zip

Config format (see wololo_warlords_config.json for example):
    {
      "mod_name": "My Civs",
      "prefix":   "wololo_warlords",     // output zip prefix (optional)
      "civs": [
        { "json": "my_civs/foo.json", "replace": "celts" },
        ...
      ]
    }
"""

import argparse
import io
import json
import os
import re
import sys
import tempfile
import zipfile
from copy import deepcopy
from pathlib import Path

from dat_reader import find_game_dat, load_dat, dat_info
import custom_bonus
from voice_source import voice_clips
import build_report
from version import __version__ as _APP_VERSION
from civ_schema import is_civbuilder_v1, is_empireforge, to_draft as _schema_to_draft
from civ_overrides import apply_civ_with_overrides
from civ_appender import (assign_all_languages, patch_civilizations_list,
    DLL_CREATION_OFFSET, DLL_HELP_OFFSET, DLL_TECH_TREE_OFFSET,
    get_civ_bonuses, get_team_bonuses, get_ut_entries, get_km_uu_index,
    team_card_texts, card_homes)
from build_civ import (
    AI_PER_STUB, LANGUAGES, KM_TECHTREE_ORDER,
    _find_civ_slot, _civ_techtree_index, _civ_file_name,
    _decode_flag,
    _find_civ_techtrees_folder,
    _patch_per_civ_techtree,
    _canonical_techtree_id, uu_cost_text, keeps_vanilla_hover, renamed_uu_tooltip,
    civ_name_sid, civ_roster, rich_unit_tooltip, uu_owns_strings,
)
from civ_appender import _KM_UU_NAMES

# ── Lookup tables from KM modStrings.js ──────────────────────────────────────
_UNIQUE_CASTLE_STRINGS = [
    "Atlatl (Skirmishers +1 attack, +1 range)",
    "Kasbah (team Castles work 25% faster)",
    "Yeomen (+1 foot archer and skirmisher range, +2 tower attack)",
    "Stirrups (Cavalry attack 33% faster)",
    "Burgundian Vineyards (Farmers slowly generate gold)",
    "Manipur Cavalry (Cavalry +4 attack vs. Ranged Soldiers)",
    "Greek Fire (Fire ships +1 range, Bombard Towers and Dromons increased blast radius)",
    "Stronghold (Castles, Kreposts and Towers fire 33% faster, heal allied infantry)",
    "Great Wall (Walls and towers +30% HP)",
    "Steppe Husbandry (Light Cavalry, Steppe Lancers and Cavalry Archers trained 100% faster)",
    "Royal Heirs (Unique Unit and Camels receive -3 damage from Mounted Units)",
    "Bearded Axe (Unique Unit +2 range)",
    "Anarchy (create Unique Unit at Barracks)",
    "Marauders (create Unique Unit at Stables)",
    "Andean Sling (Skirmishers and Slingers no minimum range, Slingers +1 attack)",
    "Grand Trunk Road (All gold income 10% faster, Market trading fee 10%)",
    "Pavise (Archer-line, Condottiero, and Unique Unit +1/+1 armor)",
    "Yasama (Towers shoot extra arrows)",
    "Tusk Swords (Melee elephant units +3 attack)",
    "Eupseong (Watch Towers, Guard Towers, and Keeps +2 range)",
    "Hill Forts (Town Centers +3 range)",
    "Corvinian Army (Unique Unit gold cost converted to food/wood cost)",
    "Thalassocracy (upgrades Docks to Harbors, which fire arrows)",
    "Tigui (Town Centers fire arrows when ungarrisoned)",
    "Hul'che Javelineers (Skirmishers throw a second projectile)",
    "Nomads (lost houses do not decrease population headroom)",
    "Kamandaran (Archer-line gold cost replaced by wood cost)",
    "Carrack (Ships +1/+1 armor)",
    "Madrasah (Monks return 50 gold when killed)",
    "First Crusade (Town Centers spawn Unique Units; units resist conversion)",
    "Orthodoxy (Monk units +3/+3P armor)",
    "Inquisition (Monks and Missionaries convert faster; Missionaries +1 range)",
    "Silk Armor (Light Cavalry, Steppe Lancers and Cavalry Archers +1/+1P armor)",
    "Ironclad (Siege units extra melee armor)",
    "Sipahi (Cavalry Archers +20 HP)",
    "Chatras (Elephant units +100 HP)",
    "Chieftains (Infantry deal bonus damage to cavalry)",
    "Szlachta Privileges (Knight-line costs -60% gold)",
    "Wagenburg Tactics (Gunpowder units move 10% faster)",
    "Deconstruction (Siege units fire 33% faster)",
    "Obsidian Arrows (Archer-line +6 attack vs. buildings)",
    "Tortoise Engineers (Rams train 100% faster)",
    "Panoply (Infantry +1/+1P armor, +1 attack)",
    "Clout Archery (Archery Ranges work 50% faster)",
    "Medical Corps (Elephant units regenerate 30 HP per minute)",
    "Paiks (Unique Unit and elephant units attack 20% faster)",
    "Kshatriyas (Military units cost -25% food)",
    "Detinets (40% of Castle/Tower stone cost replaced with wood)",
    "Zealotry (Camel units +20 hit points)",
    "Ballistas (Scorpions and Ballista Elephants fire 33% faster, Galleys +2 attack)",
    "Bimaristan (Monk units automatically heal multiple nearby units)",
    "Cilician Fleet (Demolition Ships +20% blast radius; Galley-line and Dromons +1 range)",
    "Svan Towers (Defensive buildings +2 attack; towers fire piercing arrows)",
    "Replaceable Parts (Siege units +1/+1P armor, repairing siege is free)",
    "Silk Road (Trade units cost -50%)",
    "Coiled Serpent Array (Spearman-line and Unique Unit gain HP when near each other)",
    # Chinese DLC (slots 56-59)
    "Red Cliffs Tactics (Demolition Ships and Fire Archers deal fire damage to ships and buildings)",
    "Tuntian (Soldiers passively produce food)",
    "Fortified Bastions (Fortifications regenerate 500 HP per minute)",
    "Lamellar Armor (Infantry and Skirmishers reflect 25% melee damage back to the attacker)",
    # Mesoamerican DLC — Mapuche, Tupi, Muisca (slots 60-62)
    "Malon (Bolas Riders, Slingers and Skirmishers deal pass through damage)",
    "Caciques (Champi Warriors and Slingers attack +25% faster)",
    "Herbalism (Archer-line and Champi Warriors move +15% faster)",
    # Naval rework — Portuguese (slot 63)
    "Circumnavigation (Reveals the map; Ships train 33% faster)",
    # Viking Sagas — Franks (slot 64).  Only does anything for a civ that
    # fields Mounted Crossbowmen, the same way Malon needs Bolas Riders.
    "Ordonnance Companies (Mounted Crossbowmen cost -40% gold)",
    # Viking Sagas — Saxons, Varangians, Danes (slots 65-67).  Descriptions are
    # DE's own, read out of the game's +21000 tooltip strings.
    "Clerical Recruitment (Monks +1 conversion range; train +33% faster)",
    "Vendel Legacy (Knight-line deals trample damage)",
    "Hamask (Infantry deal more damage as they lose HP)",
    # Ours (issue #81): Marauders pointed at the Archery Range.
    "Ambuscade (create Unique Unit at Archery Ranges)",
    # Ours (2026-10-24, after Detinets): civ_appender._UT_BUILT, no vanilla source.
    "Wooden Castles (Castles become Wooden Forts costing 300 stone + 500 wood)",
]

_UNIQUE_IMP_STRINGS = [
    "Garland Wars (Infantry +4 attack)",
    "Maghrebi Camels (Camel units regenerate)",
    "Warwolf (Trebuchet units do blast damage)",
    "Bagains (Militia-line gains +5 armor)",
    "Flemish Revolution (Upgrades all existing Villagers to Flemish Militia)",
    "Howdah (Elephant units +1/+1P armor)",
    "Logistica (Unique Unit causes trample damage)",
    "Furor Celtica (Siege Workshop units +40% HP)",
    "Rocketry (Scorpions, Rocket Carts and Lou Chuans +25% attack)",
    "Elite Mercenaries (team receives 5 free Elite Unique Units per castle)",
    "Torsion Engines (increases blast radius of Siege Workshop units)",
    "Chivalry (Stables work 40% faster)",
    "Perfusion (Barracks work 100% faster)",
    "Atheism (+100 years to enemy and neutral Relic/Wonder victories; their relic income -50%)",
    "Fabric Shields (Shock Infantry, Slingers, Unique Unit +1/+2 armor)",
    "Shatagni (Hand Cannoneers +2 range)",
    "Pirotechnia (Hand Cannoneers deal +15% pass through damage and are more accurate)",
    "Kataparuto (Trebuchet units fire and pack faster)",
    "Double Crossbow (Scorpion and Ballista units fire two projectiles)",
    "Shinkichon (Rocket Carts and Turtle Ships +1 range, fire additional rockets)",
    "Tower Shields (Spearmen and Skirmishers +2P armor)",
    "Recurve Bow (Cavalry Archers +1 range, +1 attack)",
    "Forced Levy (Militia-line gold cost replaced by food cost)",
    "Farimba (Cavalry +5 attack)",
    "El Dorado (Shock Infantry have +40 hit points)",
    "Drill (Siege Workshop units move 50% faster)",
    "Citadels (Castles and Kreposts fire Bullets, receive -25% bonus damage)",
    "Arquebus (Gunpowder units more accurate)",
    "Counterweights (Trebuchet units and Mangonel-line +15% attack)",
    "Hauberk (Knights +1/+2P armor)",
    "Druzhina (Infantry damage adjacent units)",
    "Supremacy (Villagers stronger in combat)",
    # The Flaming Camel half is left out on purpose (user, 2026-10-12): an
    # enable alone doesn't make a unit trainable, and the "Flaming Camels
    # available in Siege Workshops" card covers it.  See _UT_DROPPED_ENABLES.
    "Timurid Siegecraft (Trebuchet units +2 range)",
    "Crenellations (+3 range Castles garrisoned infantry fire arrows)",
    "Artillery (+2 range Bombard Towers, Bombard Cannons, Cannon Galleons)",
    "Paper Money (Lumberjacks slowly generate gold in addition to wood)",
    "Bogsveigar (Foot Archers and Unique ships +1 attack)",
    "Lechitic Legacy (Light Cavalry deals trample damage)",
    "Hussite Reforms (Monks and Monastery upgrades gold replaced by food)",
    "Brigandine Armor (Camels and Cavalry Archers +2/+1P armor)",
    "Field Repairmen (Rams regain HP)",
    "Golden Age (All buildings work 10% faster)",
    "Villager's Revenge (Dead villagers become Halberdiers)",
    "Gate Crashing (Ram gold cost replaced by wood cost)",
    "Wootz Steel (Infantry and cavalry attacks ignore armor)",
    "Mahayana (Villagers and monk units take 10% less population space)",
    "Frontier Guards (Camel units and Elephant Archers +4 melee armor)",
    "Comitatenses (Militia-line, Knight-line, and Unique Unit train 50% faster with charge attack)",
    "Fereters (Infantry except Spearmen +30 HP, Warrior Priests +100% heal speed)",
    "Aznauri Cavalry (Cavalry units take 15% less population space)",
    "Pila (Skirmisher attacks strip armour)",
    "Enlistment (Infantry take 15% less population space)",
    "Marshalled Hunters (Foot archers and skirmishers take 15% less population space)",
    "Shigeto Yumi (Unique Unit, Mounted Archers, and Towers attack 15% faster)",
    "Bolt Magazine (Archer-line, Lou Chuans, and War Chariots fire additional projectiles)",
    "Sitting Tiger (Trebuchet units fire additional projectiles)",
    "Ming Guang Armor (Mounted units +4 melee armor)",
    "Thunderclap Bombs (Rocket Carts, Grenadiers detonate when defeated)",
    "Ordo Cavalry (Cavalry regenerates HP in combat)",
    # Mesoamerican DLC — Mapuche, Tupi, Muisca (slots 59-61)
    "Butalmapu (Team: Castle Unique Units and Bolas Riders cost -15%)",
    "Curare (Foot Archers and Fortifications deal poison damage)",
    "Huaracas (Slingers +1 range; train +50% faster)",
    # Viking Sagas — Saxons, Varangians, Danes (slots 62-64).
    "Shield Wall (Infantry gain additional armor when massed)",
    "Gothikon (Varangian Guards throw axes periodically)",
    "Northmen's Fury (Mangonel-line and Catapult Galleons +1 range; Siege Weapons and Siege Warships +40% attack vs buildings)",
]

_BONUS_NAMES: dict[str, str] = json.loads(
    (Path(__file__).parent / "bonus_names.json").read_text(encoding="utf-8"))
_TEAM_BONUS_NAMES: dict[str, str] = json.loads(
    (Path(__file__).parent / "team_bonus_names.json").read_text(encoding="utf-8"))


def _kv_text(text: str) -> str:
    """Make user text safe inside a key-value strings line: `ID "text"`.

    A real newline ends the line — the UT description textarea accepts Enter,
    and one line break split the civ-selection string in two, so the game got an
    unterminated string and the description never showed (issue #38).  The game
    renders a literal \\n as a line break, which is what the user meant.  A bare
    double quote closes the string early; vanilla files escape it as \\".
    Backslashes are left alone so a hand-typed \\n keeps working.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")
    return re.sub(r'(?<!\\)"', r'\\"', text)


def drop_unavailable(entries: list, civ_result: dict, team: bool = False) -> list:
    """`entries` (civ or team bonus picks) less the cards apply_civ left out
    because the player's game version lacks their content — a civ text that
    lists a bonus the build skipped is the 2026-11-15 report's "no Varangian
    Guard bonuses".  One filter for all three routes."""
    br = civ_result.get("bonus_results") or {}
    gone = set(br.get("team_unavailable" if team else "unavailable") or ())
    return [e for e in entries
            if not (isinstance(e, (list, tuple)) and e and int(e[0]) in gone)]


def age_move_texts(civ_result: dict) -> list[str]:
    """The tree's "Available from" moves as one civ bonus line (#149), in the
    game's own wording — the Cumans' "Siege Workshop and Battering Ram
    available in Feudal Age; Capped Ram available in Castle Age".  Moves the
    player unticked ("Show as a civ bonus in-game") aren't recorded.  One
    reader for all three routes."""
    by_age: dict[int, list[str]] = {}
    for age, name in civ_result.get("age_move_bonuses") or ():
        if name not in by_age.setdefault(age, []):
            by_age[age].append(name)
    ages = {1: "Dark", 2: "Feudal", 3: "Castle", 4: "Imperial"}

    def joined(names):
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    parts = [f"{joined(n)} available in {ages[a]} Age" for a, n in sorted(by_age.items())]
    return ["; ".join(parts)] if parts else []


def civ_description(head: str, bonus_texts: list[str], uu_name: str,
                    uts: list[tuple[str, str]], team_texts: list[str]) -> str:
    """The civ-selection description, in the game's own layout — one writer for
    all three build routes (they had drifted: the web route put a space before
    every line break and ended on a dangling \\n; the game accepts both).

    Spaces appear only after a `<b>Section:<b>` tag; no trailing \\n:
      `X civilization\\n\\n• Bonus 1\\n• Bonus 2\\n\\n<b>Unique Unit:<b> \\nUU
      \\n\\n<b>Unique Techs:<b> \\n• UT 1\\n• UT 2\\n\\n<b>Team Bonus:<b> \\nTB`
    Every argument is run through _kv_text, which is idempotent.  Team bonuses
    are one line joined by "; ", as vanilla writes them.

    The Team Bonus section is ALWAYS written ("None" without one): the panel
    shows no Features or Unique Techs text at all for a description lacking
    it, in either layout (#96, probe mod confirmed in game 2026-10-29)."""
    text = (f"{_kv_text(head)} civilization\\n\\n"
            + "\\n".join(f"• {_kv_text(t)}" for t in bonus_texts)
            + f"\\n\\n<b>Unique Unit:<b> \\n{_kv_text(uu_name)}"
            + "\\n\\n<b>Unique Techs:<b> \\n"
            + "\\n".join("• " + _kv_text(ut_selection_text(*ut_name_and_desc(n, d))) for n, d in uts))
    text += ("\\n\\n<b>Team Bonus:<b> \\n"
             + ("; ".join(_kv_text(t) for t in team_texts) if team_texts else "None"))
    while text.endswith("\\n") or text.endswith(" "):
        text = text[:-2] if text.endswith("\\n") else text.rstrip()
    return text


def _tip(text: str) -> str:
    text = _kv_text(text).replace("\\n", " ").strip()
    return text if text.endswith((".", "!", "?")) else text + "."


def civ_tip_lines(slot: int, bonus_texts: list[str], uu_name: str,
                  uts: list[tuple[str, str]], team_texts: list[str]) -> list[str]:
    """The four loading-screen tips for the civ in DAT slot `slot`.

    The game keys them by civ slot, four per civ (IDS_CIVTIPS_1_0 is a Britons
    tip).  They are named keys, not numeric ids like everything else we write,
    and a mod overrides them like any id (confirmed in game 2026-10-26, with
    vanilla civs keeping their own).  Without our lines the replaced civ's
    own tips showed, so every slot is always filled: bonus, unique unit, Castle
    UT, Imperial UT, with further bonuses and the team bonus standing in.
    """
    (c_name, c_desc), (i_name, i_desc) = uts
    main = [f"Civilization bonus: {bonus_texts[0]}" if bonus_texts else None,
            f"Your unique unit is the {uu_name}" if uu_name else None,
            (f"Research {c_name} in your Castle" + (f": {c_desc}" if c_desc else "")) if c_name else None,
            (f"Research {i_name} in your Castle in the Imperial Age" + (f": {i_desc}" if i_desc else ""))
            if i_name else None]
    spare = [f"Civilization bonus: {t}" for t in bonus_texts[1:]] + [f"Team bonus: {t}" for t in team_texts]
    tips = [t if t else (spare.pop(0) if spare else None) for t in main]
    have = [t for t in tips if t] or [f"Civilization bonus: {t}" for t in bonus_texts] or ["Build a strong economy."]
    tips = [t or have[i % len(have)] for i, t in enumerate(tips)]
    return [f'IDS_CIVTIPS_{slot}_{i} "{_tip(t)}"' for i, t in enumerate(tips)]


def hero_string_lines(dat, slot: int, hero_raw: dict | None) -> list[str]:
    """Key-value lines naming the civ's hero: name, "Create X", both tooltips.

    _apply_hero_unit points a NAMED hero at pool string ids (existing campaign
    strings — "an id we did not write shows campaign text"), so every route
    must write these or the hero shows whatever sits there: the CLI route
    never did, and a QA hero showed "Prithviraj" in the Castle and "Scots" on
    the field (2026-10-09).  One helper for all three routes (app, wizard,
    build_all).  Call after _apply_hero_unit, so the tooltip quotes the cost the
    player will actually pay.  [] when the hero has no name — it then keeps its
    vanilla strings, which is what _apply_hero_unit leaves it on.
    """
    hero_raw = hero_raw if isinstance(hero_raw, dict) else {}
    bid = hero_raw.get("base_unit_id")
    name = _kv_text((hero_raw.get("name") or "").strip())
    desc = _kv_text((hero_raw.get("description") or "").strip())
    if bid is None or not name:
        return []
    try:
        dll = dat.civs[slot].units[bid].language_dll_name or -1
    except (IndexError, TypeError, AttributeError):
        dll = -1
    if dll <= 0:
        print(f"       WARNING: hero unit {bid} has no language_dll_name — its name can't be written")
        return []
    # The base hero's own game tooltip, renamed (cost icons, upgrades, stats);
    # plain text only if it has none.
    hover = rich_unit_tooltip(dat, bid, name, desc)
    if hover is None:
        cost = uu_cost_text(dat, slot, bid)
        hover = f"Create <b>{name}<b>" + (f"\\n{desc}" if desc else "") + (f"\\n{cost}" if cost else "")
    return [f'{dll} "{name}"',
            # +1000 is the short "Create X" label, as every vanilla unit's is.
            f'{dll + DLL_CREATION_OFFSET} "Create {name}"',
            f'{dll + 21000} "{hover}"',
            f'{dll + DLL_HELP_OFFSET} "{hover}"']


def ut_name_and_desc(name: str, desc: str) -> tuple[str, str]:
    """(name, description) for a unique tech.

    A name typed with its own parenthetical — "Upgrade 1 (Cavalry attack
    faster)", the workaround players used while descriptions didn't reach the
    selection screen — is split, and the parenthetical is used when the
    description field is empty.  When both are given the name is kept whole:
    dropping text the player typed is worse than an extra bracket.  KM's packed
    "Name (description)" strings take the same split.
    """
    name, desc = (name or "").strip(), (desc or "").strip()
    short, sep, paren = name.partition(" (")
    if desc:
        return name, desc
    if sep and paren.endswith(")"):
        return short, paren[:-1].strip()
    return name, ""


def ut_selection_text(name: str, desc: str) -> str:
    """'Ballistas (Scorpions attack +33% faster)' — the game's own form, which
    leaves out a description's closing full stop."""
    desc = desc.rstrip(".").strip()
    return f"{name} ({desc})" if desc else name


def ut_research_label(name: str, desc: str) -> str:
    return "Research " + ut_selection_text(name, desc)


def vanilla_civ_descriptions(dat_path) -> dict[int, str]:
    """The game's own civ descriptions (sids 120150-120194), from the player's
    key-value strings — already in the modded-strings markup (literal \\n,
    <b>...<b>), so they are re-emitted as they are.

    Why this exists: the engine silently ignores 120150+i overrides unless ALL
    45 vanilla civ description IDs are present in the modded-strings file (the
    KM/NKC pattern). Writing only the modified slots was not enough; we have to
    re-emit vanilla content for the unchanged slots too.

    Read from the player's game, never a bundled copy: until 2026-10-21 this
    came from a copy of aoe2techtree's locale file, and 28 of the 45 had gone
    stale (the Franks without Ordonnance Companies) — every mod re-wrote those
    civs' picker text with old wording.
    """
    import dat_reader
    src = dat_reader.find_game_strings(dat_path)
    if src is None:
        print("  WARNING: the game's strings were not found beside the DAT; the other "
              "civs' descriptions are not re-emitted, so the custom civ's may not show")
        return {}
    out: dict[int, str] = {}
    with open(src, encoding="utf-8") as fh:
        for line in fh:
            m = _KV_LINE_RE.match(line)
            if m and 120150 <= int(m.group(1)) < 120195:
                out[int(m.group(1))] = m.group(2)
    return out


_KV_LINE_RE = re.compile(r'^\s*(\d+)\s+"(.*)"\s*$')


def _ut_name(bonus_id: int | None, castle: bool) -> str:
    """Resolve a UT name from its KM bonus ID."""
    if bonus_id is None:
        return "Castle Unique Technology" if castle else "Imperial Unique Technology"
    table = _UNIQUE_CASTLE_STRINGS if castle else _UNIQUE_IMP_STRINGS
    if 0 <= bonus_id < len(table):
        return table[bonus_id]
    return "Castle Unique Technology" if castle else "Imperial Unique Technology"


def _ut_source(civ_def: dict, group: int) -> tuple[int | None, bool]:
    """(preset id, is it a CASTLE preset) of a UT slot's first effect.

    The pool is the entry's own, not the slot's: a Castle UT can be an
    Imperial preset, and its name lives in the Imperial table.  No entry gives
    (None, the slot's own pool), which _ut_name turns into the generic name."""
    which = "castle_ut" if group == 2 else "imperial_ut"
    entries = get_ut_entries(civ_def, which)
    if not entries:
        return None, group == 2
    return int(entries[0][0]), entries[0][2] == "castle"


def dat_json_files(dat_path, civs_overrides: dict,
                   per_civ_tt: dict[str, bytes] | None = None) -> dict[str, bytes]:
    """The game's own JSON files the data mod overrides, patched for the
    replaced civs: civilizations.json, unitlines.json, dropsites.json and
    futuravailableunits.json (whose greyed buttons follow `per_civ_tt`, the
    mod's CivTechTrees files), keyed by file name.
    One function for all three build routes (they each carried a copy of
    the civilizations.json half).

    Both are read from beside the player's DAT, never a bundled copy (the one
    we shipped was removed 2026-10-21).  Without the player's unitlines.json
    the civ keeps the replaced civ's unique unit line (the AI then can't find
    a custom UU — see patch_unitlines)."""
    from build_civ import _find_adjacent_json
    from added_lines import patch_unitline_roles
    from civ_appender import patch_future_units, patch_unitlines
    out: dict[str, bytes] = {}
    if not civs_overrides:
        return out
    dat_path = Path(dat_path)
    base_civs = _find_adjacent_json(dat_path, "civilizations.json")
    if base_civs is None or not base_civs.exists():
        print("  WARNING: no civilizations.json beside the DAT; the civ picker will show "
              "the replaced civ's name and description")
        return out
    try:
        civ_list = json.loads(base_civs.read_text(encoding="utf-8")).get("civilization_list", [])
        shipped_civ_list = deepcopy(civ_list)
        patch_civilizations_list(civ_list, civs_overrides)
    except Exception as e:                                   # noqa: BLE001
        print(f"  WARNING: Could not generate civilizations.json: {e}")
        return out
    lines_path = _find_adjacent_json(dat_path, "unitlines.json")
    if lines_path is not None and lines_path.exists():
        try:
            lines_doc = json.loads(lines_path.read_text(encoding="utf-8"))
            added = patch_unitlines(lines_doc.setdefault("UnitLines", []), civ_list, civs_overrides)
            joined = patch_unitline_roles(lines_doc["UnitLines"], civs_overrides)
            if added or joined:
                out["unitlines.json"] = json.dumps(lines_doc, indent=2, ensure_ascii=False).encode("utf-8")
            if added:
                print(f"  unitlines.json: a unique-unit line for slot(s) {added}")
            if joined:
                print(f"  unitlines.json: {joined} added unit(s) joined their AI lines")
        except Exception as e:                               # noqa: BLE001
            print(f"  WARNING: Could not patch unitlines.json: {e}")
    else:
        print("  NOTE: no unitlines.json beside the DAT; a custom unique unit keeps the replaced "
              "civ's unit line, so the AI may not train it")
    drops_path = _find_adjacent_json(dat_path, "dropsites.json")
    if any(ov.get("drop_offs") for ov in civs_overrides.values()):
        if drops_path is not None and drops_path.exists():
            try:
                from civ_overrides import patch_dropsites
                drops = json.loads(drops_path.read_text(encoding="utf-8"))
                if n := patch_dropsites(drops, civs_overrides):
                    out["dropsites.json"] = json.dumps(drops, indent=4, ensure_ascii=False).encode("utf-8")
                    print(f"  dropsites.json: {n} drop-off building(s)")
            except Exception as e:                           # noqa: BLE001
                print(f"  WARNING: Could not patch dropsites.json: {e}")
        else:
            print("  WARNING: no dropsites.json beside the DAT; the drop-off buildings won't take resources")
    future_path = _find_adjacent_json(dat_path, "futuravailableunits.json")
    if future_path is not None and future_path.exists():
        try:
            future = json.loads(future_path.read_text(encoding="utf-8"))
            if patch_future_units(future, shipped_civ_list, civs_overrides, per_civ_tt):
                out["futuravailableunits.json"] = json.dumps(future, ensure_ascii=False).encode("utf-8")
        except Exception as e:                               # noqa: BLE001
            print(f"  WARNING: Could not patch futuravailableunits.json: {e}")
    out["civilizations.json"] = json.dumps({"civilization_list": civ_list},
                                           separators=(",", ":")).encode("utf-8")
    return out


def ai_script_files(dat_path, civs_overrides: dict) -> dict[str, bytes]:
    """The game's AI scripts, patched for this mod's civs, keyed by their
    path in the mod — for the UI mod: qa_35 (2026-12-04) saw the Default
    AI load them from there.  Today only the Pastures
    (civ_overrides.patch_ai_pastures), and only when some slot farms
    differently from the game's."""
    from build_civ import _find_adjacent_json
    from civ_overrides import AI_SCRIPTS, patch_ai_pastures
    out: dict[str, bytes] = {}
    base_civs = _find_adjacent_json(Path(dat_path), "civilizations.json") if civs_overrides else None
    if base_civs is None or not base_civs.exists():
        return out
    civ_list = json.loads(base_civs.read_text(encoding="utf-8")).get("civilization_list", [])
    for rel in AI_SCRIPTS:
        ai_path = base_civs.parent.parent / rel
        if not ai_path.exists():
            continue
        try:
            patched = patch_ai_pastures(ai_path.read_bytes().decode("latin-1"), civ_list, civs_overrides)
        except Exception as e:                               # noqa: BLE001
            print(f"  WARNING: Could not patch {ai_path.name}: {e}")
            continue
        if patched is not None:
            out[f"resources/_common/{rel}"] = patched.encode("latin-1")
            print(f"  {ai_path.name}: Pastures for slot(s) "
                  f"{sorted(int(s) for s, ov in civs_overrides.items() if ov.get('pastures')) or 'none'}")
    if not out and any(ov.get("pastures") for ov in civs_overrides.values()):
        print("  WARNING: no AI script of the shape we know; the AI of a Pasture civ won't build Pastures")
    return out


def _build_combined_data_zip(dat,
                              button_pngs: dict[str, bytes],
                              per_civ_tt: dict[str, bytes],
                              mod_name: str = "Custom Civs",
                              dat_jsons: dict[str, bytes] | None = None) -> bytes:
    """Serialize the modified DAT + all supporting data-side assets.

    Ships the game's default 60-entry civilizations.json so the civ picker
    honours modded-strings overrides for descriptions and UU display. After
    the June 6 2026 patch, AoE2 DE validates civilizations.json entry count
    against DAT civ count and silently ignores modded-strings 120150+i for
    the picker UI unless this file is present in the mod.
    """
    import dat_lazy
    dat_bytes = dat_lazy.save_bytes(dat)

    info_json = json.dumps(
        {"Title": mod_name, "CacheStatus": 0, "Description": "", "Author": "",
         "builder_version": _APP_VERSION},
        separators=(",", ":"),
    ).encode("utf-8")

    # NKC's stored zips have a top-level wrapper folder, but those wrappers
    # appear to be NKC's local-backup convention — installing our build with
    # wrappers inside the zip triggers "Failed to load dataset / .gpv" errors
    # and the mod browser flags the mod with an exclamation mark. Files at
    # the zip root is what AoE2 DE actually expects.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("info.json", info_json)
        # The DAT is already raw-deflated (dat_lazy.save_bytes), so deflating it
        # again costs ~1s for no size gain: store it as is.
        zf.writestr("resources/_common/dat/empires2_x2_p1.dat", dat_bytes,
                    compress_type=zipfile.ZIP_STORED)
        # civilizations.json, unitlines.json, futuravailableunits.json: the
        # player's own, patched for the replaced civs (dat_json_files).  The
        # bundled futuravailableunits.json shipped until 2026-10-21 was June's,
        # without the three Viking Sagas civs.
        for name, data in (dat_jsons or {}).items():
            zf.writestr(f"resources/_common/dat/{name}", data)
        for name, data in per_civ_tt.items():
            zf.writestr(f"resources/_common/dat/CivTechTrees/{name}", data)
        for fname, png in button_pngs.items():
            zf.writestr(
                f"resources/_common/wpfg/resources/civ_techtree/{fname}", png)
    return buf.getvalue()


# An id is a number, or a named key such as the loading tips' IDS_CIVTIPS_1_0.
_KV_ID = r'(\d+|IDS_[A-Z0-9_]+)'
_KV_ENTRY = re.compile(r'^' + _KV_ID + r'\s+"(.*)"\s*$', re.S)


def sanitize_kv_strings(content: str) -> tuple[str, list]:
    """The last line of defence for a key-value strings file: every entry `ID "text"`.

    Each route escapes player text with _kv_text where it builds a line, but a
    field that slips past (a multi-line UU description did, and the game then
    ignored the civ's name too — the Safavids civ, 2026-10-10) breaks the file.
    Here a line that doesn't start a new entry is taken as the previous entry's
    text, rejoined with a literal \\n, and a quote inside the text is escaped.
    Returns the content and the ids it had to repair, so the build log can name
    the straggler instead of hiding it.
    """
    entries: list[str] = []
    repaired: set = set()
    for raw in content.split("\n"):
        if not raw.strip():
            continue
        if re.match(_KV_ID + r'\s+"', raw) or not entries:
            entries.append(raw)
        else:
            entries[-1] += "\\n" + raw
            m = re.match(_KV_ID, entries[-1])
            if m:
                repaired.add(int(m.group(1)) if m.group(1).isdigit() else m.group(1))
    out = []
    for e in entries:
        m = _KV_ENTRY.match(e)
        if not m:
            out.append(e)
            continue
        sid, text = m.groups()
        fixed = _kv_text(text)
        if fixed != text:
            repaired.add(int(sid) if sid.isdigit() else sid)
        out.append(f'{sid} "{fixed}"')
    return "\n".join(out) + ("\n" if content.endswith("\n") else ""), sorted(repaired, key=lambda x: (isinstance(x, str), str(x).zfill(12)))


def _is_blank_png(data: bytes) -> bool:
    """True for an image with no picture in it: every pixel identical."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as im:
            return all(lo == hi for lo, hi in im.convert("RGBA").getextrema())
    except OSError:
        return False


def _game_icon_pngs(icon_ids: set[int], dat_path) -> dict[str, bytes]:
    """{file name: PNG} for each icon id that has no PNG yet — not in our
    uniticons/ and not in the game's own wpfg folder — made from the game's
    DDS for it.  Ids the game has no picture for are skipped."""
    import game_art
    from dat_reader import find_unit_icon
    if not icon_ids or not dat_path:
        return {}
    parents = Path(dat_path).resolve().parents
    wpfg = parents[3] / "resources/_common/wpfg/resources/uniticons" if len(parents) > 3 else None
    out: dict[str, bytes] = {}
    for icon_id in sorted(i for i in icon_ids if i is not None and i >= 0):
        name = f"{icon_id:03d}_50730.png"
        if (Path(__file__).parent / "uniticons" / name).exists() or (wpfg and (wpfg / name).exists()):
            continue
        src = find_unit_icon(dat_path, icon_id)
        if src is None:
            continue
        buf = io.BytesIO()
        # Opaque, like the game's own PNGs: the DDS alpha is the player-colour
        # mask, painted Player 1 Blue (game_art.icon_rgb).
        game_art.icon_rgb(src).save(buf, "PNG", optimize=True)
        out[name] = buf.getvalue()
    return out


def _build_combined_ui_zip(ai_stubs: dict[str, bytes],
                            button_pngs: dict[str, bytes],
                            combined_strings: dict[str, str],
                            mod_name: str = "Custom Civs",
                            lang_values: set[int] | None = None,
                            dat_path: str | Path | None = None,
                            icon_ids: set[int] | None = None) -> bytes:
    """Package all UI assets for every civ into one ui zip.

    icon_ids: the civs' unique-unit icons (civilizations.json points the civ
    picker at uniticons/{id:03}_50730.png).  One neither we nor the game ship as
    a PNG — a scenario unit's — is converted from the player's own game icon
    (dat_reader.find_unit_icon), or the picker draws a blank box."""
    info_json = json.dumps(
        {"Title": f"{mod_name} (UI)", "CacheStatus": 0, "Description": "", "Author": "",
         "builder_version": _APP_VERSION},
        separators=(",", ":"),
    ).encode("utf-8")

    # Reverted wrapper folders (see data-zip comment).
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("info.json", info_json)
        for path, data in ai_stubs.items():
            zf.writestr(path, data)
        # Only the mod's own civs get an AI entry (ai_stubs, one per civ).  Every
        # mod used to also ship a repo folder of stubs and a Krakenmeister
        # aiconfig.json, both left over from the Unhinged Empires mod, so its
        # civs ("Golden Bois", ...) showed in every player's AI list.
        for fname, png in button_pngs.items():
            zf.writestr(
                f"resources/_common/wpfg/resources/civ_techtree/{fname}", png)
            zf.writestr(
                f"widgetui/textures/ingame/icons/civ_techtree_buttons/{fname}",
                png)
            if "_hover" not in fname and "_pressed" not in fname:
                civ_fn = fname.removeprefix("menu_techtree_")
                zf.writestr(f"widgetui/textures/menu/civs/{civ_fn}", png)
        uniticons_folder = Path(__file__).parent / "uniticons"
        if uniticons_folder.exists():
            for icon_file in sorted(uniticons_folder.glob("*.png")):
                if not re.match(r"^\d+_\d+\.png$", icon_file.name):
                    continue
                data = icon_file.read_bytes()
                # A shipped icon replaces the game's own, and 27 of ours are
                # blank placeholders: the civ picker drew a blue box for 22
                # civs we never touched (the Poles' Winged Hussar, ...).
                if _is_blank_png(data):
                    continue
                zf.writestr(
                    f"resources/_common/wpfg/resources/uniticons/{icon_file.name}",
                    data,
                )
        for png_name, data in _game_icon_pngs(icon_ids or set(), dat_path).items():
            zf.writestr(f"resources/_common/wpfg/resources/uniticons/{png_name}", data)
        for lang, content in combined_strings.items():
            content, repaired = sanitize_kv_strings(content)
            if repaired and lang == "en":
                print(f"  WARNING: repaired unescaped text in string id(s) {repaired} — "
                      "a newline or quote in a civ's text reached the strings file raw")
            zf.writestr(
                f"resources/{lang}/strings/key-value/"
                f"key-value-modded-strings-utf8.txt",
                content.encode("utf-8"),
            )
        if lang_values:
            # Voices need BOTH the DAT SoundItem remap (assign_all_languages)
            # and the physical .wem files here — the remap alone leaves the
            # engine falling back to Wwise routing, i.e. the replaced slot's
            # original voice (confirmed in-game 2026-09-25).  The files come
            # from the player's own Wwise banks (voice_source); a voice that
            # can't be extracted copies nothing — say so rather than shipping
            # a civ that silently ignores the chosen voice.
            clips, missing, wwise = voice_clips(set(lang_values), dat_path)
            wem_count = 0
            for lang_val in sorted(clips):
                for stem, data in sorted(clips[lang_val].items()):
                    zf.writestr(f"resources/_common/drs/sounds/{stem}.wem", data)
                    wem_count += 1
            if missing:
                where = (f"in {wwise}" if wwise else
                         "— the game's wwise folder was not found next to the DAT")
                print(f"  WARNING: could not extract voice files for language "
                      f"value(s) {missing} {where}")
                print("           Those civs will use the replaced slot's original "
                      "voice in-game, not the chosen one.")
            if wem_count:
                print(f"  [voice] bundled {wem_count} .wem file(s) for "
                      f"{len(lang_values) - len(missing)} language(s)")
    return buf.getvalue()



def build_mod(config_path: Path, dat_path: Path, out_path: Path) -> None:
    config    = json.loads(config_path.read_text(encoding="utf-8"))
    mod_name  = config.get("mod_name", "Custom Mod")
    civ_defs  = config.get("civs", [])

    print(f"Mod: {mod_name!r}  ({len(civ_defs)} civs)")
    print(f"Loading DAT: {dat_path}")
    dat  = load_dat(dat_path)
    info = dat_info(dat)
    print(f"  {info['num_civs']} civs, {info['num_units_per_civ']} units/civ, "
          f"{info['num_techs']} techs, {info['num_effects']} effects")

    ct_folder = _find_civ_techtrees_folder(dat_path)

    # Accumulated UI assets across all civs.
    ai_stubs:   dict[str, bytes] = {}
    button_pngs: dict[str, bytes] = {}
    per_civ_tt: dict[str, bytes] = {}
    string_lines: dict[str, list[str]] = {lang: [] for lang in LANGUAGES}
    # Maps DAT slot → (name_string_id, uu_icon_id) for civilizations.json patching.
    civs_overrides: dict[int, dict] = {}

    # Fixed, non-per-civ strings for bonus 308/309/310's shared unit slots.
    # Written once, unconditionally — harmless if this build has no civ
    # using those bonuses.
    from civ_appender import FIXED_UNIT_NAME_STRINGS
    for lang in LANGUAGES:
        for sid, text in FIXED_UNIT_NAME_STRINGS:
            string_lines[lang].append(f'{sid} "{text}"')

    # Pre-compute which techtree positions will be replaced by custom civs so
    # we can skip writing vanilla names for those positions.  AoE2 DE key-value
    # string files are first-definition-wins, so writing "Britons" first then
    # "Horsey Boys" second would leave the vanilla name in place.
    replaced_name_sids: set[int] = set()
    for entry in civ_defs:
        _jp = Path(entry["json"])
        if not _jp.exists():
            continue
        _slot = _find_civ_slot(dat, entry["replace"])
        if _slot is None:
            continue
        _sid = civ_name_sid(dat.civs[_slot].name, dat_path, slot=_slot)
        if _sid is not None:
            replaced_name_sids.add(_sid)

    # NOTE: Custom civ strings are written FIRST (in the loop below), and
    # vanilla civ name fallbacks are written LAST (after the loop). This
    # mirrors NapKingCole's Unhinged Empires structure, which is known to
    # render civ-picker descriptions correctly in-game. Our earlier output
    # (vanilla-first, custom-last) did not — even with no duplicate IDs.

    lang_assignments: list[tuple[int, int]] = []
    report_civs: list[dict] = []        # build_report.civ_entry, one per civ

    for entry in civ_defs:
        json_path    = Path(entry["json"])
        replace_name = entry["replace"]

        if not json_path.exists():
            print(f"  ERROR: {json_path} not found — skipping")
            report_civs.append(build_report.civ_entry(
                json_path.stem, replace_name, file=json_path.name, error="file not found"))
            continue

        raw     = json.loads(json_path.read_text(encoding="utf-8"))
        if is_civbuilder_v1(raw):
            civ_def = _schema_to_draft(raw)
            print(f"  (Empire Forge format detected — converted via civ_schema)")
        else:
            civ_def = raw
        alias = civ_def.get("alias", json_path.stem)

        slot = _find_civ_slot(dat, replace_name)
        if slot is None:
            print(f"  ERROR: No civ named {replace_name!r} in DAT — skipping {alias!r}")
            report_civs.append(build_report.civ_entry(
                alias, replace_name, file=json_path.name, error="that civ isn't in the game data"))
            continue

        ui_civ_name = dat.civs[slot].name
        # Slot-keyed via the live roster, so a civ a DLC added is usable the day
        # it ships rather than being refused for missing the frozen list.
        name_sid = civ_name_sid(ui_civ_name, dat_path, slot=slot)
        if name_sid is None:
            print(f"  ERROR: no civ-picker name string id for {replace_name!r} "
                  f"(DAT name {ui_civ_name!r}, slot {slot}) — is civilizations.json "
                  f"missing beside the DAT? Skipping {alias!r}.")
            report_civs.append(build_report.civ_entry(
                alias, replace_name, file=json_path.name, error="no civ-picker name for that civ"))
            continue

        print(f"\n  [{slot}] {replace_name!r} → {alias!r}  (string ID {name_sid})")

        # Apply civ to DAT (modifies dat in place).
        with build_report.capture() as civ_log:
            civ_result, uu_info = apply_civ_with_overrides(dat, civ_def, slot)
        report_civs.append(build_report.civ_entry(
            alias, replace_name, civ_result, log=civ_log.getvalue(), file=json_path.name,
            saved=raw.get("saved_with")))
        lang_assignments.append((civ_result["civ_index"], civ_result["lang_val"]))

        # Resolve UT names from bonus IDs.
        # Empire Forge files carry the user's own UT name; only KM files need the
        # bonus-table lookup, which packs "Name (desc)" together and is keyed on
        # the FIRST effect's slot id. Matches app.py's two doors.
        castle_ut_name = (
            (civ_def.get("castle_ut") or {}).get("name")
            or _ut_name(*_ut_source(civ_def, 2))
        )
        imp_ut_name = (
            (civ_def.get("imperial_ut") or {}).get("name")
            or _ut_name(*_ut_source(civ_def, 3))
        )
        # Enrich civ_result with UT names so _patch_per_civ_techtree can update node labels.
        civ_result["castle_ut_name"] = castle_ut_name
        civ_result["imp_ut_name"]    = imp_ut_name
        # The description field — read here too.  This route used to ignore it,
        # so a wizard civ built from Build Mod showed "Name" on the civ
        # selection screen while the wizard's own build showed "Name
        # (description)": one field, two routes, two readers.
        castle_ut_desc = ((civ_def.get("castle_ut") or {}).get("description") or "").strip() \
            if isinstance(civ_def.get("castle_ut"), dict) else ""
        imp_ut_desc = ((civ_def.get("imperial_ut") or {}).get("description") or "").strip() \
            if isinstance(civ_def.get("imperial_ut"), dict) else ""

        # UT string IDs: real existing vanilla ids from
        # civ_appender.CAMPAIGN_STRING_POOL (see that module's docstring —
        # brand-new high-range ids never worked in-game). The DAT tech's
        # language_dll_name now points here, so the in-game Castle UT button
        # label resolves to our custom name instead of falling back to the
        # vanilla tech text.
        castle_ut_sid = civ_result["castle_ut_sid"]
        imp_ut_sid    = civ_result["imp_ut_sid"]
        castle_ut_desc_sid = civ_result["castle_ut_desc_sid"]
        imp_ut_desc_sid    = civ_result["imp_ut_desc_sid"]
        castle_ut_help_sid = civ_result["castle_ut_help_sid"]
        imp_ut_help_sid    = civ_result["imp_ut_help_sid"]

        hero_lines = hero_string_lines(dat, slot, civ_def.get("hero_unit"))
        civs_overrides[slot] = {
            "name_sid": name_sid,
            "icon_id": uu_info["icon_id"] if uu_info else None,
            # civilizations.json carries its OWN separate UU metadata block
            # (unique_unit_id/elite_unique_unit_id/unique_unit_string_ids/
            # unique_unit_upgrade_id) — confirmed via a live build that this
            # is NEVER touched otherwise, so an overwritten civ keeps
            # pointing at the ORIGINAL vanilla civ's UU here (e.g. Britons
            # stayed on Longbowman/unit 8/string 5107 even after a custom
            # Gendarme UU was correctly wired into the DAT itself). Whatever
            # in-game UI surface reads this block (separate from the per-unit
            # language_dll_help tooltip, which IS correctly written) would
            # keep showing stale/unrelated content. KM's own civbuilder
            # (createCivilizationsJson.js) sidesteps this by never setting
            # these fields at all when generating a FRESH file; since we
            # instead PRESERVE the vanilla civ's original block by carrying
            # the whole entry forward, we must explicitly overwrite it here.
            "uu_unit_id":    uu_info["unit_id"]  if uu_info else None,
            "uu_elite_id":   uu_info["elite_id"] if uu_info else None,
            "uu_upgrade_tech_id": civ_result.get("km_uu_elite_tech_id"),
            # The civ's own UTs, for civilizations.json (patch_civilizations_list).
            "castle_ut_tech_id": civ_result.get("castle_ut_tech_id"),
            "imp_ut_tech_id":    civ_result.get("imp_ut_tech_id"),
            # "+ Add Unit" lines: their AI role (added_lines.patch_unitline_roles).
            "added_lines":       civ_result.get("added_lines") or [],
            # Drop-off buildings, for dropsites.json (civ_overrides.patch_dropsites).
            "drop_offs":         civ_result.get("drop_offs") or [],
            # Its Pasture Mill upgrades, for the AI script (civ_overrides.patch_ai_pastures).
            "pastures":          __import__("civ_overrides").pasture_ai(civ_result),
            "uu_name_sid":   uu_info["dll_name"] if uu_info else None,
            "uu_desc_sid":   uu_info["dll_help"] if uu_info else None,
        }
        # Display name: prefer the resolved UU (vanilla or KM-custom, both
        # handled by _resolve_uu_info in apply_civ_with_overrides); fall back to the KM UU name
        # table only for the two still-unimplemented custom indices (Monkey
        # Boy 47, Warrior Monk 75).
        # Read via the accessor, not bonuses[1][0]: line 460 above converts an
        # Empire Forge file to a draft, so this function sees both civ_def
        # shapes and the KM slot only exists in one of them.
        _km_uu_idx = get_km_uu_index(civ_def)
        # Escaped once here: every use below is a strings line (the comparison
        # with _KM_UU_NAMES is unaffected, since those names need no escaping).
        uu_display = _kv_text(uu_info["name"] if uu_info
                              else _KM_UU_NAMES.get(_km_uu_idx, "Unique Unit"))
        # Also look up the elite unit's dll_name for string writes.
        uu_elite_dll: int | None = None
        uu_elite_name: str | None = None
        if uu_info:
            elite_uid = uu_info.get("elite_id")
            if elite_uid is not None and elite_uid != uu_info["unit_id"]:
                try:
                    eu2 = dat.civs[slot].units[elite_uid]
                    uu_elite_dll  = eu2.language_dll_name
                    uu_elite_name = f"Elite {uu_display}"
                except (IndexError, AttributeError):
                    pass

        # Build civ selection screen description.
        # The wizard writes the blurb to `tagline` and nothing ever writes
        # `description`, so prefer tagline and keep description as the KM-import
        # fallback. This matches _draft_to_civ_def, which maps tagline ->
        # civ_def["description"]. One key, chosen in normalize(), is the fix.
        # Player text goes into `ID "text"` lines: a newline or quote in it breaks
        # the file (the wizard route already escaped these; this one did not).
        description = _kv_text(civ_def.get("tagline") or civ_def.get("description", "") or "")
        alias_kv = _kv_text(alias)
        civ_bonuses        = drop_unavailable(get_civ_bonuses(civ_def), civ_result)
        team_bonus_entries = drop_unavailable(get_team_bonuses(civ_def), civ_result, team=True)

        bonus_texts = []
        for entry in civ_bonuses:
            if not isinstance(entry, list):
                continue
            mult = entry[1] if len(entry) > 1 else 1
            if txt := _BONUS_NAMES.get(str(entry[0]), ""):
                bonus_texts.append(txt + (f" [x{mult}]" if mult > 1 else ""))
        bonus_texts += [custom_bonus.card_text(card) for card in card_homes(civ_def)["civ"]]
        bonus_texts += age_move_texts(civ_result)
        tb_lines = [t for t in (_TEAM_BONUS_NAMES.get(str(e[0]), "")
                                for e in team_bonus_entries if isinstance(e, list)) if t]
        # Library cards picked as team bonuses (#54).
        tb_lines += team_card_texts(civ_def)
        uts = [(castle_ut_name, castle_ut_desc), (imp_ut_name, imp_ut_desc)]
        full_desc = civ_description(description or alias_kv, bonus_texts, uu_display, uts, tb_lines)

        # Strings: one line per civ per language (all langs get same English text).
        # Description string ID follows KM's offset: 120150 - 10271 = 109879 above name_sid.
        tips = civ_tip_lines(slot, bonus_texts, uu_display,
                             [ut_name_and_desc(n, d) for n, d in uts], tb_lines)
        for lang in LANGUAGES:
            string_lines[lang].append(f'{name_sid} "{alias_kv}"')
            string_lines[lang].extend(hero_lines)
            string_lines[lang].extend(tips)
            string_lines[lang].append(
                f'{name_sid + 80000} "Click to play as {alias_kv}."')
            string_lines[lang].append(
                f'{name_sid + 109879} "{full_desc}"')
            # name_sid/desc_sid are two SEPARATE real existing-id pool slots
            # (civ_appender.CAMPAIGN_STRING_POOL) — NOT arithmetic offsets of
            # one base id, which never worked in-game. name_sid covers BOTH
            # the button label (language_dll_name) AND the hover
            # (language_dll_description) — both point at the same id on the
            # DAT tech, so the hover shows the same short text as the
            # button rather than a distinct "Research X — description"
            # line; that's an accepted simplification (matches the
            # convention already used for km_custom_uu.py and bonus
            # 308/309/310). desc_sid covers both the full tooltip and the
            # F1 tech-tree text. The KM catalog packs "Name (description)"
            # into one string; split so the button label matches vanilla
            # style (just the name) and the tooltip shows the description
            # after the cost token.
            for name_sid_ut, desc_sid_ut, help_sid_ut, full, typed_desc in (
                (castle_ut_sid, castle_ut_desc_sid, castle_ut_help_sid, castle_ut_name, castle_ut_desc),
                (imp_ut_sid, imp_ut_desc_sid, imp_ut_help_sid, imp_ut_name, imp_ut_desc),
            ):
                short, desc = ut_name_and_desc(full, typed_desc)
                short, desc = _kv_text(short), _kv_text(desc)
                string_lines[lang].append(f'{name_sid_ut} "{short}"')
                # +1000 holds "Research Name (description)", as every vanilla
                # unique tech does — the civ selection pane lists UTs from it.
                string_lines[lang].append(
                    f'{name_sid_ut + DLL_CREATION_OFFSET} "{ut_research_label(short, desc)}"')
                # Castle UI reads name_sid+21000 for UT button hover tooltips.
                # UT_POOL_OFFSET uses 44000-range SIDs so +21000 = 65000-range, which
                # is safe and overridable (unlike the old 70000-range where +21000
                # landed in 91000-range civ-picker DLL strings, e.g. 91300 = Burmese).
                ut_hover = f"Research <b>{short}<b> (<cost>)"
                if desc:
                    ut_hover += f"\\n{desc}"
                string_lines[lang].append(f'{name_sid_ut + 21000} "{ut_hover}"')
                # INERT, kept deliberately: language_dll_help does NOT point here.
                # _make_tech sets lang_help=name_sid+21000 (65209 for civ 24), while
                # help_sid_ut comes from UT_HELP_POOL_OFFSET (60051) — different ids.
                # Nothing reads this write.  It is left in place because it is
                # harmless (60000-68999 are campaign narrative strings this mod does
                # not otherwise touch) and this path is verified working; removing it
                # would be a change with no upside.  Do not copy it into a new
                # builder, and do not "fix" a tooltip by writing here.
                string_lines[lang].append(f'{help_sid_ut} "{ut_hover}"')
                string_lines[lang].append(
                    f'{name_sid_ut + DLL_TECH_TREE_OFFSET} "{short}"')
            # Bonus-specific research buttons (e.g. Imperial Scorpion, Royal
            # Battle Elephant, Royal Lancer — bonuses 308/309/310). civ_appender
            # surfaces these via bonus_results["extra_tech_strings"] since they
            # aren't part of the castle_ut/imp_ut slots.
            for ext in civ_result["bonus_results"].get("extra_tech_strings", []):
                sid, name = ext["sid"], ext["name"]
                string_lines[lang].append(f'{sid} "{name}"')
                _ext_label = ext.get("label") or f"Research {name}"
                _ext_help = ext.get("hover") or f"Research <b>{name}<b> (<cost>)"
                string_lines[lang].append(f'{sid + DLL_CREATION_OFFSET} "{_ext_label}"')
                string_lines[lang].append(f'{sid + DLL_HELP_OFFSET} "{_ext_help}"')
                string_lines[lang].append(f'{sid + 150000} "{name}"')
                # The research button's hover is description+20000 = name+21000,
                # as app.py and wizard_build.py already write.
                string_lines[lang].append(f'{sid + 21000} "{_ext_help}"')
            _owned_sids: set[int] = set()
            # KM-custom UU units' OWN name/help strings (the actual in-game
            # selection-panel/training-queue text, distinct from the
            # dll_name+10000/+100000 tech-tree-viewer block below). Without
            # this, a custom UU keeps showing its cloned base unit's
            # original name (e.g. a campaign hero's name for Gendarme).
            for ext in civ_result["bonus_results"].get("extra_unit_strings", []):
                # sid+DLL_CREATION_OFFSET (name+1000) is what the engine
                # actually reads for the Castle "create unit" button/elite
                # tech description (km_custom_uu.py and the bonus 308/309/310
                # upgrade tech both set their creation/description field to
                # exactly this id) — must be written explicitly, same
                # reasoning as the Castle/Imperial UT block above.
                # desc_sid (=sid+DLL_HELP_OFFSET, computed by civ_appender)
                # is the full tooltip.
                sid, name = ext["sid"], ext["name"]
                string_lines[lang].append(f'{sid} "{name}"')
                string_lines[lang].append(
                    f'{sid + DLL_CREATION_OFFSET} "Create {name}"')
                help_text = ext.get("help_text", name)
                desc_sid = ext.get("desc_sid", sid)
                string_lines[lang].append(f'{desc_sid} "{help_text}"')
                _owned_sids |= {sid, sid + DLL_CREATION_OFFSET, desc_sid}
                # The Castle "create unit" button's EXTENDED hover tooltip
                # for a UNIT (as opposed to a tech's research-button
                # tooltip) is read from name+21000, NOT name+100000 — a
                # separate string slot the engine derives from
                # language_dll_creation+20000 with no corresponding DAT
                # field of its own. Confirmed live: the user saw exactly
                # this text in-game for Elite Budget Knight while the
                # name+100000 entry never showed. See
                # civ_appender._extended_tooltip_sid's docstring.
                if "ext_sid" in ext:
                    string_lines[lang].append(
                        f'{ext["ext_sid"]} "{ext.get("ext_text", name)}"')
                    _owned_sids.add(ext["ext_sid"])

            def _put(sid_: int, text: str) -> None:
                """Write a string unless extra_unit_strings already owns that id.

                For a KM-custom UU, uu_dll IS the extra_unit_strings sid, so the
                block below used to re-emit the tooltip ids with a bare unit
                name.  That left two conflicting definitions of one string and
                relied on the engine preferring the first — an assumption that
                was never verified.  Not emitting the weaker line at all removes
                the question (issue #34).
                """
                if sid_ not in _owned_sids:
                    string_lines[lang].append(f'{sid_} "{text}"')

            # UU name strings for civ selection tech tree display.
            if uu_info:
                uu_dll = uu_info["dll_name"]
                # Hover text quotes the cost the player is actually charged —
                # read from the DAT after _apply_uu_overrides, so a UU with a
                # cost override no longer advertises the vanilla price.
                _cost  = uu_cost_text(dat, slot, uu_info.get("unit_id"))
                _hover = f"Create <b>{uu_display}<b>" + (f"\\n{_cost}" if _cost else "")
                # +1000 is the Castle "Create <Unit>" button label (language_dll_creation).
                # Only write for renamed UUs to avoid unnecessarily overwriting vanilla strings
                # that other civs' units may share.
                # A renamed vanilla UU owns pool ids now (_own_renamed_uu_strings),
                # so these writes no longer reach the civ that really has the unit.
                is_renamed = (uu_display != _KM_UU_NAMES.get(get_km_uu_index(civ_def), uu_display)
                              or (uu_info.get("vanilla") and uu_owns_strings(uu_dll)))
                if is_renamed:
                    _put(uu_dll, uu_display)
                    _put(uu_dll + DLL_CREATION_OFFSET, f"Create {uu_display}")
                _put(uu_dll + 10000, uu_display)
                # Castle train-button hover reads name+21000. KM-custom UUs
                # write this via extra_unit_strings/ext_sid. An unchanged
                # vanilla UU keeps the game's own, richer tooltip — except where
                # that slot holds something else (the Ratha), which is the
                # "stale string" this used to overwrite unconditionally for.
                _hover = renamed_uu_tooltip(dat, slot, uu_info, uu_info.get("unit_id"),
                                            _kv_text(uu_display), "", _hover)
                _keep = keeps_vanilla_hover(uu_info, uu_dll, is_renamed, "",
                                            dat, slot, uu_info.get("unit_id"))
                if not _keep:
                    _put(uu_dll + DLL_HELP_OFFSET, _hover)
                    _put(uu_dll + 21000, _hover)
            if uu_elite_dll and uu_elite_name:
                _ecost  = uu_cost_text(dat, slot,
                                       uu_info.get("elite_id") if uu_info else None)
                _ehover = f"Create <b>{uu_elite_name}<b>" + (f"\\n{_ecost}" if _ecost else "")
                _put(uu_elite_dll, uu_elite_name)
                _put(uu_elite_dll + DLL_CREATION_OFFSET, f"Create {uu_elite_name}")
                _put(uu_elite_dll + 10000, uu_elite_name)
                _ehover = renamed_uu_tooltip(dat, slot, uu_info, (uu_info or {}).get("elite_id"),
                                             _kv_text(uu_elite_name), "", _ehover)
                if not keeps_vanilla_hover(uu_info, uu_elite_dll,
                                           bool(uu_info) and is_renamed, "",
                                           dat, slot, (uu_info or {}).get("elite_id")):
                    _put(uu_elite_dll + DLL_HELP_OFFSET, _ehover)
                    _put(uu_elite_dll + 21000, _ehover)

        # Button PNGs (104×104 civ picker emblem).
        # Use the canonical civTechTrees name (e.g. "britons"), not the DAT
        # internal name (e.g. "british") — the game loads icons by canonical name.
        flag_png = _decode_flag(civ_def)
        if flag_png:
            fn = _canonical_techtree_id(ui_civ_name, dat_path, slot=slot).lower()
            for variant in ("", "_hover", "_pressed"):
                button_pngs[f"menu_techtree_{fn}{variant}.png"] = flag_png

        # AI stubs.
        ai_name = f"{alias} AI (pre-alpha)"
        ai_stubs[f"resources/_common/ai/{ai_name}.ai"]  = b""
        ai_stubs[f"resources/_common/ai/{ai_name}.per"] = AI_PER_STUB

        # Per-civ CivTechTrees JSON.
        if ct_folder:
            vanilla_tt_name = _canonical_techtree_id(ui_civ_name, dat_path, slot=slot)
            per_civ_path = ct_folder / f"{vanilla_tt_name}.json"
            if per_civ_path.exists():
                patched = _patch_per_civ_techtree(per_civ_path, civ_def, dat, slot,
                                                    civ_result=civ_result)
                if patched is not None:
                    per_civ_tt[f"{vanilla_tt_name}.json"] = patched

    # Fill in vanilla (unpatched) per-civ CivTechTrees JSONs for every civ not
    # already overridden.
    if ct_folder:
        for json_file in sorted(ct_folder.glob("*.json")):
            if json_file.name not in per_civ_tt:
                per_civ_tt[json_file.name] = json_file.read_bytes()

    # Vanilla civ-name fallbacks: AFTER all custom civ entries, fill in the
    # remaining slots so the picker still shows correct names for unmodified
    # civs. First-definition-wins keeps custom entries above untouched.
    for entry in civ_roster(dat_path)[1:]:          # slot 0 is Gaia
        sid = entry["name_sid"]
        if sid is None or sid in replaced_name_sids:
            continue
        vanilla_name = entry["name"]
        for lang in LANGUAGES:
            string_lines[lang].append(f'{sid} "{vanilla_name}"')
            string_lines[lang].append(f'{sid + 80000} "Click to play as {vanilla_name}."')

    # Vanilla civ-description fallbacks: re-emit 120150+i for positions 0-44
    # so the full block is present (KM/NKC ship this — see project memory).
    # (Previously suspected of crashing the lobby; turned out to be a corrupted
    # Steam game-file install masquerading as a mod bug. See feedback memory.)
    # Descriptions exist only for the original 45 civs, indexed Britons = 0.
    _replaced_pos = {sid - 10271 for sid in replaced_name_sids}
    civ_descriptions = vanilla_civ_descriptions(dat_path)
    for i in range(45):
        if i in _replaced_pos:
            continue
        sid = 120150 + i
        text = civ_descriptions.get(sid)
        if text is None:
            continue
        for lang in LANGUAGES:
            string_lines[lang].append(f'{sid} "{text}"')

    # Combine string lines per language, sorted by numeric ID into contiguous
    # blocks (matches NKC's known-good mod's structure). Insertion order also
    # works in-game but leaves the picker description ignored by the engine;
    # NKC's contiguous-block layout is the only known pattern where 120150+i
    # overrides actually render in the picker UI.
    #
    # Tie-break MUST be insertion order, not the line's own text — sorting
    # ties alphabetically silently breaks "first-definition-wins" whenever
    # two DIFFERENT call sites legitimately write different text to the SAME
    # id (e.g. a bare unit name from one block + a richer formatted tooltip
    # from another — alphabetical comparison picked the bare text every
    # time, purely because its first letter sorted earlier, discarding the
    # richer one regardless of which was actually written first). Confirmed
    # via a live build: Gendarme's help text was silently shadowed this way.
    def _sort_key(indexed_line: tuple[int, str]) -> tuple[int, int]:
        idx, line = indexed_line
        try:
            return (int(line.split(" ", 1)[0]), idx)
        except ValueError:
            return (10**9, idx)

    combined_strings = {
        lang: "\n".join(line for _, line in sorted(enumerate(lines), key=_sort_key)) + "\n"
        for lang, lines in string_lines.items()
        if lines
    }

    with build_report.capture() as pack_log:
        # civilizations.json and unitlines.json, patched for the replaced civs.
        dat_jsons = dat_json_files(dat_path, civs_overrides, per_civ_tt)

        # Batch language/voice assignment using KM's 3-phase algorithm.
        print("\nAssigning languages (KM 3-phase)…")
        assign_all_languages(dat, lang_assignments)

        print(f"\nBuilding combined mod zip → {out_path}")
        prefix = config.get("prefix", mod_name.lower().replace(" ", "_"))
        data_zip = _build_combined_data_zip(dat, button_pngs, per_civ_tt, mod_name=mod_name,
                                             dat_jsons=dat_jsons)
        unique_lang_values = {lang_val for _, lang_val in lang_assignments}
        ai_stubs.update(ai_script_files(dat_path, civs_overrides))       # the game's AI, patched (Pastures)
        ui_zip   = _build_combined_ui_zip(ai_stubs, button_pngs, combined_strings, mod_name=mod_name,
                                          lang_values=unique_lang_values, dat_path=dat_path,
                                          icon_ids={ov.get("icon_id") for ov in civs_overrides.values()})

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as outer:
        outer.writestr(f"{prefix}-data.zip", data_zip)
        outer.writestr(f"{prefix}-ui.zip",   ui_zip)
        outer.writestr(f"{prefix}-build-report.txt", build_report.make_report(
            mod_name, dat_path, report_civs, log=pack_log.getvalue()))

    size_mb = out_path.stat().st_size / 1024 / 1024
    print(f"  → {out_path}  ({size_mb:.1f} MB)")
    print("Done.")
    print()
    print("Known bonus limitations (partial implementation):")
    print("  [105] Economic upgrades −40% food, one age earlier — IMPLEMENTED "
          "(Burgundian shim techs re-pointed per civ).")
    print("  [283] Chemistry + Hand Cannoneer in Castle Age — IMPLEMENTED (Castle Age gate clone).")
    print("  [352] Siege Engineers in Castle Age — IMPLEMENTED (Jurchen prereq-slot mechanism).")
    print("        Limited by available prereq slots in tech 377; raises RuntimeError if slots fill up.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a multi-civ AoE2 DE mod from a config JSON."
    )
    parser.add_argument("config", help="Path to mod config JSON")
    parser.add_argument("--dat",  help="Path to empires2_x2_p1.dat (auto-detected if omitted)")
    parser.add_argument("--out",  help="Output zip filename")
    args = parser.parse_args()

    config_path = Path(args.config)
    if not config_path.exists():
        print(f"ERROR: Config not found: {config_path}")
        sys.exit(1)

    dat_path = Path(args.dat) if args.dat else find_game_dat()
    if not dat_path:
        print("ERROR: Could not auto-detect game DAT. Use --dat /path/to/dat")
        sys.exit(1)

    config   = json.loads(config_path.read_text(encoding="utf-8"))
    prefix   = config.get("prefix", config.get("mod_name", "mod").lower().replace(" ", "_"))
    out_path = Path(args.out) if args.out else Path(f"{prefix}.zip")

    build_mod(config_path, dat_path, out_path)


if __name__ == "__main__":
    main()
