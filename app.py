#!/usr/bin/env python3
"""
app.py — Flask web UI for the AoE2 DE Civ Builder.

Routes:
  GET  /              Upload page (step 1)
  POST /upload        Process uploaded KM JSON files → configure page
  GET  /configure     Drag-and-drop civ ordering + vanilla slot assignment (step 2)
  POST /build         Run the build pipeline → results page
  GET  /results       Per-civ bonus report + download link (step 3)
  GET  /download      Serve the built mod zip
"""

import collections
import contextlib
import functools
import hashlib
import io
import json
import os
import re
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from flask import (Flask, flash, jsonify, redirect, render_template,
                   request, send_file, send_from_directory, session, url_for)

from bonus_names import bonus_name, skip_reason
import custom_bonus
from voice_source import voice_values
from build_all import (_build_combined_data_zip, _build_combined_ui_zip, ai_script_files, dat_json_files,
                       _ut_name, _ut_source, _BONUS_NAMES, _TEAM_BONUS_NAMES,
                       _UNIQUE_CASTLE_STRINGS, _UNIQUE_IMP_STRINGS,
                       _kv_text, ut_name_and_desc, ut_selection_text, ut_research_label,
                       hero_string_lines, civ_tip_lines, civ_description, drop_unavailable, age_move_texts)
from build_civ import (
    AI_PER_STUB, LANGUAGES, KM_TECHTREE_ORDER,
    _find_civ_slot, _civ_techtree_index, _civ_file_name,
    _decode_flag, _find_civ_techtrees_folder,
    _patch_per_civ_techtree, _canonical_techtree_id,
    civ_name_sid, civ_roster,
    _find_adjacent_json, uu_cost_text, keeps_vanilla_hover, rich_unit_tooltip,
    renamed_uu_tooltip, uu_owns_strings,
)
from civ_overrides import apply_civ_with_overrides
from civ_appender import (assign_all_languages, button_layout_preview,
                          _str_id, STRING_BASE, STRING_BLOCK_SIZE,
                          STR_CASTLE_UT, STR_IMPERIAL_UT,
                          DLL_CREATION_OFFSET, DLL_HELP_OFFSET, DLL_TECH_TREE_OFFSET,
                          _ARCH_REP_CIVS,
                          get_civ_bonuses, get_team_bonuses, get_km_uu_index,
                          team_card_texts, card_homes, _KM_UU_NAMES)
from dat_reader import (find_game_dat, find_civtechtrees, load_civ_era_exclusions, load_dat,
                         remember_dat_path)
from update_check import check_for_update
import build_report
from version import __version__

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", os.urandom(24))
# The browser revalidates every static file (a cheap 304 from a local server)
# instead of guessing a freshness time from Last-Modified: an update otherwise
# ran the new app with last version's builder.js (a player saw old assets on
# first launch of 2.7.0-preview.1).  The ?v= below makes the swap immediate.
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0


@app.url_defaults
def _static_version(endpoint, values):
    # Pages only: an API answer's icon URLs are data the scripts compare and
    # build on, and max-age=0 already keeps them fresh.
    if endpoint == "static" and not request.path.startswith("/api/"):
        values.setdefault("v", __version__)

SESSIONS_DIR = Path(tempfile.gettempdir()) / "aoe2civbuilder"
SESSIONS_DIR.mkdir(exist_ok=True)

# Shared parsed DatFile objects — keyed by path; all endpoints share this cache
# so the DAT is only parsed once regardless of which endpoint hits it first.
_DAT_OBJ_CACHE: dict[str, Any] = {}

def _clean_path(raw: str | None) -> str:
    """A pasted path without surrounding whitespace or quotes.

    Windows' "Copy as path" (right-click, or Ctrl+Shift+C) wraps the path in
    double quotes, and a quoted path never exists on disk — the reported
    "EF can't find my DAT" after the player had found it themselves.
    """
    s = (raw or "").strip()
    while len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].strip()
    return s


def _get_dat(dat_path: str):
    """Return cached DatFile; parse and cache on first call (shared across endpoints)."""
    if dat_path not in _DAT_OBJ_CACHE:
        _DAT_OBJ_CACHE[dat_path] = load_dat(dat_path)
    return _DAT_OBJ_CACHE[dat_path]

# Read-only DAT cache keyed by path — used only for cost lookups, never mutated.
_DAT_COSTS_CACHE: dict[str, dict] = {}

# UU stat cache — keyed by dat_path → {km_idx: stats_dict}
_UU_STATS_CACHE: dict[str, dict] = {}

# Bump this when _UU_TRAITS changes so stale disk caches are automatically invalidated.
_UU_STATS_DISK_VERSION = 9  # bumped: "ignores_armor", the base unit's own (#210)

def _cache_dir() -> Path:
    """Per-user, so it survives restarts: next to the code it lands in the
    one-file exe's temp folder (wiped every launch) or a read-only MSIX install."""
    return custom_bonus.data_dir() / "cache"


def _uu_stats_cache_path(dat_path: str) -> Path:
    h = hashlib.md5(dat_path.encode()).hexdigest()[:10]
    return _cache_dir() / f"uu_stats_{h}.json"


def _uu_table_fingerprint() -> str:
    """Fingerprint of the UU table the cached stats were computed from.

    The cache keyed on DAT mtime alone, which is only half the story: the stats
    are produced by walking `_KM_UU_TECHS`, so ADDING a unit leaves a valid
    cache that simply has no entry for it.  That is exactly what happened when
    Viking Sagas added the Hearth Troop, Jarl and Jomsviking — the catalog
    offered them and every stat popup said "No stats available", with a DAT
    that could answer perfectly well sitting right there.  Fingerprinting the
    table means the next DLC invalidates the cache by itself.
    """
    import civ_appender as ca
    import km_custom_uu as kcu
    # The presets too: a scenario unit added (118-124) or a cost changed
    # (SCENARIO_COSTS) left the same stale-cache gap until 2026-10-22.
    raw = repr((sorted((k, tuple(v)) for k, v in ca._KM_UU_TECHS.items()),
                sorted((k, repr(v)) for k, v in kcu.PRESETS.items())))
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def _load_uu_stats_disk(dat_path: str) -> dict | None:
    """Return cached stats dict from disk, or None if missing/stale."""
    try:
        f = _uu_stats_cache_path(dat_path)
        if not f.exists():
            return None
        with open(f, encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("_v") != _UU_STATS_DISK_VERSION:
            return None
        if data.get("_tbl") != _uu_table_fingerprint():
            return None
        if int(data.get("_mtime", 0)) != int(Path(dat_path).stat().st_mtime):
            return None
        return {int(k): v for k, v in data.items() if not k.startswith("_")}
    except Exception:
        return None


def _save_uu_stats_disk(dat_path: str, stats: dict) -> None:
    """Write stats to disk so future app restarts skip the slow parse."""
    try:
        _cache_dir().mkdir(parents=True, exist_ok=True)
        payload: dict = {
            "_v":     _UU_STATS_DISK_VERSION,
            "_tbl":   _uu_table_fingerprint(),
            "_mtime": int(Path(dat_path).stat().st_mtime),
        }
        payload.update({str(k): v for k, v in stats.items()})
        with open(_uu_stats_cache_path(dat_path), "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
    except Exception:
        pass


# Attack/armor class IDs → player-readable names.
# Classes not listed here are internal/base classes and are not shown as bonuses.
_ATTACK_CLASS_NAMES: dict[int, str] = {
    1:  "infantry",
    2:  "turtle ships",
    5:  "elephants",
    8:  "cavalry",
    15: "archers",
    16: "ships",
    19: "unique units",
    20: "siege weapons",
    21: "buildings",
    27: "spearmen",
    28: "cavalry archers",
    29: "eagle warriors",
    30: "camels",
    34: "fishing ships",
}
# These are base armor classes present on nearly every unit — not meaningful bonuses.
_SKIP_ATTACK_CLASSES: frozenset[int] = frozenset({3, 4, 6, 7, 9, 10, 11, 12, 13, 14,
                                                   17, 18, 22, 23, 24, 25, 26, 31, 32,
                                                   33, 35, 36, 37, 38, 39})

# Hand-curated special traits that cannot be derived from numeric stats.
_UU_TRAITS: dict[int, list[str]] = {
    6:  ["Deals trample damage to nearby units"],
    11: ["Can fire while moving"],
    20: ["Extended melee reach — attacks units 2 tiles away"],
    23: ["Fires 5 projectiles per volley"],
    24: ["Extremely fast training time"],
    25: ["Retreats to a safe distance after throwing"],
    27: ["Projectile can hit multiple units in a line"],
    29: ["Low accuracy (60%) — high speed projectile"],
    31: ["Becomes a lighter dismounted unit on death (50 HP)"],
    34: ["Attack ignores all melee and pierce armor"],
    36: ["Can construct Donjon buildings"],
    38: ["Shields nearby allied units from arrow projectiles"],
    78: ["Projectile passes through multiple targets"],
    80: ["Can toggle between melee and ranged attack mode"],
    84: ["Ranged attack extends to 13 tiles when targeting buildings"],
    # Custom
    39: ["Cannot be converted by Monks"],
}

# Populated once by a background thread shortly after startup; stays None if
# the check hasn't finished yet, is offline, or no update is available.
_update_info: dict | None = None


def _run_update_check():
    global _update_info
    _update_info = check_for_update()


# Maps version string → list of change descriptions for the changelog page and
# the one-time "what's new" modal. Add the newest version at the top.
CHANGELOG: dict[str, list[str]] = {
    "2.8.0": [
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Pastures with a Settlement: the three Pasture upgrades are researched at the Settlement too, where the farm upgrades sit, not only at the Mill (#209)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> The tech tree draws Horse Collar’s line from the Mill, Settlement or Folwark above it (#209)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Attack Ignores Armor</strong> is ticked when the unit already has it: a unique unit built on the Composite Bowman or the Leitis ignored armor with the box unticked. Untick it to switch it off (#210)",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> A “Unique unit” card your unique unit can’t take, like blast radius on an archer, says so when you build, instead of saying the civ has no unique unit (#210)",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> Known Limitations and How It Works are up to date, and Patreon is in the footer. How It Works, Why, Known Limitations and Changelog now sit under an <strong>About</strong> menu, with a new <strong>Contribute</strong> page on the ways to help",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Edit your unique unit in the tech tree’s own unit panel</strong>, one tier at a time: everything a tree unit has, from accuracy and projectile speed to gains per age and the Elite’s own look. Older civs move their edits over on their own",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Bonus damage against buildings</strong> in the card editor: All Buildings, Standard Buildings, Stone Defenses, Walls &amp; Gates and Castles. A percentage only raises bonus damage a unit already has, so the editor now warns when there is none to raise",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> A card for villagers that fight (bonus damage, HP, armour) is a Combat card, and villager line of sight is General, not Economy",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> A tech set to cost nothing or take no time kept its price; and a line moved to a building’s second page kept its upgrades’ edits off",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> A renamed unique unit’s Elite upgrade showed the unit’s train cost in its tooltip; it shows the upgrade’s own",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> A unit wearing another look built and repaired in its old art; it uses the look’s",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> In a mod with many civs, auras from the 16th civ on were active from the Dark Age instead of waiting for their tech",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> An added unit line couldn’t be given a building to build",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> A unique tech made only of custom effects had no hotkey",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>The Krepost, Donjon, Feitoria and Caravanserai in the tech tree</strong>, and their cards move in. The Krepost stands beside your Castle and trains both unique units, with a “+” for any other. The Feitoria and Caravanserai share a villager button, so it’s one or the other",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>The Donjon replaces the tower line</strong>, as the Sicilians have it: no Watch Tower, Guard Tower or Keep, and their University upgrades go with them (Arrowslits stays). It takes the Watch Tower’s button, trains Spearmen and your unique units — from the Castle Age, the Feudal Age, or the Feudal Age a little weaker until the Castle Age — and has a “+” of its own. Clicking a tower or a tower upgrade brings the towers back",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>The Harbor in the Dock’s place</strong>, as the Malay build it after Thalassocracy: it trains the Dock’s ships, researches its techs and shoots arrows. Click the Dock to switch back",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Unique ships at the Dock.</strong> The Turtle Ship, Caravel and Thirisadai have tree nodes of their own, off until you pick them. The Catapult Galleon, Dromon and Lou Chuan stand beside the Cannon Galleon instead of replacing it",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Soldiers who build.</strong> Give any land soldier a building to build and repair, as the Serjeant builds Donjons, from its tree panel or the unique unit’s. They build with their attack animation",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>No Elite upgrade</strong> for either unique unit: tick it in the panel, or Shift-click the Elite unique unit in the tree",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Available from a later age</strong>: hold a unit or building back an age, such as the Elephant Archer in the Imperial Age",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>More unit values</strong> on the tech tree: accuracy, projectile speed and bonus damage against injured units, like the Kona’s. Heroes get range, rate of fire, accuracy and line of sight",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>New cards:</strong> double Blacksmith armour for cavalry or archers, Incendiaries for Trade Cogs, high-ground damage (dealt, or taken on and from high ground), more food per Farm, and a percentage carry capacity",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Looks:</strong> the Pagan Shrine and Shrine for your Monastery; the Scout Cavalry can wear any cavalry look; a ranged unit can keep its own projectile under another’s look",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> Custom bonus library: <strong>Duplicate</strong> and <strong>Save as copy</strong>, and tooltips on the card buttons. An aura’s button in game shows its own icon and text",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> A unique tech’s aura on a unit that already had one turned both off and healed only the unit itself; now the tech’s aura takes the old one’s place, stronger or weaker (a slow or bleed on hit had the same problem)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> A Town Center aura counted four times; the Fortified Church dropped the Monastery’s added units; the Romans’ Legionary upgrade did nothing; unticking Stone Walls left them buildable; Shift-click selected text in the tree",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Without the game's Enhanced Graphics pack, the Appearance scene and the unit previews drew everything at half size; they now match",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Custom bonuses: melee damage reflection and accuracy say % beside the amount, not \"flat\" (they always were a percentage)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Wonders provide +50 population</strong> did nothing: a Wonder now houses 50 and raises the population limit by 50, one Wonder at a time, as Krakenmeister's original",
        "<strong class=\"color-accent-2\">NEW:</strong> Custom bonuses can target <strong>Revetments</strong> and <strong>Fort Walls</strong>: cheaper, faster or free, once the civ has them from the tech tree",
        "<strong class=\"color-accent-2\">NEW:</strong> The <strong>Fortified Church</strong> in the tech tree, beside the Monastery: click it to put it in the Monastery's place, as the Armenians and Georgians have it. Its card moves into the tree",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> An aura on the Hoplite, Hippeus or Pattiyodha boosted the unit itself, not the units it named: their own self-boosting auras now give way to yours",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Turning the Palisade Wall back on in the tech tree (after Disable All, say) shows Revetments and Fort Walls again without reopening the editor",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> City Walls no longer turn to face one way when damaged: they show no damage stages, as in the scenario editor",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>City Walls</strong> in the tech tree, under the Fortified Wall: the third wall upgrade beside Revetments and Fort Walls, with its age, price and time yours to set. Its two cards (239 and 400) move into the tree",
        "<strong class=\"color-accent-2\">NEW:</strong> Civ bonus card: <strong>Wonders construct 25% faster</strong>, a partner for the Wonders' +50 population",
        "<strong class=\"color-accent-2\">NEW:</strong> The Fortified Palisade Wall, Fort Wall and City Wall can be edited like any wall in the tech tree: hit points, armour, cost and build time, under their upgrade's research",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> An AI playing a civ with Pastures builds them and researches their upgrades, in any civ's slot (the game's AI used Pastures only in the Khitans' slot)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> The City Wall and City Gates have tooltips in game, and the tech tree viewer no longer draws the Fortified Palisade Wall over the Stone Wall",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Fort Walls</strong> after Revetments: Fortified Palisade Walls become the game's unused Fort Wall in the Castle Age (480 HP, 5 wood a piece) and Fort Gates rise to 800 HP. Revetments now sits in the tree under the Palisade Wall, crossed out until you switch it on",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Pastures</strong> in the tech tree, beside the Farm, with the Khitans' Mill upgrades",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Drop-off buildings.</strong> Let villagers drop resources at any building from its tree panel, as the Thracians drop at Castles and towers. A card can also free a villager job from dropping off at all, as Khmer farmers are",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Auras on enemies</strong>, as Zhuge Liang slows them: a card or the unique unit's new <strong>Aura</strong> trait lowers nearby enemies' attack, armour, speed or work rate",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Grows each age</strong>: a unit gains HP, attack, armour, range or line of sight on reaching each age, as the Scout does. On tree units, added lines and the unique unit",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Attack delay as a card</strong>, a civ bonus, team bonus or unique tech: archers draw and loose sooner, or later",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Trade Cart, King and Villager looks</strong> in the Appearance scene, apart from the architecture, as the Monk's is (the Villager: Default or Chronicles). The Trade Cog, Transport Ship and Fishing Ship take any civ's look in the tree",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>A look can be one civ's version of a unit</strong> (the Athenians' Hand Cannoneer is the Gastraphetoros), and any ranged unit can wear another ranged unit's look. Added lines can wait for a tech, as the Hand Cannoneer waits for Chemistry; a dodge can store more than one charge",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> A cost card points its arrow the way the price goes, and says under the amount that a minus makes it cheaper",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Auras show a round range like the game's heroes, not the Caravanserai's square; the Trade Cog and Transport Ship follow the architecture; the Gunpowder technologies card has its right name",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Also train at.</strong> Train a unit at more than one building, the way Anarchy puts Huskarls in the Barracks: your added lines and the tech tree's own units. Both buttons are the same unit, marked with a chain on the tree; an added line's upgrades are researched at either building, like the Elite Konnik at the Castle and the Krepost",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Monastery units count as Monks</strong>, like the Warrior Priest: a line trained at the Monastery takes the Monks' HP, speed and armour upgrades and Monk bonuses, unless you untick it",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Each tier of an added line picks its own unit</strong>: a Norse Warrior, then the game's Berserk, then its Elite. <strong>Reset this line</strong> undoes every change to a tree line",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Your Units.</strong> Save added lines, line changes and unique units, reuse them in other civs, and share them. Saved lines come first in the “+ Add Unit” picker",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Damage over time and slow on hit</strong>, as cards and unique unit traits: the Liao Dao's bleed, Curare's poison, the White Feather Guard's slow",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Minimum range, melee damage reflection, attack delay and a charge attack</strong> on any unit, in the tree's unit panel and the unique unit's stats; reflection is a card too",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>The Monk line in the tree</strong>: added Monk tiers with their own skins and relic carriers. <strong>Revetments</strong>, the game's unused tech, makes Fortified Palisade Walls and 500 HP Fort Gates. The Chronicles civs' versions of standard units (Bowman, Lancer and more) are “+ Add Unit” picks",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Any land unit as the starting scout</strong>, with its name and stats; cards and tree nodes that wait on a researched tech",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Building Age Art.</strong> Keep one age's building look all game, or take a later age's look early: Imperial Age art from the Castle Age, or from the start. Or pick the look for each age yourself",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Age moves in the civ's text.</strong> A unit or tech made available an age earlier is listed as a civ bonus in game, in the game's own wording, with a per-move opt-out",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>The Appearance scene</strong> is taller and keeps every building at one size whatever you pick; the Monk and starting scout move, the waypoint flag waves and opens its picker. The civ view lists the civ's own units and where they train",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>A unit that switches modes</strong> (War Chariot, Ratha, Immortal) keeps each tier's other mode, and a unit's other form gets its own combat stats",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Blast cards no longer cut trees, gold and stone; the custom unique units' names no longer show up in the lobby; Chronicles units and heroes appear in the pickers; Cuman Mercenaries train your finished unique unit; City Walls build in every direction; extensions of regional units build; a Gastraphetoros line fires its bolt, not a Hand Cannoneer's bullet",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Custom bonus auras.</strong> A building or unit boosts nearby units: work rate, speed, attack speed, regeneration, attack or armour, at the range you choose, the way the Caravanserai and Georgian churches do",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Extra projectiles and melee reach.</strong> Give ranged units and towers more arrows (a melee unique unit is left alone), or let melee units strike from further away, like the Kamayuk",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Bonus damage against any armour class</strong>, flat or as a percentage. A flat minus makes a penalty, as the Hand Cannoneer has against Condottieri",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Per relic.</strong> A card can apply once per relic in a Monastery, up to the number you pick, like the Lithuanians' attack bonus",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Villager jobs that generate resources</strong> while they work: Foragers make wood, Lumberjacks gold, and so on",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Unique unit traits:</strong> Defensive Charge (shrug off a melee hit like the Iron Pagoda, or dodge arrows like the Shrivamsha Rider) and <strong>Attack Ignores Armor</strong>, like the Leitis",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>A second unique unit at the Castle</strong>, with its own Elite upgrade. Anarchy, the Krepost and the Donjon train it too",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Card views.</strong> Standard, Condensed or Text only, on every card list, with the source civ's emblem on each card and a Civilization filter",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Three more civ bonuses as cards:</strong> Huns Trebuchet accuracy, Poles cavalry upgrades, Turks Bombard Tower and Elite Cannon Galleon",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Pick your waypoint flag</strong>, and the Chronicles civs' voices",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Buildings an age earlier</strong> from the tree, and cards that wait for a Tower or an Outpost",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Unit population</strong> and <strong>armour classes</strong> on the tech tree and the unique unit's panel; the unique unit's bonus damage per tier",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Replacements take later tiers</strong>: a Heavy Pikeman, then a custom Halberdier. Camel Riders without Camel Scouts",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>A unique tech can only be picked once</strong> across the Castle and Imperial unique techs",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>Chronicles bonuses</strong> sit under their own banner. The tech tree scrolls with the arrow keys, and long card lists have a back-to-top button",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>Cards a pre-DLC game lacks</strong> are left out with a note instead of breaking the build",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Builders and Repairers offer their work rate again; added lines no longer take an ally's Condottiero or Genitour button; a tier after the Winged Hussar gets a button; looks from another civ copy every art field; customised units train at the Donjon, Krepost and Settlement",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Edit stats on the tech tree.</strong> Click any unit, building or tech to open a side panel with its stats and the game's stat icons, and change them there. It shows the numbers with your cards and fully upgraded, and the tree saves every change as you make it",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Rename units</strong> on the tech tree page. The game's tooltips and the upgrade buttons use the new name, with their cost",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>+ Add Unit.</strong> Give a building a new unit line: any military unit, even ones no civ trains (War Dog, Ninja, mercenaries), up to two tiers an age, with its own description, AI role and F2 nodes. Custom bonus cards can target it",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Extend and replace lines.</strong> Add upgrades after a line's last unit, swap an upgrade for another unit (the Savar for the Paladin), or make a unit or tech available an age earlier",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>The game's own regional units in the tree.</strong> Each building's “+” offers its regional units as the real thing: Genitour, Condottiero, Temple Guard, Missionary, Caravel, Turtle Ship, Flaming Camel and more. Replacements (Savar, Winged Hussar, Legionary, Scythian Horse Archer, Dragon Ship) take their line's place, with Undo to get the line back",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>The siege ship is in the tree.</strong> Keep the Cannon Galleon, or replace it with the Catapult Galleon, Dromon or Lou Chuan. The Siege Ship picker is gone",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Unit unlock cards retired into the tree</strong>, the hero panel and Looks. Civs saved with them are converted automatically, and nothing is lost",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Looks.</strong> Give a unit another civ's version of it, or the look of a unit of the same kind and size: the Crusader Knight on your Knight, the Palintonon for your Trebuchet. Previews show each one",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Effect-command meter.</strong> The game crashes at startup when a civ's tech tree or team bonus holds more than about 189 commands; a bar in the wizard and on the tree page now shows how close you are",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>Turtle Ships and Caravels keep the demolition ships.</strong> They share a Dock button, so one goes to the Dock's second page, and the Button Layout picker lets you choose which",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>Ship previews</strong> sail on water with the game's own wake and bob at idle, and oars no longer smear. <em>Walk</em> is now <em>Move</em>",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>The mouse wheel scrolls the tech tree sideways</strong>: down moves right, up moves left",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>Builds are about 16 seconds faster</strong>",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>Clearing a cost box</strong> now restores the original cost instead of setting it to 0",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Infantry and warships vs villagers</strong> cards did nothing in game. They now add their attack",
    ],
    "2.7.0": [
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Scenario units as unique units.</strong> 22 units the scenario editor can place but no civ trains, among them the Qizilbash Warrior, War Dog, Ninja, Photonman and Amazon Archer. Each gets an Elite: the game's own where one exists, otherwise +15% HP and a little more attack, armour or range",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Krakenmeister's custom unique units stay</strong>, beside the new scenario units: the Headhunter, Jaridah, Gendarme and the rest, marked C. Where the game has the same unit (the Ninja, Photonman, Amazon Archer and four more), the picker offers the game's own; civs that already use KM's version still build it",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>The Headhunter kidnaps villagers</strong>, as it did in Krakenmeister's builder: right-click an enemy villager to carry it off, one at a time. It still fights everything else",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>See units as they look in the game.</strong> Hover a hero or unique unit for a picture, or press its play button to watch it idle, walk and attack, drawn from your own game files in Player 1 Blue",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Every hero in your game</strong> on the Heroes tab (almost 200), with search and filters, read from your game so new ones appear when the game adds them. Units that can't fight or heal, like Emperor in a Barrel or the Ox Cart, are left out",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Unique unit appearance.</strong> Give your unique unit the look of a hero or another unit of the same kind and size, keeping its own stats. Its Elite wears the look's Elite when the game has one",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>The Appearance scene, drawn from your game.</strong> Every wonder, castle, Town Center, Monk and starting scout is the game's own art, at one scale, including the wonders we never had pictures for. The Tupi wonder's waterfall moves",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Priest and Pagan Priest Monks.</strong> The scenario editor's two priests are Monk looks now, carrying relics and falling in their own robes",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Choose your Monastery.</strong> Its look is separate from the architecture, like the Monk's: pick any of 16, or keep the architecture's own",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Wooden Castles</strong>, a civ bonus card: your Castles are the campaign Wooden Fort from the Mapuche, Tupi and Muisca DLC. 300 stone + 500 wood, built in 175 seconds, 3000 HP, with the Castle's arrows",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Wooden Castles</strong>, a Castle unique tech after the Slavs' Detinets: once researched, every Castle you have and build becomes a Wooden Fort costing 300 stone + 500 wood, as strong as before",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Ambuscade</strong>, a Castle unique tech: your unique unit also trains at the Archery Range",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Buildings that work faster</strong> as a custom bonus effect: \"Military buildings train and research 20% faster\", the way Conscription and the Goths' team bonus do it",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Change what a unit costs</strong> as a custom bonus effect, like Corvinian Army: \"Militia line costs 60 food + 20 wood\", up to two resources. From the start of the game any cost works; from an age, in a unique tech or as a team bonus, a unit can only switch to a resource it has a spare cost slot for, and the build tells you when one can't",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Buildings that generate resources</strong> as a custom bonus effect, like the Feitoria: \"Military buildings generate 10 gold per minute\". Several civs in one mod can each have their own rates and buildings",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Accuracy</strong> as a custom bonus effect (\"Archers +20% accuracy\"), never past 100%",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Loading-screen tips for your civ.</strong> The four tips the game shows while a match loads now name your civ's bonus, unique unit and unique techs, instead of the replaced civ's",
        "<strong class=\"color-accent-2\">NEW:</strong> A <strong>notice for retired bonus cards</strong> an older civ still carries, with where each went and a button to remove them",
        "<strong class=\"color-accent-2\">NEW:</strong> Empire Forge now reads <strong>everything from your own game files</strong>: civ descriptions, tech trees, unit icons and the greyed \"later age\" buttons, so they match your game after every patch",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Economic upgrades one age earlier</strong> now include Crop Rotation and Caravan, at -40% food as the game's Burgundians have it",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Anarchy, Marauders and Ambuscade</strong> trained the replaced civ's unique unit (Huskarls) when another civ came before it in the same mod",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Greyed Castle buttons before the Castle Age</strong> showed the replaced civ's unique unit on maps that start with a Castle",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Your unique unit keeps Castle button 1</strong>, page 1, even over a leftover unit from the civ it replaced",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Several custom unique units <strong>trained for 0 population</strong>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Attack speed edits on a unique unit did nothing</strong> in game: only the shown value changed (#98, #104). Krakenmeister's Xolotl Warrior, Cuahchiqueh, Photonman and Maillotins get their intended attack speed for the same reason, and a range edit now shows in the tooltip",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Zealotry gave a Camel Archer unique unit +40 HP</strong> instead of +20: it counted once for the Camel Archer and again as the Mameluke it names (#99). Any unique tech that names another civ's unique unit had the same double-up",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Scorpions:</strong> the Imperial Scorpion upgrade lost Chemistry, Rocketry, Ballistas, Double Crossbow and the gold discount, and \"Scorpions train 50% faster\" left out the Heavy Scorpion (#92)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Tusk Swords</strong> now reaches every melee elephant, the Armored and Siege Elephants too (#97)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>The Legionary could never be researched</strong>: it shares its Barracks button with the Two-Handed Swordsman, which was never switched off, so players got Two-Handed Swordsmen and Champions (#91). The Savar had the same problem with the Paladin. Both now replace the upgrade, as for the Romans and Persians",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Empty civ panel on the selection screen</strong>: a civ without a team bonus showed only the yellow headings, with no Features or Unique Techs text. The game needs a Team Bonus section to show the panel at all, so a civ without one now reads <em>Team Bonus: None</em> (#96)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Shu siege speed at sea</strong>: \"Siege Weapons and Siege Warships move faster\" sped up only the Lou Chuan among ships. It now reaches the Cannon Galleon line, Catapult Galleon, Dromon and Turtle Ships too (#93)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Scythian Horse Archer hidden on page 2</strong>: beside a unit on the same Archery Range button (the Gurjaras' Elephant Archer), it lost the button to the other unit, and as a card it left the Cavalry Archer it replaces in the tree. It now takes the Cavalry Archer's button, and a greyed Elite Elephant Archer no longer shows for a civ without one (#108). As a card it also never trained at all outside the scenario editor: the game marks the Scythian Horse Archer's techs scenario-only, and the card now runs them in every game (#108)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Siege Workshop and Battering Ram in the Feudal Age</strong> (the Cumans' bonus card) left both in the Castle Age. They now arrive in the Feudal Age, and the Feudal Siege Workshop counts toward the Castle Age (#109)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Tower upgrades on the Fortified Church and Donjon</strong>: with the Armenians' Fortified Church card, the church got none of the arrow and armour upgrades, and with the Sicilians' Donjon card, Arrowslits never reached the Donjon. Both get them now",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Unique techs that power other techs</strong>: 18 game techs depend on a civ's own unique tech, like Svan Towers adding +2 arrows to the Fortified Church, Thalassocracy upgrading Harbors, or Paper Money's later levels. Picked as your civ's unique tech, these never fired. They now do",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Bonus attack against a new target now lands</strong>: the game only changes a unit's attack against a class it already attacks, so cards such as <em>Skirmishers +1 vs infantry</em> did nothing, at any multiplier. Ten cards were affected (Steppe Lancers and foot archers vs villagers, Mangonels vs trees, gunpowder vs camels, shock infantry and Scouts vs stone defences, Castles and Grenadiers vs buildings, Bombard Towers vs rams); the class is now added for them, and for any custom card or UT that does the same. The two villager cards also needed villagers to be hit-able that way: no villager carried that armour class any more, so every civ's villagers now do, which changes nothing else",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Mangonels cut trees</strong> now does: it gave Mangonels attack against trees, which have no armour for it to land on. Mangonels now splash trees the way Onagers do",
        "<strong class=\"color-accent-2\">FIX:</strong> <strong>Pasting your DAT path</strong>: a path copied with Windows' <em>Copy as path</em> comes with quotes, and Empire Forge said it couldn't find the file. The quotes are now ignored, and a (?) beside the path fields explains where to find the DAT",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>Make an emblem for your civ</strong>: the Civ Emblem section on step 1 now links to Flag Creator (flag-creator.com, a free site not affiliated with Empire Forge). Design a flag there, download it at the lowest quality (that is plenty), and choose it as your emblem. Without one, your civ keeps the emblem of the civ it replaces",
        "<strong class=\"color-accent-2\">IMPROVED:</strong> <strong>Finding your game</strong>: Empire Forge now looks in Steam libraries on any drive and in Xbox app installs on any drive, and remembers a path you enter, so you only type it once",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Monks walked up to heal</strong> instead of healing from range, on every custom civ with a tech tree: the tree quietly switched off the game's free Monk Ranged Heal. It now stays on, except with the Monks double healing range card, which sets its own range as the Teutons' does",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Destroyed buildings left Western European rubble</strong> whatever the architecture: Barracks, Town Centers, towers, gates and the rest now leave their own, and the Castle and Wonder leave their picks' rubble",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Old pictures after an update.</strong> Your browser could keep showing the previous version's pages and unit pictures; it now checks for new ones every time. Empire Forge also clears out the caches older versions left behind (up to a few hundred MB)",
    ],
    "2.6.2": [
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Fully-upgraded stats.</strong> On the Review step, Preview stats shows every unit and building as it would be in a Post-Imperial game, with each number broken down into the techs, bonuses and unique techs behind it. It also lists which of your bonuses don't reach a unit, so you can check combinations before building the mod",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Custom bonuses that wait.</strong> A card can start from an age (\"Archers +15% HP from the Castle Age\"), grow each age (\"Militia line +5/+10/+15 HP\"), or wait until a building is up (\"free Loom once a Mill is built\")",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>More from your custom bonus cards.</strong> One card can target several groups at once, cards from your library can be team bonuses or go inside a custom unique tech, and a card can show an image of your choice",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>The Longship is a tech tree unit.</strong> Since Viking Sagas it's a regional unit, so it now sits in the Dock beside the Demolition line instead of being a bonus card. Civs saved with the old Longboats card still get it",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Two starting trees.</strong> Full Tech Tree (recommended) has every standard unit, building and tech. Everything also turns on every regional unit line, with the extras on each building's second page",
        "<strong class=\"color-accent-2\">NEW:</strong> Two Thracian bonuses: <strong>buildings on any elevation</strong>, and <strong>Castles and towers that speed up nearby Lumberjacks and Miners</strong>",
        "<strong class=\"color-accent-2\">NEW:</strong> An <strong>extend your mod</strong> guide at empireforge.app/extend, for adding your own changes after a build",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>The Fortified Outpost</strong> has its own tile on the custom bonus Buildings tab, and belongs to Defensive buildings. Outposts become Fortified Outposts through the Macedonian team bonus",
        "<strong class=\"color-accent-2\">NEW:</strong> After building a mod, the results page says plainly to <strong>set Data Mod to your mod in the game setup screen</strong> before every game, and how to tell if it isn't in use. It also points to the new extend your mod guide",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>The AI now trains your custom unique unit.</strong> An AI on a civ with a non-vanilla unique unit (the Amazon Archer, say) never built it, even when told to. The mod now tells the game which unit line is yours",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>New civs no longer get a hidden Longship.</strong> A brand-new civ trained Longships nobody picked, and lost its Demolition Ship upgrades with them",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Mods with several civs</strong> now give each civ the castle, wonder and architecture it asked for, even when another civ in the same mod replaced that civ",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Unique tech presets do their whole job.</strong> Flemish Revolution, Thalassocracy and others that upgrade buildings or units now work for custom civs. Timurid Siegecraft gives only the Trebuchets +2 range, and no longer gives your unique unit stray range. <em>Thanks to Patient</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Parthian Tactics in the Castle Age</strong> and <strong>Barracks upgrades one age earlier</strong> now move only what they say. <em>Thanks to Patient</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Blue boxes in the civ picker</strong> for units we never touched (the Winged Hussar, the Gurjaras' units and others) are gone. <em>Thanks to Maruviel</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>One-time resources cards keep their resource.</strong> A card such as \"+100 stone at the start\" saved in 2.6.0 or 2.6.1 always gave gold. If you made one, open it in the custom bonus editor, pick the resource again, save, then update your civ and rebuild",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> The wizard now says when its civ list isn't from your game, and refreshes it once your game is found",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Unreadable bonus cards in a forced dark mode.</strong> Browsers set to darken every page (such as Brave's Night mode) made the card text unreadable. Empire Forge now asks them to leave its pages as designed",
    ],
    "2.6.1": [
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Custom bonus targets missing in the Windows app.</strong> The Units tab listed only a handful of units with just two filter buttons, and the Buildings and Techs tabs were empty: the app was missing the file it reads unit, building and tech names from. It now reads them from your own game files, and keeps its own copy as a backup",
    ],
    "2.6.0": [
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>View Civ.</strong> Show off a civ on one page, laid out like an in-game card: bonuses, unique unit with its stats, unique techs, team bonus, hero and tech tree. Copy it as Markdown or text, save it as PNG, WebP or PDF, or print it. Retype the text on the card before sharing, and save the civ with the new description. <em>Thanks to darius_the_russian_cat</em>",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Custom bonuses for unit lines.</strong> Target a whole line (\"Militia line: +2 attack\") or a unit and everything it upgrades into (\"Long Swordsman and up: +20 HP\"). Lines are grouped by building on the Units tab. <em>Thanks to rattatatouille</em>",
        "<strong class=\"color-accent-2\">NEW:</strong> A <strong>Civilization</strong> tab for custom bonuses: raise the population limit from a chosen age, or give one-time resources at the start or on reaching an age (\"+100 stone at the start\", \"+200 wood on reaching the Castle Age\"). <em>Thanks to vindy</em>",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Population space on buildings</strong> (\"Barracks: +10 population space\"). <em>Thanks to vindy</em>",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Minimum range, blast radius and conversion</strong> as custom bonus effects: Mangonels that fire closer, Scorpions with no minimum range, wider siege splash, faster Monk conversions and harder-to-convert units. <em>Thanks to varamir</em>",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Farms and Monasteries</strong> as custom bonus targets: one card for every farm type (Farms, Fish Traps, Rice Farms, Pastures), or for Monasteries and Fortified Churches",
        "<strong class=\"color-accent-2\">NEW:</strong> A custom <strong>Elite upgrade cost and research time</strong> for your unique unit. <em>Thanks to iquit</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Your civ's name not showing.</strong> A unique unit description written over several lines broke the mod's text file, so the game showed the replaced civ's name everywhere. Line breaks and quotes in any of your civ's text are now handled. <em>Thanks to Patient</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Renaming a game unique unit renames it for your civ only.</strong> A renamed unit (say, the Ghulam) used to be renamed for the civ it came from as well, and its Elite upgrade kept the old name. <em>Thanks to Patient</em>",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Chronicles unique units.</strong> The Immortal, Strategos, Hippeus, Companion Cavalry, Rhomphaia Warrior and Pattiyodha Longbowman can now be your civ's unique unit, trained at the Castle. Find them under <em>Chronicles</em> in the Unique Unit step. Their unlock cards are retired; civs that already have one keep it",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>The Donjon gets tower unique techs.</strong> Unique techs that boost towers (Yasama, Eupseong, Great Wall, Stronghold, Detinets) now boost the Donjon too",
        "<strong class=\"color-accent-2\">CHANGED:</strong> The <strong>Sannāhya</strong> has the Battle Elephant's HP: 250, Elite 300",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Custom unique tech research times never reached the game.</strong> Every custom UT researched in the game's default time. Fixed",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Elephant bonuses reach every elephant.</strong> \"+1/+1 armor\", \"+10% speed\", the elephant discount, bonus-damage resistance and Howdah only reached Battle Elephants. They now reach War Elephants, Elephant Archers, Armored Elephants and the Sannāhya too (Elephant Archers don't get the speed bonus). <em>Thanks to rattatatouille</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Monks speak with a voice that matches their look.</strong> A female Monk skin (South American, Norse) with a male Monk voice, or the other way round, now uses the same language's villager lines of the matching voice. <em>Thanks to rattatatouille</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>The Imperial Skirmisher team bonus</strong> gives allies the upgrade again. <em>Thanks to rattatatouille</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>\"Spearmen and Skirmishers train at Settlements\"</strong> no longer moves the Barracks Spearman to a second page. <em>Thanks to rattatatouille</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>A replaced civ no longer shows through.</strong> The civ selection list and the in-game tech tree (F2) showed the original civ's unique techs and unique unit line, and could show another civ's unique unit. <em>Thanks to maruviel</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Charge Attack</strong> on a unique unit now uses the game's own charge (the Comitatenses'), and works for ranged units too",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Heroes picked in the Builder train from Castle button 4 again, so the Trebuchet keeps its own; a tech tree that unticks a tech the Galleon or Gillnets needs no longer leaves them unresearchable",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> The custom bonus maker only offers effects a target can use, so no more garrison space on Villagers or range on a Champion",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> The Mapuche team bonus card says <strong>+2 line of sight</strong>, as the game does, not attack range. <em>Thanks to darius_the_russian_cat</em>",
        "<strong class=\"color-accent-2\">CHANGED:</strong> <strong>\"Siege Towers can fire arrows\" is withdrawn.</strong> A Siege Tower has no ranged attack, so the bonus never did anything. Civs that had it still load, without it. <em>Thanks to Agent Forest</em>",
        "<strong class=\"color-accent-2\">CHANGED:</strong> The Windows app reads unit voices from your own game files instead of carrying a copy, so the download is about 30 MB smaller",
    ],
    "2.5.1": [
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Civ bonuses not showing in the Windows app.</strong> 2.5.0 added a unit name with an accented letter (Sannāhya), and the Windows app read the bonus list in the wrong text encoding, so the whole bonus screen came up empty. Fixed — and names with accents no longer show garbled characters on Windows",
    ],
    "2.5.0": [
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Chronicles bonuses.</strong> Bonuses from the Chronicles civilizations that work with ordinary units and techs, marked with a helmet: cavalry also receive the infantry armor upgrades (Macedonians), siege +1 pierce armor and +30% vs. buildings, Stable technologies research 50% faster, skirmishers regenerate HP, and stone miners slowly generate food. Team bonuses: Outposts can be upgraded into arrow-firing Fortified Outposts, Barracks technologies research 50% faster, buildings +3 line of sight, Trade Carts +15% speed. <em>Thanks to Min-maxer96 and Dreams Alike for the Fortified Outpost idea</em>",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Chronicles units</strong> under a new purple Chronicles banner: Immortal, Strategos, Hippeus, Companion Cavalry, Phalangite, Rhomphaia Warrior, Pattiyodha Longbowman, Sannāhya and Hoplite, each with its elite upgrade — plus the <strong>Scythian Horse Archer</strong>, which replaces the Cavalry Archer line",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Palintonon</strong>: your Trebuchet takes on the Chronicles Palintonon's look and name, and hits 15% harder. Every Trebuchet upgrade still applies",
        "<strong class=\"color-accent-2\">FASTER:</strong> <strong>Builds are much faster.</strong> After the first build, the game file loads in about a second instead of twenty, and a typical mod builds in seconds",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Picking a hero no longer takes away your Trebuchet.</strong> Heroes now train from Castle button 4, so the Trebuchet keeps its own",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Unique units and heroes get the game's full tooltip — cost with icons, description, upgrades and stats — instead of a plain line of text. An unchanged unique unit (like the Mangudai) no longer loses its tooltip, for you or for the civ it comes from",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Units the game enables the way it enables the Hearth Troop now show up correctly in the tech tree and button layout, and build warnings no longer name renamed units with stray campaign dialogue",
    ],
    "2.4.0": [
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Custom bonuses.</strong> Build your own bonus cards: pick a target — a group like Cavalry, a single unit, a villager job or a building — and stack as many effects as you like (\"Cavalry: +20% HP, +2 pierce armor\"). Cards are saved to your own library, can be shared as a file, and are picked into any civ like the built-in ones",
        "<strong class=\"color-accent-2\">NEW:</strong> A <strong>Tech</strong> tab for custom bonuses: target an age, every tech at a building, an upgrade set (farm, mining, the Blacksmith lines and more), your unique techs or any single tech — and make it cheaper, faster, instant or free",
        "<strong class=\"color-accent-2\">NEW:</strong> Your unique techs now show their descriptions on the civ selection screen, the way the game's own civs do",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Your unique techs now appear in the in-game tech tree.</strong> Since the latest game update, the tree showed the replaced civ's unique techs, crossed out, and never yours. <em>Thanks to darius_the_russian_cat</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>\"Stable units +1P armor in Castle and Imperial Age\" gave melee armor instead of pierce.</strong> Fixed — and every armor card is now checked against what it says. <em>Thanks to Ping</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>The Lithuanian relic bonus now powers up <em>your</em> unique unit.</strong> It used to boost the Leitis — which your civ doesn't have — so your unique unit got nothing. Ranged unique units like the Mangudai get the bonus as pierce attack, so it actually counts. <em>Thanks to trefoilknot</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Multipliers on attack and armor bonuses.</strong> Raising the multiplier on an attack bonus (\"Cavalry +1 attack\" at ×2 or more) quietly applied it against the wrong armor type, so the unit's attack never went up. Very high multipliers on attack bonuses could stop the mod from building at all. Both fixed. <em>Thanks to iquit</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Stacked unique techs no longer crash the game.</strong> A custom unique tech with several effects at high multipliers could grow past the game's limit and crash it before the main menu. Oversized unique techs are now split behind the scenes, and all of their effects still apply",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Working on several civs in different browser tabs.</strong> Tabs used to overwrite each other's work. Each tab now keeps its own civ, and the last one you edited still comes back when you reopen the builder. <em>Thanks to trefoilknot</em>",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Mods with several civs: a third civ with the Winged Hussar, Heavy Cavalry Archer or \"eco upgrades one age earlier\" bonus no longer loses it, imported Krakenmeister civs keep the Galleon and Fishing Lines, and units granted by bonuses (Missionary, Mounted Trebuchet, War Chariot) no longer land on a button the civ already uses",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> The Folwark works again, the Huns house bonus hides the House, the free relic bonus is fixed, quotes in your civ's text no longer break its strings, and any emblem image format is accepted",
        "<strong class=\"color-accent-2\">CHANGED:</strong> The multiplier is hidden on seven unique techs where it never changed anything — Gothikon, Curare, Atheism, Cuman Mercenaries, Bimaristan, Coiled Serpent Array and Ordo Cavalry",
    ],
    "2.3.1": [
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Fixed the \"both pages of the Castle are full\" warnings.</strong> Building a civ from a full tech tree warned that nearly every unique unit in the game couldn't be trained at the Castle. Those units were never yours — only your own unique unit is trained there — and the warnings are gone",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Units your civ doesn't have no longer get moved to a second page, and the <strong>Button Layout</strong> card no longer shows clashes with them",
    ],
    "2.3.0": [
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Every civ's voice.</strong> Thirteen civs had no voice to choose — Armenians, Georgians, Shu, Wu, Wei, Jurchens, Khitans, Muisca, Mapuche, Tupi, Saxons, Varangians and Danes. All of them are now in the Voice picker, taken straight from the game's own audio",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Units no longer fight over a training button.</strong> Pick Eagle Warriors <em>and</em> Fire Lancers <em>and</em> Varangian Guard — the building gets a second page, just like the game's \"all techs\" mode. Every unit that moves takes its upgrades along, one row below it, with hotkeys that match the first page",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Button Layout</strong> on the Save step. When units share a button, choose which one stays on the first page, and see both pages of each building laid out before you build",
        "<strong class=\"color-accent-2\">CHANGED:</strong> The tech tree no longer makes you choose between units that share a building slot. Take as many as you like; the extras go to page two",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Voices in the Windows app.</strong> Mods built with the downloadable app left out the voice files, so a custom civ spoke with the voice of the civ it replaced. They are now included",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Saxon, Varangian, Dane, Muisca, Mapuche, Tupi and Khitan villagers said the same line whether building, chopping, mining or hunting. Each task now has its own line",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> A handful of voice lines played the replaced civ's voice instead of yours — most noticeably every Inca soldier line, plus some Mayan, Tatar, Slav, Persian and Aztec lines. Fixed",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> The Byzantine voice now uses the game's current, re-recorded lines",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Ticking <strong>Cranequins</strong> in the tech tree no longer drags in Parthian Tactics and the Heavy Mounted Crossbowman. It needs only the Mounted Crossbowman",
    ],
    "2.2.1": [
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Fixed the builder hanging on \"Loading\" at startup.</strong> 2.2.0 made the wizard wait for your game files to be read before it would draw anything, which took around half a minute on a cold start and looked like a freeze. The file is now read in the background, as it was before",
        "<em>If you downloaded 2.2.0, please update — that build cannot get past the first screen.</em>",
    ],
    "2.2.0": [
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Viking Sagas support.</strong> Saxons, Varangians and Danes can be replaced like any other civ, with their wonders, castles, and the new Nordic architecture and Monk",
        "<strong class=\"color-accent-2\">NEW:</strong> <strong>Mounted Crossbowman</strong> and <strong>Varangian Guard</strong> in the tech tree. Each shares a building slot with the units it replaces — Mounted Crossbowman with the Cavalry Archer and Elephant Archer, Varangian Guard with the Fire Lancer and Eagle line — so picking one removes the others, the same way the tree has always handled regional units. <strong>Cranequins</strong> comes and goes with the Mounted Crossbowman",
        "<strong class=\"color-accent-2\">NEW:</strong> Three unique units — <strong>Hearth Troop</strong>, <strong>Jarl</strong> and <strong>Jomsviking</strong> — and seven unique techs: Ordonnance Companies, Clerical Recruitment, Vendel Legacy, Hamask, Shield Wall, Gothikon and Northmen's Fury",
        "<strong class=\"color-accent-2\">NEW:</strong> 12 new civ bonus cards and 3 new team bonuses, taken from the three new civs",
        "<strong class=\"color-accent-2\">NEW:</strong> The six South American unique units finally have portraits in the picker, along with the three new ones",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Three team bonuses stopped working when the DLC landed</strong> — Genitour, the free Llama, and the Condottiero. The game moved them onto a different mechanism and emptied the old one, so the cards quietly did nothing. Fixed, and they work whether or not you have updated the game",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Five card descriptions the DLC made wrong are corrected — the Vietnamese HP bonus, the Teuton armor bonus, Longboats (now Longships), Chieftains and Wagenburg Tactics. Atheism's description now covers what it actually does",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus multipliers no longer break script-driven unique techs. Setting one to x2 could send the game looking for a completely different effect — Coiled Serpent Array was reachable this way",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Typing a DAT path by hand now tells you whether it actually worked, instead of leaving you guessing. <em>Thanks to Maruviel on Discord, whose game is on a D: drive</em>",
        "<strong class=\"color-accent-2\">CHANGED:</strong> Empire Forge now only offers bonuses, techs and units your installed game actually has. If you have not updated yet, the new content simply is not listed — nothing in the picker is a card that cannot work",
        "<strong class=\"color-accent-2\">CHANGED:</strong> \"Can garrison Docks with Fishing Ships\" has been retired — the game removed the Gurjaras bonus it was built from. The custom unique unit formerly called Varangian Guard is now <strong>Hetaireia</strong>, since the game now ships a real one",
    ],
    "2.1.1": [
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>The Flemish Militia is back.</strong> It was only ever reachable as an accidental side effect of the \"Farm upgrades +125% food\" bonus. Cleaning that up in 2.1.0 removed the unit's only path — it now has its own <strong>Unlock the Flemish Militia</strong> card (Barracks, Feudal Age)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Unique unit stats no longer disappear when you open a saved civ. Saved civs deliberately don't store your DAT path (it's specific to your PC), and the stats lookup had no fallback — so every unit's popup read \"No stats available\" while the civ still built fine",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> If your game files genuinely can't be found, the unit popup now says so and points you at Step 1, instead of blaming the units",
        "Unlock cards are now filed under the <strong>Unlock</strong> category automatically, rather than landing under Research",
        "<em>Thanks to Maruviel on Discord for all three reports.</em>",
    ],
    "2.1.0": [
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Fixed a crash on game startup for civs with many team bonuses — team bonuses are merged into one effect and could exceed the engine's limit. The builder now warns you before you hit it",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> <strong>Team bonuses were doing each other's jobs.</strong> An internal list drifted out of alignment in July, so hand-written team bonuses ran a different bonus entirely — \"Spearmen +3 attack vs. cavalry\" was secretly \"Unique Units +5% HP\". All re-aligned",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Reviewed every team bonus for what it actually targets and fixed 12 — some were buffing a war wagon, an ostrich, a sheep and a wild tiger. Two others did nothing at all",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Audited all 350 civ bonus cards against their real in-game effects and fixed everything that didn't match — including several that did nothing, one that secretly unlocked Flemish Militia, and several that stopped working when the unit upgraded",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus multipliers — several were making bonuses <em>weaker</em> at x2 and x3. \"Start with…\" and \"free Villager\" cards ignored the multiplier entirely",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Editing a saved civ no longer erases both of its unique techs. If you edited a civ before and its UTs stopped working, this was why — please check them",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> The civ-selection screen now shows what your unique techs do, and shows the correct team bonus",
        "<strong class=\"color-accent-2\">NEW:</strong> 40 new bonus cards — 35 bonuses that already worked but were unreachable, plus a new \"drop off +%\" family for food, wood, stone and fishing",
        "<strong class=\"color-accent-2\">CHANGED:</strong> 10 team bonuses and the unique unit \"Attack Ignores Armor\" option have been removed — none of them worked, and the armor option left the unit dealing 1 damage. Saved civs still load; the builder tells you what was skipped",
        "Build messages now name units instead of listing raw ID numbers",
    ],
    "2.0.1": [
        "<strong class=\"color-accent-2\">NEW:</strong> Empire Forge is now a full civilization and mod builder — design tech trees, bonuses, team bonuses, unique units, unique technologies, and hero units natively",
        "<strong class=\"color-accent-2\">NEW:</strong> 'Convert KM Civ' tool imports existing KrakenMeister civ JSON files into the new format, so existing civs carry forward",
        "<strong class=\"color-accent-2\">NEW:</strong> Live tech tree editor — click any unit, building, or technology to enable or disable it for your civ",
        "<strong class=\"color-accent-2\">NEW:</strong> Bonus catalog with search and category filters",
        "Reads your installed game's DAT file directly at build time, so new DLCs won't brick the app",
    ],
    "1.7.4": [
        "<strong class=\"color-accent-2\">NEW:</strong> Microsoft Store / Xbox App installation now auto-detected — DAT file path found automatically on first launch",
        "<strong class=\"color-accent-2\">NEW:</strong> Bonus #286 added: Can upgrade Bombard Cannons to Houfnice (properly gated behind Imperial Age even when Bonus #283 is active)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus #283 (Chemistry/HC in Castle Age) completely reworked — now truly mirrors the Bohemian mechanism (tech 800/801 cloning) so Bombard Cannons, Bombard Towers, and Cannon Galleons all work correctly alongside early Chemistry",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Anarchy / Marauders unique tech — UU now appears at the correct button slot (R key / button 4) in Barracks or Stable after the tech fires; previously overwrote the militia or cavalry line button",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus #222 (Barracks techs one age earlier) no longer clones DLC/Chronicles shadow techs or techs for units not in the civ's tree, preventing unresearchable duplicate buttons",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Vanilla KM unique units now correctly appear as trainable at the Krepost when the civ has Bonus #93 (Can build Krepost)",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Custom unique unit pierce armor stat now displays correctly in the in-game unit stats panel",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Idempotency guards added for Imperial Scorpion (#308), Royal Battle Elephant (#309), and Royal Lancer (#310) — prevents data corruption when multiple civs share these bonuses in a single build",
    ],
    "1.7.3": [
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Custom flag icon now shows correctly in the civilization picker and in-game interface",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus #283 (Chemistry/Hand Cannoneer in Castle Age) no longer breaks Bombard Cannons, Bombard Towers, or Cannon Galleons — now mirrors the Bohemian mechanism",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus #283 (Chemistry/Hand Cannoneer in Castle Age) Chemistry now correctly unlocks in Castle Age — Castle Age trigger was cloned but not wired correctly",
    ],
    "1.7.2": [
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Fixed a bug that prevented camel riders from being trainable",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Fixed Bonus #283 - Chemistry/HC in Castle Age",
    ],
    "1.7.1": [
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Team bonus labels displayed the wrong text in-game and in the builder — team bonuses now read from the correct name list",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Team bonus #30 (Military buildings +5 population room) was silently never applied — now correctly implemented",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus #35 (Infantry +20% HP) was allocating dead Castle and Imperial stubs that did nothing — trimmed to the single correct Feudal tech",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus #55 (Stable units +1 pierce armor in Castle &amp; Imperial Age) only applied in Imperial Age — Castle Age pierce armor now also fires correctly",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus #280 (Folwark replaces the Mill) was allocating 7 extra empty/unrelated techs — trimmed to the correct 4-tech Poles chain",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus #300 (Camel Scouts available in Feudal Age) produced a 0-command tech — now uses a direct enable command that correctly unlocks unit 1755",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus #26 (TC/Dock work rate per age) had a trailing blank tech — now resolves to a single tech covering all four age variants",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus #105 (Economic upgrades −33% food) previously allocated 10 dead stubs — food discount now correctly applies to all 16 standard eco upgrade techs at game start",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Bonus #318 (Start with a Mule Cart) had a blank placeholder tech removed; the actual spawn tech now fires cleanly",
        "<strong class=\"color-accent-2\">BUG FIX:</strong> Specific mod fix: Elite Organ Gun/Caravel upgrade buttons missing; UT hover showing wrong civ name; Castle UT showing no effect description; Carrack ×2 giving 0 armor instead of +2",
        "Known limitation noted: Bonus #105 applies the food discount but the 'one age earlier' portion is not yet implemented",
        "Known limitation noted: Bonuses #81 (no buildings to age up), #283 (Chemistry/HC in Castle Age), and #352 (Siege Engineers in Castle Age) require further coding to accommodate.",
    ],
    "1.67": [
        "<strong class=\"color-accent-2\">VOICE LINES:</strong> Your selected civs voice lines will now be properly set in-game",
        "<strong class=\"color-accent-2\">Castle/Wonder Skins:</strong> Your selected castle and wonder skins will be properly set in-game",
        "After loading the latest version, a popup will show you the most recent changes",
        "'What's New' page added, reading the latest changelog",
        "'How it Works' and 'Why' pages added",
        "Updated Install Instructions",
    ],
    "1.6": [
        "Future-Proofing: The app now reads your games' DAT file *and* civ files, preventing future DLC from breaking it.",
        "All 30 missing team bonuses implemented — full vanilla team bonus coverage achieved (0 unsupported)",
        "New civ bonus #222: Cows trainable from Mills",
        "New civ bonus #356: Pastures replace Farms — clones the Khitan mechanic",
        "Brand New civ bonus #401: Blacksmith attack upgrades also affect building damage (+1 vs buildings per Forging/Iron Casting, +2 per Blast Furnace)",
        "Bonus #327 ('Blacksmith upgrades scale bonus damage') this would require changing multiple attack values manually for every unit in the game. Marked as 'Unlikely to implement' in Known Limitations",
        "Team bonus #60 added (Resources last 5% longer)",
        "Fix: Imperial Skirmisher team bonus (#41) implemented",
        "Fix: Empty Trade Carts 20% faster implemented",
    ],
    "1.4": [
        "Added bonus handlers for unique unit upgrades: Imperial Scorpion (#308), Royal Battle Elephant (#309), Royal Lancer (#310)",
        "Added bonus #9 (Elite Mercenaries) and #29 (First Crusade) castle/imperial UT support with correct UU substitution",
        "Added bonus #400: City Walls (researchable Fortified Wall HP upgrade)",
        "Added bonus #279: Each Monastery tech spawns a free Monk",
        "Added bonuses #277/#278: Gunpowder units and buildings gain attack/HP from University techs",
        "Version tracking and auto-update notifications introduced",
    ],
}


@app.context_processor
def _inject_globals():
    latest_version = next(iter(CHANGELOG))
    return {
        "app_version": __version__,
        "update_info": _update_info,
        "changelog": CHANGELOG,
        "latest_changes": CHANGELOG.get(latest_version, []),
    }


# ── Session helpers ───────────────────────────────────────────────────────────

def _session_dir() -> Path:
    sid = session.get("sid")
    if not sid:
        sid = str(uuid.uuid4())
        session["sid"] = sid
    d = SESSIONS_DIR / sid
    d.mkdir(parents=True, exist_ok=True)
    return d


# Fallback exclusion set used when civilizations.json is unavailable.
# Lists DAT internal names of civs that belong to non-standard pools
# (e.g. the Chronicles / Antiquity Empires DLC roster).  Keep in sync
# with whatever DLC ships if civilizations.json auto-detection is broken.
_EXCLUDED_VANILLA_CIVS_FALLBACK = {
    "Achaemenids", "Athenians", "Spartans", "Macedonians", "Thracians", "Puru",
}


def _get_vanilla_civs(dat_path: str) -> list[str]:
    """Load playable vanilla civ names from the DAT, excluding Gaia and any
    non-base-era civs detected via civilizations.json (falls back to a
    hardcoded set if the JSON is absent)."""
    exclusions = (load_civ_era_exclusions(dat_path)
                  or _EXCLUDED_VANILLA_CIVS_FALLBACK)
    dat = load_dat(dat_path)
    return [c.name for c in dat.civs[1:] if c.name not in exclusions]


# The DAT's internal civ.name field still uses old/pre-DE naming for a
# handful of civs. Cosmetic only — _find_civ_slot matches on the real DAT
# name, so the <option value="..."> must stay unchanged; only the label
# shown to the user in the Configure dropdown is remapped.
VANILLA_DISPLAY_NAMES: dict[str, str] = {
    "British": "Britons",
    "French":  "Franks",
}

def _civ_names_by_dat_index() -> list[str]:
    """Civ names in DAT order (0 = Gaia, 1 = Britons, …), from the player's
    civilizations.json through civ_roster — not a bundled copy, which was
    removed 2026-10-21.  Only labels the upload page's civ list."""
    return [c["name"] for c in civ_roster(_resolve_dat_path() or None)]


def _km_civ_name(km_index: int) -> str:
    """Friendly name for a 0-based KM civ index (castle/wonder/language style)."""
    dat_idx = km_index + 1
    names = _civ_names_by_dat_index()
    if 0 < dat_idx < len(names):
        return names[dat_idx]
    return str(km_index)

def _arch_name(arch_val: int) -> str:
    """The architecture set's name ("Western European"), as the wizard shows it."""
    label = next((o["label"] for o in _ARCH_OPTIONS if o["value"] == arch_val), None)
    if label:
        return label
    if 1 <= arch_val <= len(_ARCH_REP_CIVS):
        dat_idx = _ARCH_REP_CIVS[arch_val - 1]
        names = _civ_names_by_dat_index()
        if dat_idx < len(names):
            return names[dat_idx]
    return str(arch_val)


# ── Build progress (live feed) ────────────────────────────────────────────────
# The mod build runs in a background thread so the browser can poll for
# progress instead of staring at a blank page. This is an in-memory,
# single-process store, keyed by session id — fine for a local, single-user
# desktop app (no multi-worker/multi-process deployment to worry about).

_BUILD_JOBS: dict[str, dict] = {}
_BUILD_JOBS_LOCK = threading.Lock()


def _progress_push(job_id: str, line: str) -> None:
    line = line.rstrip()
    if not line:
        return
    with _BUILD_JOBS_LOCK:
        job = _BUILD_JOBS.get(job_id)
        if job is not None:
            job["lines"].append(line)


def _progress_finish(job_id: str, **result) -> None:
    with _BUILD_JOBS_LOCK:
        job = _BUILD_JOBS.get(job_id)
        if job is not None:
            job["done"] = True
            job.update(result)


class _LiveLogWriter(io.TextIOBase):
    """Stdout sink used in place of a plain StringIO when capturing
    apply_civ()'s print() calls. Mirrors completed lines into the live
    build-progress feed as they're written, while still buffering the full
    text for the per-civ "Build log" panel on the results page."""

    def __init__(self, job_id: str):
        self._job_id = job_id
        self._buf = io.StringIO()
        self._partial = ""

    def write(self, s: str) -> int:
        self._buf.write(s)
        self._partial += s
        while "\n" in self._partial:
            line, self._partial = self._partial.split("\n", 1)
            _progress_push(self._job_id, line)
        return len(s)

    def getvalue(self) -> str:
        return self._buf.getvalue()


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/build-mod")
def build_mod():
    dat_path = find_game_dat()
    civtechtrees_path = str(find_civtechtrees(dat_path) or "") if dat_path else ""
    return render_template("build_mod.html",
                           dat_path=str(dat_path or ""),
                           civtechtrees_path=civtechtrees_path)


@app.route("/upload", methods=["POST"])
def upload():
    dat_path = _clean_path(request.form.get("dat_path"))
    dat_path_obj = Path(dat_path)
    if dat_path_obj.is_dir():
        # User pointed at the folder — try to find the DAT inside it.
        candidate = dat_path_obj / "empires2_x2_p1.dat"
        if candidate.exists():
            dat_path = str(candidate)
            dat_path_obj = candidate
        else:
            flash(f"That's a folder, not a DAT file. Point to empires2_x2_p1.dat directly.", "error")
            return redirect(url_for("build_mod"))
    if not dat_path_obj.exists():
        flash(f"DAT file not found: {dat_path}", "error")
        return redirect(url_for("build_mod"))
    if dat_path_obj.is_file():
        remember_dat_path(dat_path_obj)

    # CivTechTrees path — optional; fall back to auto-detection from dat location.
    civtechtrees_path = _clean_path(request.form.get("civtechtrees_path"))
    if not civtechtrees_path:
        detected = find_civtechtrees(dat_path)
        civtechtrees_path = str(detected) if detected else ""

    files = request.files.getlist("civ_files")
    if not files or all(f.filename == "" for f in files):
        flash("Please select at least one civ JSON file.", "error")
        return redirect(url_for("build_mod"))

    sd = _session_dir()
    session["dat_path"] = dat_path

    civs = []
    for f in files:
        if not f.filename or not f.filename.endswith(".json"):
            continue
        dest = sd / f.filename
        f.save(dest)
        try:
            data = json.loads(dest.read_text(encoding="utf-8"))
            # bonuses[0] is the KM slot; an Empire Forge file has a flat list of
            # dicts there instead, which counted its keys rather than its bonuses.
            bonus_list = get_civ_bonuses(data)
            civs.append({
                "filename": f.filename,
                "name": (data.get("alias") or data.get("name")
                         or Path(f.filename).stem),
                "bonus_count": len(bonus_list),
                # -1 = the architecture's own (the wizard's "Architecture Default").
                "castle_name":  _km_civ_name(data["castle"])  if data.get("castle", -1) >= 0 else None,
                "wonder_name":  _km_civ_name(data["wonder"])  if data.get("wonder", -1) >= 0 else None,
                "arch_name":    _arch_name(data["architecture"]) if "architecture" in data else None,
            })
        except Exception as e:
            flash(f"Could not parse {f.filename}: {e}", "warning")

    if not civs:
        flash("No valid civ JSON files found.", "error")
        return redirect(url_for("build_mod"))

    # Load vanilla civ list here (alongside file uploads) so configure loads instantly.
    vanilla_civs = []
    try:
        vanilla_civs = _get_vanilla_civs(dat_path)
    except Exception as e:
        flash(f"Could not read DAT file — check the path. ({e})", "error")
        return redirect(url_for("build_mod"))

    session["civs"]              = civs
    session["vanilla_civs"]      = vanilla_civs
    session["civtechtrees_path"] = civtechtrees_path
    return redirect(url_for("configure"))


@app.route("/configure")
def configure():
    civs         = session.get("civs")
    vanilla_civs = session.get("vanilla_civs", [])
    if not civs:
        return redirect(url_for("build_mod"))

    # Auto-assign: each uploaded civ gets the next available vanilla slot.
    # (Uses the DAT's own ordering — unrelated to the dropdown's display sort below.)
    defaults = {
        c["filename"]: vanilla_civs[i] if i < len(vanilla_civs) else ""
        for i, c in enumerate(civs)
    }

    # Sort the dropdown by the friendly display name (e.g. "Britons", not the
    # DAT's internal "British") so it lands in the alphabetical spot players expect.
    vanilla_civs_sorted = sorted(
        vanilla_civs, key=lambda v: VANILLA_DISPLAY_NAMES.get(v, v).lower())

    return render_template("configure.html", civs=civs,
                           vanilla_civs=vanilla_civs_sorted, defaults=defaults,
                           vanilla_display_names=VANILLA_DISPLAY_NAMES)


@app.route("/build", methods=["POST"])
def build():
    sd = _session_dir()
    job_id = session["sid"]
    dat_path = session.get("dat_path")
    civs_meta = {c["filename"]: c for c in session.get("civs", [])}

    ordered = request.form.getlist("civ_order[]")
    if not ordered:
        flash("No civs in build order — did JavaScript run?", "error")
        return redirect(url_for("configure"))

    mod_name = request.form.get("mod_name", "Custom Civs").strip() or "Custom Civs"
    replace_map = {fn: request.form.get(f"replace_{fn}", "").strip() for fn in ordered}

    # Safety net behind the client-side check in configure.html — two civs
    # pointed at the same vanilla slot would silently clobber each other.
    seen_targets: set[str] = set()
    for target in replace_map.values():
        if target and target in seen_targets:
            flash(f'Please select a unique civilization override for all civs '
                  f'— "{target}" is selected more than once.', "error")
            return redirect(url_for("configure"))
        seen_targets.add(target)

    with _BUILD_JOBS_LOCK:
        _BUILD_JOBS[job_id] = {"lines": [], "done": False, "error": None}

    threading.Thread(
        target=_run_build_job,
        args=(job_id, sd, dat_path, civs_meta, ordered, replace_map, mod_name),
        daemon=True,
    ).start()

    return render_template("building.html")


@app.route("/build/progress")
def build_progress():
    job_id = session.get("sid")
    with _BUILD_JOBS_LOCK:
        job = _BUILD_JOBS.get(job_id)
    if job is None:
        return jsonify(lines=[], total=0, done=True, error="No build in progress.")

    since = request.args.get("since", 0, type=int)
    payload = {
        "lines": job["lines"][since:],
        "total": len(job["lines"]),
        "done": job["done"],
        "error": job.get("error"),
        "report": job.get("report"),        # a failed build's; the results page reads its own
    }

    if job["done"] and not job.get("error"):
        # Hand the finished build's location off to the real Flask session —
        # the background thread that built it has no request context (and
        # therefore no session) of its own to do this directly.
        session["results_path"] = job.get("results_path")
        session["out_file"]     = job.get("out_file")
        session["out_name"]     = job.get("out_name")
        session["mod_name"]     = job.get("mod_name")    # the lobby lists the data mod by it

    return jsonify(payload)


def _run_build_job(job_id, sd, dat_path, civs_meta, ordered, replace_map, mod_name):
    report_civs: list[dict] = []        # build_report.civ_entry, one per civ
    try:
        _progress_push(job_id, "Loading game data…")
        dat = load_dat(dat_path)
        dat_path_obj = Path(dat_path)

        ct_folder = _find_civ_techtrees_folder(dat_path_obj)

        ai_stubs:    dict[str, bytes] = {}
        button_pngs: dict[str, bytes] = {}
        per_civ_tt:  dict[str, bytes] = {}
        string_lines: dict[str, list[str]] = {lang: [] for lang in LANGUAGES}
        build_results = []
        # Maps DAT slot -> (name_string_id, uu_icon_id) for civilizations.json
        # patching (civ-picker name + unique-unit thumbnail). Mirrors build_all.py.
        civs_overrides: dict[int, dict] = {}

        # Fixed, non-per-civ strings for bonus 308/309/310's shared unit slots.
        # Mirrors build_all.py's identical block.
        from civ_appender import FIXED_UNIT_NAME_STRINGS
        for lang in LANGUAGES:
            for sid, text in FIXED_UNIT_NAME_STRINGS:
                string_lines[lang].append(f'{sid} "{text}"')

        # Pre-compute which techtree positions will be replaced so we can skip
        # writing vanilla names for them.  AoE2 DE key-value files are
        # first-definition-wins — writing "Britons" first then "Horsey Boys" second
        # would leave the vanilla name in place.
        replaced_name_sids: set[int] = set()
        for _fn in ordered:
            _replace = replace_map.get(_fn, "")
            if not _replace:
                continue
            _slot = _find_civ_slot(dat, _replace)
            if _slot is None:
                continue
            _sid = civ_name_sid(dat.civs[_slot].name, dat_path, slot=_slot)
            if _sid is not None:
                replaced_name_sids.add(_sid)

        # Write vanilla civ name strings upfront, skipping replaced positions.
        for entry in civ_roster(dat_path)[1:]:       # slot 0 is Gaia
            sid = entry["name_sid"]
            if sid is None or sid in replaced_name_sids:
                continue
            vanilla_name = entry["name"]
            for lang in LANGUAGES:
                string_lines[lang].append(f'{sid} "{vanilla_name}"')
                string_lines[lang].append(f'{sid + 80000} "Click to play as {vanilla_name}."')

        total = sum(1 for fn in ordered if civs_meta.get(fn) and replace_map.get(fn))
        done_count = 0

        for fn in ordered:
            replace = replace_map.get(fn, "")
            meta = civs_meta.get(fn)
            if not meta or not replace:
                continue

            done_count += 1
            civ_path = sd / fn
            if not civ_path.exists():
                build_results.append({"name": meta["name"], "replace": replace,
                                      "error": f"Uploaded file missing: {fn}"})
                report_civs.append(build_report.civ_entry(
                    meta["name"], replace, file=fn, error="uploaded file missing"))
                _progress_push(job_id, f"[{done_count}/{total}] {meta['name']}: "
                                       f"ERROR — uploaded file missing")
                continue

            civ_def = json.loads(civ_path.read_text(encoding="utf-8"))
            slot = _find_civ_slot(dat, replace)
            if slot is None:
                build_results.append({"name": meta["name"], "replace": replace,
                                      "error": f"Vanilla civ '{replace}' not found in DAT"})
                report_civs.append(build_report.civ_entry(
                    meta["name"], replace, file=fn, error="that civ isn't in the game data"))
                _progress_push(job_id, f"[{done_count}/{total}] {meta['name']}: "
                                       f"ERROR — '{replace}' not found in DAT")
                continue

            # Capture the vanilla civ name BEFORE apply_civ renames the slot.
            ui_civ_name = dat.civs[slot].name

            _progress_push(job_id, f"[{done_count}/{total}] Building {meta['name']} "
                                   f"→ replaces {replace}…")
            log_buf = _LiveLogWriter(job_id)
            with contextlib.redirect_stdout(log_buf):
                # Inside the log context so diagnostic prints reach the web
                # build log; the overrides are civbuilder_v1-only no-ops for KM.
                result, uu_info_resolved = apply_civ_with_overrides(dat, civ_def, slot)
            result["replace"] = replace
            result["log"]     = log_buf.getvalue()
            build_results.append(result)
            report_civs.append(build_report.civ_entry(
                result["alias"], replace, result, log=result["log"], file=fn,
                saved=civ_def.get("saved_with")))

            alias = result["alias"]
            # Slot-keyed via the live roster: a civ a DLC added gets its own
            # name string instead of writing over Britons (the 10271 fallback).
            name_sid = civ_name_sid(ui_civ_name, dat_path, slot=slot) or 10271

            _bonuses_raw_normalized      = get_civ_bonuses(civ_def)
            _team_bonuses_raw_normalized = get_team_bonuses(civ_def)

            # Resolve UT names — wizard format supplies name directly; KM format
            # uses the bonus-table lookup which packs "Name (desc)" together.
            castle_ut_name = (
                (civ_def.get("castle_ut") or {}).get("name")
                or _ut_name(*_ut_source(civ_def, 2))
            )
            imp_ut_name = (
                (civ_def.get("imperial_ut") or {}).get("name")
                or _ut_name(*_ut_source(civ_def, 3))
            )
            # (name, description) the same way the other two routes do — see
            # build_all.ut_name_and_desc.  This is the THIRD copy of the Build
            # Mod string writer (with build_all.build_mod and the wizard's), and
            # the one the web Build Mod page runs; fixing the other two first
            # left a build from this page still listing bare UT names.
            castle_ut_desc_text = ((civ_def.get("castle_ut") or {}).get("description") or "").strip() \
                if isinstance(civ_def.get("castle_ut"), dict) else ""
            imp_ut_desc_text    = ((civ_def.get("imperial_ut") or {}).get("description") or "").strip() \
                if isinstance(civ_def.get("imperial_ut"), dict) else ""
            castle_ut_name_short, castle_ut_desc_text = (
                _kv_text(x) for x in ut_name_and_desc(castle_ut_name, castle_ut_desc_text))
            imp_ut_name_short, imp_ut_desc_text = (
                _kv_text(x) for x in ut_name_and_desc(imp_ut_name, imp_ut_desc_text))
            # Enrich result with UT names for CivTechTrees node label updates.
            result["castle_ut_name"] = castle_ut_name
            result["imp_ut_name"]    = imp_ut_name

            # Real existing-id pool slots (civ_appender.CAMPAIGN_STRING_POOL) —
            # NOT the old high-range _str_id fallback, which never worked in-game.
            castle_ut_sid = result.get("castle_ut_sid") or _str_id(slot, STR_CASTLE_UT)
            imp_ut_sid    = result.get("imp_ut_sid")    or _str_id(slot, STR_IMPERIAL_UT)
            castle_ut_desc_sid = result.get("castle_ut_desc_sid") or castle_ut_sid
            imp_ut_desc_sid    = result.get("imp_ut_desc_sid")    or imp_ut_sid
            castle_ut_help_sid = result.get("castle_ut_help_sid")
            imp_ut_help_sid    = result.get("imp_ut_help_sid")

            # uu_info was already resolved inside the log context above.
            uu_info = uu_info_resolved
            # _kv_text: a description typed over several lines split its strings
            # line, and the game dropped the civ's name with it (Safavids, 2026-10-10).
            uu_override_name = _kv_text(((civ_def.get("unique_unit") or {}).get("name") or "").strip())
            uu_override_desc = _kv_text(((civ_def.get("unique_unit") or {}).get("description") or "").strip())
            # See build_all.py's identical block for why civilizations.json's own
            # UU metadata block (unique_unit_id/elite_unique_unit_id/
            # unique_unit_string_ids/unique_unit_upgrade_id) needs explicit
            # retargeting — it's a separate block from the per-unit DAT strings
            # and is otherwise left pointing at the overwritten civ's original UU.
            civs_overrides[slot] = {
                "name_sid": name_sid,
                "icon_id": uu_info["icon_id"] if uu_info else None,
                "uu_unit_id":    uu_info["unit_id"]  if uu_info else None,
                "uu_elite_id":   uu_info["elite_id"] if uu_info else None,
                "uu_upgrade_tech_id": result.get("km_uu_elite_tech_id"),
                # The civ's own UTs, for civilizations.json (patch_civilizations_list).
                "castle_ut_tech_id": result.get("castle_ut_tech_id"),
                "imp_ut_tech_id":    result.get("imp_ut_tech_id"),
                # "+ Add Unit" lines: their AI role (added_lines.patch_unitline_roles).
                "added_lines":       result.get("added_lines") or [],
                # Drop-off buildings, for dropsites.json (civ_overrides.patch_dropsites).
                "drop_offs":         result.get("drop_offs") or [],
                # Its Pasture Mill upgrades, for the AI script (civ_overrides.patch_ai_pastures).
                "pastures":          __import__("civ_overrides").pasture_ai(result),
                "uu_name_sid":   uu_info["dll_name"] if uu_info else None,
                "uu_desc_sid":   uu_info["dll_help"] if uu_info else None,
            }
            # Also look up the elite unit's dll_name for string writes.
            uu_elite_dll: int | None = None
            uu_elite_name: str | None = None
            if uu_info:
                elite_uid = uu_info.get("elite_id")
                if elite_uid is not None and elite_uid != uu_info["unit_id"]:
                    try:
                        eu = dat.civs[slot].units[elite_uid]
                        uu_elite_dll  = eu.language_dll_name
                        uu_elite_name = f"Elite {uu_override_name or uu_info['name']}"
                    except (IndexError, AttributeError):
                        pass

            # Hero name / tooltips: one helper for all three routes (build_all).
            hero_lines = hero_string_lines(dat, slot, civ_def.get("hero_unit"))

            # Build civ selection screen description with bonuses + UT names.
            # The wizard writes the blurb to `tagline` and nothing writes
            # `description`, so a schema file's own description is always "" and
            # this door used to fall back to "<Alias> civilization" while the
            # wizard door showed the real tagline. KM imports are the reverse,
            # which is why both keys are read. One key, in normalize().
            # Player text goes into `ID "text"` lines: a newline or quote in it breaks
            # the file (the wizard route already escaped these; this one did not).
            description   = _kv_text(civ_def.get("tagline") or civ_def.get("description", "") or "")
            alias_kv      = _kv_text(alias)
            civ_bonuses        = drop_unavailable(_bonuses_raw_normalized, result)
            team_bonus_entries = drop_unavailable(_team_bonuses_raw_normalized, result, team=True)
            _bonus_texts = [_BONUS_NAMES[str(e[0])] + (f" [x{e[1]}]" if len(e) > 1 and e[1] > 1 else "")
                            for e in civ_bonuses if isinstance(e, list) and _BONUS_NAMES.get(str(e[0]))]
            # Custom bonus cards — the other two routes list them; this one didn't.
            _bonus_texts += [custom_bonus.card_text(c) for c in card_homes(civ_def)["civ"]]
            _bonus_texts += age_move_texts(result)          # #149, as the other two routes
            uu_display = uu_override_name or (uu_info["name"] if uu_info else "Unique Unit")
            _tb_texts = [_TEAM_BONUS_NAMES.get(str(e[0]), "")
                         for e in team_bonus_entries if isinstance(e, list)]
            # Library cards picked as team bonuses (#54).
            _tb_texts = [t for t in _tb_texts if t] + team_card_texts(civ_def)
            _uts = [(castle_ut_name_short, castle_ut_desc_text), (imp_ut_name_short, imp_ut_desc_text)]
            # build_all.civ_description: one writer for all three routes; it
            # always writes the Team Bonus section the panel needs (#96).
            full_desc = civ_description(description or alias_kv, _bonus_texts, uu_display, _uts, _tb_texts)
            # Loading-screen tips (build_all.civ_tip_lines, all three routes).
            hero_lines += civ_tip_lines(slot, _bonus_texts, uu_display, _uts, _tb_texts)

            for lang in LANGUAGES:
                string_lines[lang].append(f'{name_sid} "{alias_kv}"')
                string_lines[lang].append(
                    f'{name_sid + 80000} "Click to play as {alias_kv}."')
                string_lines[lang].append(
                    f'{name_sid + 109879} "{full_desc}"')

                string_lines[lang].extend(hero_lines)

                # Castle UT: language_dll_help (60xxx pool SID) drives the research-button
                # hover tooltip — NOT name+21000, which is the unit-train-button slot.
                string_lines[lang].append(f'{castle_ut_sid} "{castle_ut_name_short}"')
                # "Research Name (description)" — what every vanilla UT keeps at +1000.
                string_lines[lang].append(
                    f'{castle_ut_sid + DLL_CREATION_OFFSET} "{ut_research_label(castle_ut_name_short, castle_ut_desc_text)}"')
                _castle_ut_help = f"Research <b>{castle_ut_name_short}<b> (<cost>)"
                if castle_ut_desc_text:
                    _castle_ut_help += f"\\n{castle_ut_desc_text}"
                # language_dll_help = name_sid+21000 (same slot KM uses; 60xxx pool range
                # is overwritten by campaign string files loaded after the mod).
                string_lines[lang].append(f'{castle_ut_sid + 21000} "{_castle_ut_help}"')
                # NOTE: no write to castle_ut_desc_sid — it IS castle_ut_sid+1000,
                # the short research-button label set just above.  See the matching
                # note in wizard_build.py.
                string_lines[lang].append(
                    f'{castle_ut_sid + DLL_TECH_TREE_OFFSET} "{castle_ut_name_short}"')

                # Imperial UT
                string_lines[lang].append(f'{imp_ut_sid} "{imp_ut_name_short}"')
                string_lines[lang].append(
                    f'{imp_ut_sid + DLL_CREATION_OFFSET} "{ut_research_label(imp_ut_name_short, imp_ut_desc_text)}"')
                _imp_ut_help = f"Research <b>{imp_ut_name_short}<b> (<cost>)"
                if imp_ut_desc_text:
                    _imp_ut_help += f"\\n{imp_ut_desc_text}"
                string_lines[lang].append(f'{imp_ut_sid + 21000} "{_imp_ut_help}"')
                # NOTE: same as the Castle UT above — imp_ut_desc_sid is the
                # button label slot, not a separate description slot.
                # Short name, like the Castle UT six lines up and like both UTs
                # on the wizard door: the bonus-table lookup packs "Name (desc)"
                # into one string and the F2 tech-tree node wants only the name.
                string_lines[lang].append(
                    f'{imp_ut_sid + DLL_TECH_TREE_OFFSET} "{imp_ut_name_short}"')
                # Bonus-specific research buttons (Imperial Scorpion, Royal Battle
                # Elephant, Royal Lancer — bonuses 308/309/310). Mirrors
                # build_all.py's identical block — this was previously missing
                # here entirely, leaving these buttons blank when built via the
                # web app.
                for ext in result["bonus_results"].get("extra_tech_strings", []):
                    sid, name = ext["sid"], ext["name"]
                    string_lines[lang].append(f'{sid} "{name}"')
                    _ext_label = ext.get("label") or f"Research {name}"
                    string_lines[lang].append(f'{sid + DLL_CREATION_OFFSET} "{_ext_label}"')
                    _ext_help = ext.get("hover") or f"Research <b>{name}<b> (<cost>)"
                    string_lines[lang].append(f'{sid + DLL_HELP_OFFSET} "{_ext_help}"')
                    string_lines[lang].append(f'{sid + 150000} "{name}"')
                    # language_dll_help = name+21000 (same slot used for UTs; 60xxx
                    # pool range is overwritten by campaign files loaded after the mod).
                    string_lines[lang].append(f'{sid + 21000} "{_ext_help}"')
                _owned_sids: set[int] = set()
                # KM-custom UU units' OWN name/help strings — see build_all.py's
                # identical block for why this is separate from the dll_name+10000
                # tech-tree-viewer block right below.
                for ext in result["bonus_results"].get("extra_unit_strings", []):
                    # sid+DLL_CREATION_OFFSET (name+1000) is what the engine
                    # actually reads for the Castle "create unit" button/elite
                    # tech description — must be written explicitly, same
                    # reasoning as the Castle/Imperial UT block above. desc_sid
                    # (=sid+DLL_HELP_OFFSET, computed by civ_appender) is the
                    # full tooltip.
                    # extra_unit_strings holds the richest text for these ids —
                    # real stats, real cost, the user's description.  Record the
                    # ids so the generic block below cannot overwrite them with a
                    # bare name, which is what left a custom UU's hover tooltip
                    # showing neither cost nor description (issue #34).
                    sid, name = ext["sid"], ext["name"]
                    string_lines[lang].append(f'{sid} "{name}"')
                    string_lines[lang].append(
                        f'{sid + DLL_CREATION_OFFSET} "Create {name}"')
                    help_text = ext.get("help_text", name)
                    desc_sid = ext.get("desc_sid", sid)
                    string_lines[lang].append(f'{desc_sid} "{help_text}"')
                    _owned_sids |= {sid, sid + DLL_CREATION_OFFSET, desc_sid}
                    # The Castle "create unit" button's EXTENDED hover tooltip
                    # for a UNIT is read from name+21000, NOT name+100000 — see
                    # build_all.py's identical block / civ_appender.
                    # _extended_tooltip_sid's docstring for how this was found.
                    if "ext_sid" in ext:
                        string_lines[lang].append(
                            f'{ext["ext_sid"]} "{ext.get("ext_text", name)}"')
                        _owned_sids.add(ext["ext_sid"])

                def _put(sid_: int, text: str) -> None:
                    """Write unless extra_unit_strings already owns that id."""
                    if sid_ not in _owned_sids:
                        string_lines[lang].append(f'{sid_} "{text}"')

                # UU name strings for civ selection tech tree display and Castle button.
                if uu_info:
                    uu_dll = uu_info["dll_name"]
                    _ext_sid_taken = (uu_dll + 21000) in _owned_sids
                    # A renamed vanilla UU owns pool ids (_own_renamed_uu_strings):
                    # always name it, or its pool id shows campaign text.
                    is_renamed = bool(uu_override_name) or (
                        uu_display != _KM_UU_NAMES.get(get_km_uu_index(civ_def), uu_display)
                    ) or bool(uu_info.get("vanilla") and uu_owns_strings(uu_dll))
                    if is_renamed:
                        _put(uu_dll, uu_display)
                        _put(uu_dll + DLL_CREATION_OFFSET, f"Create {uu_display}")
                    _put(uu_dll + 10000, uu_display)
                    # Quote the training cost the player is actually charged.
                    # This block previously wrote no cost at all, so a UU built
                    # through this route never showed one (issue #34).
                    _uu_hover = f"Create <b>{uu_display}<b>"
                    if uu_override_desc:
                        _uu_hover += f"\\n{uu_override_desc}"
                    _cost = uu_cost_text(dat, slot, uu_info.get("unit_id"))
                    if _cost:
                        _uu_hover += f"\\n{_cost}"
                    _uu_hover = renamed_uu_tooltip(dat, slot, uu_info, uu_info.get("unit_id"),
                                                   _kv_text(uu_display), uu_override_desc, _uu_hover)
                    _keep = keeps_vanilla_hover(uu_info, uu_dll, is_renamed, uu_override_desc,
                                                dat, slot, uu_info.get("unit_id"))
                    if not _keep:
                        _put(uu_dll + DLL_HELP_OFFSET, _uu_hover)
                    if not _ext_sid_taken and not _keep:
                        _put(uu_dll + 21000, _uu_hover)
                if uu_elite_dll and uu_elite_name:
                    _elite_hover = f"Create <b>{uu_elite_name}<b>"
                    if uu_override_desc:
                        _elite_hover += f"\\n{uu_override_desc}"
                    _ecost = uu_cost_text(dat, slot,
                                           uu_info.get("elite_id") if uu_info else None)
                    if _ecost:
                        _elite_hover += f"\\n{_ecost}"
                    _put(uu_elite_dll, uu_elite_name)
                    _put(uu_elite_dll + DLL_CREATION_OFFSET, f"Create {uu_elite_name}")
                    _put(uu_elite_dll + 10000, uu_elite_name)
                    _elite_hover = renamed_uu_tooltip(dat, slot, uu_info, (uu_info or {}).get("elite_id"),
                                                      _kv_text(uu_elite_name), uu_override_desc, _elite_hover)
                    if not keeps_vanilla_hover(uu_info, uu_elite_dll,
                                               bool(uu_info) and is_renamed, uu_override_desc,
                                               dat, slot, (uu_info or {}).get("elite_id")):
                        _put(uu_elite_dll + DLL_HELP_OFFSET, _elite_hover)
                        _put(uu_elite_dll + 21000, _elite_hover)

            flag_png = _decode_flag(civ_def)
            if flag_png:
                # Use canonical civTechTrees name (e.g. "britons") not DAT internal
                # name (e.g. "british") — game loads icons by canonical name.
                fn_img = _canonical_techtree_id(ui_civ_name, dat_path, slot=slot).lower()
                for variant in ("", "_hover", "_pressed"):
                    button_pngs[f"menu_techtree_{fn_img}{variant}.png"] = flag_png

            ai_name = f"{alias} AI (pre-alpha)"
            ai_stubs[f"resources/_common/ai/{ai_name}.ai"]  = b""
            ai_stubs[f"resources/_common/ai/{ai_name}.per"] = AI_PER_STUB

            if ct_folder:
                vanilla_tt_name = _canonical_techtree_id(ui_civ_name, dat_path, slot=slot)
                per_civ_path = ct_folder / f"{vanilla_tt_name}.json"
                if per_civ_path.exists():
                    patched = _patch_per_civ_techtree(per_civ_path, civ_def, dat, slot,
                                                        civ_result=result)
                    if patched is not None:
                        per_civ_tt[f"{vanilla_tt_name}.json"] = patched

        # Fill in vanilla per-civ CivTechTrees JSONs for every unmodified civ.
        # AoE2 DE (post 2026-06-02 patch) uses per-civ files exclusively — if any are
        # missing, the game falls back to the vanilla global and ignores all our patches.
        if ct_folder:
            for json_file in sorted(ct_folder.glob("*.json")):
                if json_file.name not in per_civ_tt:
                    per_civ_tt[json_file.name] = json_file.read_bytes()

        # Tie-break MUST be insertion order, not the line's own text — see
        # build_all.py's identical sort (which has this fix already; app.py was
        # missing it). Sorting ties alphabetically silently breaks "first-
        # definition-wins" whenever two different call sites write different
        # text to the SAME id (e.g. a bare unit name from the tech-tree-viewer
        # block + a richer formatted tooltip from extra_unit_strings) — confirmed
        # via a live build that this exact collision can shadow Gendarme's help
        # text. In the current code the richer line happens to be appended
        # first, so this is currently a latent-risk fix rather than the active
        # cause of any reported symptom, but matching build_all.py's safety net
        # costs nothing and removes the dependency on append-order staying lucky.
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

        # Generate civilizations.json with updated names + UU icon paths for
        # replaced civs. Required since the 2026-06-06 patch — AoE2 DE now
        # validates this file's entry count against the DAT civ count and
        # silently drops modded-strings civ-picker overrides without it.
        # unitlines.json too (dat_json_files: one function for all three routes).
        log_buf = _LiveLogWriter(job_id)
        with contextlib.redirect_stdout(log_buf):
            dat_jsons = dat_json_files(dat_path_obj, civs_overrides, per_civ_tt)

        # Batch language/voice assignment using KM's 3-phase algorithm.
        # A civ that couldn't be built has only its error.
        lang_assignments = [(r["civ_index"], r["lang_val"]) for r in build_results
                            if not r.get("error")]
        with contextlib.redirect_stdout(log_buf):
            assign_all_languages(dat, lang_assignments)

        _progress_push(job_id, "Packaging mod files…")
        prefix   = mod_name.lower().replace(" ", "_")
        unique_lang_values = {lang_val for _, lang_val in lang_assignments}
        # Packaging runs under the same redirect as the language pass so its
        # output — notably the "no voice files found" warning — reaches the
        # build log the user actually sees, not bare stdout (which a windowed
        # exe discards).
        with contextlib.redirect_stdout(log_buf):
            data_zip = _build_combined_data_zip(dat, button_pngs, per_civ_tt, mod_name=mod_name,
                                                dat_jsons=dat_jsons)
            ai_stubs.update(ai_script_files(dat_path_obj, civs_overrides))   # the game's AI, patched (Pastures)
            ui_zip   = _build_combined_ui_zip(ai_stubs, button_pngs, combined_strings,
                                              mod_name=mod_name,
                                              lang_values=unique_lang_values,
                                              dat_path=dat_path,
                                              icon_ids={ov.get("icon_id") for ov in civs_overrides.values()})

        report = build_report.make_report(mod_name, dat_path, report_civs, log=log_buf.getvalue())
        out_path = sd / f"{prefix}.zip"
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as outer:
            outer.writestr(f"{prefix}-data.zip", data_zip)
            outer.writestr(f"{prefix}-ui.zip",   ui_zip)
            outer.writestr(f"{prefix}-build-report.txt", report)
        (sd / "report.txt").write_text(report, encoding="utf-8")

        # Store results in a file — logs make them too large for a cookie session.
        results_path = sd / "results.json"
        results_path.write_text(json.dumps(build_results), encoding="utf-8")

        out_name = f"{prefix}.zip"
        _progress_push(job_id, f"Done — {out_name} ready to download.")
        _progress_finish(job_id, results_path=str(results_path),
                         out_file=str(out_path), out_name=out_name, mod_name=mod_name)
    except Exception as e:
        import traceback
        traceback.print_exc()  # still goes to the real console for debugging
        with _BUILD_JOBS_LOCK:
            last_lines = list((_BUILD_JOBS.get(job_id) or {}).get("lines") or [])[-15:]
        # The civs it never reached, or stopped on, belong in the report too.
        reported = {c["file"] for c in report_civs}
        report_civs += [build_report.civ_entry(civs_meta[fn]["name"], replace_map[fn], file=fn)
                        for fn in ordered
                        if fn in civs_meta and replace_map.get(fn) and fn not in reported]
        _progress_push(job_id, f"ERROR: {e}")
        _progress_finish(job_id, error=str(e) or type(e).__name__,
                         report=build_report.make_report(mod_name, dat_path, report_civs,
                                                         exc=e, last_lines=last_lines))


@app.route("/results")
def results():
    results_path = session.get("results_path")
    build_results = []
    if results_path and Path(results_path).exists():
        build_results = json.loads(Path(results_path).read_text(encoding="utf-8"))
    report_path   = Path(results_path).with_name("report.txt") if results_path else None
    report        = (report_path.read_text(encoding="utf-8")
                     if report_path and report_path.exists() else "")
    has_download  = bool(session.get("out_file") and
                         Path(session["out_file"]).exists())
    out_name      = session.get("out_name", "mod.zip")
    return render_template("results.html", results=build_results, report=report,
                           has_download=has_download, out_name=out_name,
                           mod_name=session.get("mod_name") or out_name.removesuffix(".zip"),
                           bonus_name=bonus_name, skip_reason=skip_reason)


@app.route("/limitations")
def limitations():
    return render_template("limitations.html")


@app.route("/how-it-works")
def how_it_works():
    return render_template("how_it_works.html")

@app.route("/why")
def why():
    return render_template("why.html")

@app.route("/contribute")
def contribute():
    return render_template("contribute.html")

@app.route("/changelog")
def changelog():
    return render_template("changelog.html", changelog=CHANGELOG)


@app.route("/download")
def download():
    out_file = session.get("out_file")
    out_name = session.get("out_name", "mod.zip")
    if not out_file or not Path(out_file).exists():
        flash("No output file available — please build first.", "error")
        return redirect(url_for("results"))
    return send_file(out_file, as_attachment=True, download_name=out_name)


@app.route("/reset")
def reset():
    session.clear()
    return redirect(url_for("index"))


# ── Civ Builder ───────────────────────────────────────────────────────────────

_ARCH_OPTIONS = [
    {"value": 1,  "label": "Central European",       "example": "Goths, Teutons, Huns"},
    {"value": 2,  "label": "Western European",        "example": "Britons, Franks, Celts"},
    {"value": 3,  "label": "East Asian",              "example": "Japanese, Chinese, Koreans"},
    {"value": 4,  "label": "Middle Eastern",          "example": "Persians, Saracens, Turks"},
    {"value": 5,  "label": "Mesoamerican",            "example": "Aztecs, Mayans"},
    {"value": 6,  "label": "Mediterranean",           "example": "Byzantines, Italians, Spanish"},
    {"value": 7,  "label": "South Asian",             "example": "Hindustanis, Dravidians"},
    {"value": 8,  "label": "Eastern European",        "example": "Magyars, Slavs, Bulgarians"},
    {"value": 9,  "label": "African",                 "example": "Ethiopians, Malians"},
    {"value": 10, "label": "Southeast Asian",         "example": "Khmer, Malay, Burmese"},
    {"value": 11, "label": "Central Asian / Nomadic", "example": "Tatars, Cumans, Mongols"},
    {"value": 12, "label": "South American",           "example": "Inca, Mapuche, Muisca, Tupi"},
    # icon_set 13, NEW in Viking Sagas: the Vikings were Central European until
    # that DLC gave them their own set, which is why the value-1 example above
    # no longer names them.  Offered only when the player's DAT actually has
    # icon_set 13 — on an older one it would copy Central European under a
    # Nordic label.
    {"value": 13, "label": "Nordic",                   "example": "Vikings, Varangians, Danes"},
]

# Unit the civ starts the game with, written to civ.resources[263].
# Mirrors civ_appender.STARTING_SCOUT_UNITS; the unit need not be trainable.
_SCOUT_OPTIONS = [
    {"value": 448,  "label": "Scout Cavalry",  "example": "Default — most civilizations"},
    {"value": 751,  "label": "Eagle Scout",    "example": "Aztecs, Mayans"},
    {"value": 1755, "label": "Camel Scout",    "example": "Gurjaras"},
    {"value": 2550, "label": "Champi Runner",  "example": "Inca, Mapuche, Muisca, Tupi"},
]


@app.route("/resources/uniticons/<path:filename>")
def serve_unit_icon(filename):
    return send_from_directory(Path(__file__).parent / "uniticons", filename)


@app.route("/builder")
def builder_landing():
    return render_template("builder_landing.html")


@app.route("/builder/new")
def builder_new():
    return render_template("builder_wizard.html")


@app.route("/api/builder/detect-dat")
def api_builder_detect_dat():
    """Return auto-detected DAT and CivTechTrees paths (may be empty strings if not found)."""
    dat = find_game_dat()
    dat_path = str(dat) if dat else ""
    ct_path  = str(find_civtechtrees(dat) or "") if dat else ""
    return jsonify({"dat_path": dat_path, "civtechtrees_path": ct_path, "found": bool(dat_path)})


@app.route("/api/builder/validate-dat")
def api_builder_validate_dat():
    """Is this path usable as the game DAT?  Cheap enough to run as you type.

    Auto-detection only knows the default install locations, so anyone with
    Steam on a second drive (`D:\\SteamLibrary\\...`) has to type the path by
    hand — and until now the wizard gave them **no** signal either way.  The
    path was saved to the draft, prewarm was fired and its answer thrown away,
    and the status line kept showing "Not auto-detected" forever.  A user on a
    D: drive reported "I entered it manually and it doesn't work"; his path was
    in fact correct, and nothing told him so (2026-09-22).

    Deliberately does not parse the DAT: that is ~16s, far too slow for typing
    feedback, and prewarm already does it in the background.  This answers the
    questions that actually go wrong — wrong drive, folder instead of file,
    typo in the filename — and reports whether CivTechTrees was found alongside,
    which is the other half of a usable install.
    """
    raw = _clean_path(request.args.get("dat_path"))
    if not raw:
        return jsonify({"ok": False, "reason": "Enter the path to empires2_x2_p1.dat."})

    p = Path(raw)
    if p.is_dir():
        # Same helpfulness the /upload route already has: people paste the folder.
        candidate = p / "empires2_x2_p1.dat"
        if candidate.exists():
            p = candidate
        else:
            return jsonify({"ok": False,
                            "reason": "That's a folder, not the DAT file. "
                                      "Point to empires2_x2_p1.dat itself."})
    if not p.exists():
        hint = ""
        # A drive letter that isn't there at all is worth calling out — it is the
        # single most common cause on a machine with more than one drive.
        if len(raw) > 1 and raw[1] == ":" and not Path(raw[:3]).exists():
            hint = f" Drive {raw[0].upper()}: isn't reachable from here."
        return jsonify({"ok": False, "reason": f"No file at that path.{hint}"})
    if not p.is_file():
        return jsonify({"ok": False, "reason": "That path isn't a file."})
    if p.name.lower() != "empires2_x2_p1.dat":
        return jsonify({"ok": False,
                        "reason": f"Expected empires2_x2_p1.dat, got {p.name}."})
    try:
        size_mb = p.stat().st_size / (1024 * 1024)
    except OSError as e:                                          # noqa: BLE001
        return jsonify({"ok": False, "reason": f"Cannot read that file: {e}"})
    if size_mb < 1:
        return jsonify({"ok": False,
                        "reason": f"That file is only {size_mb:.1f} MB — too small "
                                  f"to be the game DAT."})

    remember_dat_path(p)
    ct = find_civtechtrees(p)
    return jsonify({"ok": True, "dat_path": str(p), "size_mb": round(size_mb, 1),
                    "civtechtrees_path": str(ct) if ct else "",
                    "reason": "" if ct else
                              "Found the DAT, but no CivTechTrees folder beside it — "
                              "set that below if your build looks wrong."})


def _unit_skin_options(dat, roster) -> dict:
    """#157: the Trade Cart, King and Villager looks this game has, each named
    by the civs that wear it — or by the axis's own name (the Villager's
    "Chronicles"), which leaves out the look every architecture has."""
    from civ_appender import UNIT_SKIN_AXES, skin_axis_options

    def civs_label(idxs):
        nm = [roster[i]["name"] for i in idxs if i < len(roster) and roster[i].get("name")]
        return ", ".join(nm[:3]) + (f" and {len(nm) - 3} more" if len(nm) > 3 else "")
    out = {}
    for a, spec in UNIT_SKIN_AXES.items():
        opts = skin_axis_options(dat, a)
        if spec.get("named"):
            out[a] = [{"value": o["value"], "name": spec["named"], "label": spec["named"]}
                      for o in opts if 1 not in o["civs"]]
        else:
            out[a] = [{"value": o["value"], "name": civs_label(o["civs"][:1]), "label": civs_label(o["civs"])}
                      for o in opts]
    return out


@app.route("/api/builder/unit-skins")
def api_builder_unit_skins():
    """The identity scene's Trade Cart, King and Villager options, reading the
    game file if it isn't yet: the meta answers without them when it's cold
    (it must never wait on a parse), and the scene asks here after."""
    from build_civ import civ_roster
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path:
        return jsonify({})
    try:
        return jsonify(_unit_skin_options(_get_dat(dat_path), civ_roster(dat_path) or []))
    except Exception as exc:                                      # noqa: BLE001
        return jsonify({"error": str(exc)}), 500


@app.route("/api/builder/meta")
def api_builder_meta():
    # value = dat_index - 1 (KM 0-based convention; 0 = Britons).
    # Antiquity / Chronicles civs are excluded: their wonder and castle models
    # are not available to base-game civs.
    # Read the PLAYER's civilizations.json, not our bundled copy, for the same
    # reason the build does: a DLC adds civs, and a frozen list silently offers
    # the wrong roster.  Before this, the wonder, castle and voice pickers were
    # stuck at 53 civs and the three Viking Sagas civs simply did not exist in
    # the wizard.  Falls back to the bundled copy on its own.
    from build_civ import civ_roster
    from civ_appender import (_UNLOCK_UNIT_BONUSES, MONK_SKIN_OPTIONS, MONASTERY_SKIN_OPTIONS,
                              SCENARIO_MONK_SKINS, monk_skin_units,
                              _ARCH_REP_CIVS)
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    roster = civ_roster(dat_path) or []
    if not roster:
        roster = [{"name": c.get("internal_name", ""), "era": c.get("era", "base")}
                  for c in _civ_list]
    civ_options = sorted([
        {"value": i - 1, "label": c.get("name", "")}
        for i, c in enumerate(roster)
        if i > 0 and c.get("era", "base") != "antiquity" and c.get("name")
    ], key=lambda x: x["label"])

    # Architecture and Monk sets are partitions of the DAT, so offer only the
    # ones the player's DAT actually contains.  Viking Sagas added both a
    # thirteenth architecture and an eleventh Monk; on an older DAT neither
    # exists, and the option would quietly copy its representative civ's OLD
    # art under the new label.
    arch_options = _ARCH_OPTIONS
    monk_options = MONK_SKIN_OPTIONS
    monastery_options = MONASTERY_SKIN_OPTIONS
    # #157: needs the DAT (looks are read from it), so empty when it's cold —
    # the pickers then offer only the architecture's.
    unit_skin_options: dict = {}
    # Use the DAT only if it is ALREADY parsed.  This route is awaited by the
    # wizard's init() before anything renders, so it must never be the thing
    # that triggers a parse: doing so made a cold start sit on "Loading..." for
    # 34 seconds (measured 2026-09-24, shipped in 2.2.0 — my regression).
    # `/api/builder/prewarm` exists to fill this cache on a background thread,
    # which is the whole reason meta was fast before.  Cold, we fall back to the
    # unfiltered lists, which is exactly the pre-2.2.0 behaviour.
    if dat_path and dat_path in _DAT_OBJ_CACHE:
        try:
            _pd = _DAT_OBJ_CACHE[dat_path]
            _sets = {c.icon_set for c in _pd.civs[1:]}
            arch_options = [a for a in _ARCH_OPTIONS if a["value"] in _sets]

            def _monk_of(idx):
                u = (_pd.civs[idx].units[125]
                     if _pd.civs[idx].units and len(_pd.civs[idx].units) > 125 else None)
                return u.standing_graphic if u else None

            _seen: dict = {}
            for _i in range(1, len(_pd.civs)):
                _g = _monk_of(_i)
                if _g is not None:
                    _seen.setdefault(_g, []).append(_i)
            # A Monk option is real here only if its representative civ heads a
            # partition no earlier option already covers.
            _claimed: set = set()
            monk_options = []
            for _o in MONK_SKIN_OPTIONS:
                if _o["value"] in SCENARIO_MONK_SKINS:     # a scenario Monk: if this game has it
                    if monk_skin_units(_pd, _o["value"]) is not None:
                        monk_options.append(_o)
                    continue
                _g = _monk_of(_o["value"])
                if _g is None or _g in _claimed:
                    continue
                _claimed.add(_g)
                monk_options.append(_o)
            # Monasteries the same way: an option is offered only when its civ
            # still heads its own Monastery look in this game.
            _claimed = set()
            monastery_options = []
            for _o in MONASTERY_SKIN_OPTIONS:
                if _o.get("scenario"):                       # a scenario building, if this game has it
                    _su = _pd.civs[0].units
                    if _o["value"] < len(_su) and _su[_o["value"]] is not None:
                        monastery_options.append(_o)
                    continue
                _u = _pd.civs[_o["value"]].units[104] if _o["value"] < len(_pd.civs) else None
                _g = _u.standing_graphic if _u is not None else None
                if _g is None or _g in _claimed:
                    continue
                _claimed.add(_g)
                monastery_options.append(_o)
            unit_skin_options = _unit_skin_options(_pd, roster)
        except Exception:                                        # noqa: BLE001
            arch_options, monk_options = _ARCH_OPTIONS, MONK_SKIN_OPTIONS
            monastery_options = MONASTERY_SKIN_OPTIONS
    # Driven by voice_wwise_map.json, not a fixed count: the build extracts
    # those clips from the player's own Wwise banks, so offering a voice the
    # map can't name would silently ship a civ with no audio.  A rebuilt map
    # adds the option by itself.
    # Waypoint flags (#87): one per civ, by DAT index (resource 73).  The
    # Chronicles civs carry the generic flag, so they aren't offered; with the
    # DAT parsed, only civs whose flag is their own.
    flag_options = sorted([
        {"value": i, "label": c.get("name", "")}
        for i, c in enumerate(roster)
        if i > 0 and c.get("era", "base") != "antiquity" and c.get("name")
    ], key=lambda x: x["label"])
    if dat_path and dat_path in _DAT_OBJ_CACHE:
        _fd = _DAT_OBJ_CACHE[dat_path]
        _generic = _fd.civs[0].resources[73] if len(_fd.civs[0].resources) > 73 else None
        flag_options = [o for o in flag_options if o["value"] < len(_fd.civs)
                        and len(_fd.civs[o["value"]].resources) > 73
                        and _fd.civs[o["value"]].resources[73] not in (0, -1, _generic)]
    voice_options = sorted([
        {"value": i - 1, "label": c.get("name", "")}
        for i, c in enumerate(roster)
        if i > 0 and (i - 1) in voice_values() and c.get("name")
    ], key=lambda x: x["label"])
    # bonus_id → unit_ids, so the wizard can derive the "Unlock ..." bonuses
    # from the tech tree without keeping its own copy of the table.
    unlock_bonuses = {
        str(bid): list(spec["units"]) for bid, spec in _UNLOCK_UNIT_BONUSES.items()
    }
    # Units a card's unit replaces (Scythian Horse Archer -> Cavalry Archer
    # line), so ticking the card can untick them in the tree the player sees.
    unlock_replaces = {
        str(bid): list(spec["replaces"]) for bid, spec in _UNLOCK_UNIT_BONUSES.items()
        if spec.get("replaces")
    }
    # Did the civ list come from the player's own game?  civ_roster falls back
    # to the copy we ship when the game isn't found (or a hand-picked DAT has
    # no civilizations.json beside it).  That copy is a backup and dates from
    # our last release — civs a later patch added are missing from it — so the
    # wizard says so rather than quietly offering the stale list.
    from build_civ import _find_adjacent_json
    roster_from_game = bool(dat_path and _find_adjacent_json(Path(dat_path), "civilizations.json"))
    return jsonify({
        "roster_from_game": roster_from_game,
        "architectures": arch_options,
        "civs": civ_options,
        "voices": voice_options,
        "starting_scouts": _SCOUT_OPTIONS,
        "monk_skins": monk_options,
        # #157: the Trade Cart, King and Villager looks this game has, each
        # named by the civs that wear it.
        "unit_skins": unit_skin_options,
        "monastery_skins": monastery_options,
        "waypoint_flags": flag_options,
        # Goes on every preview and scene-art URL, so a browser never shows art
        # it cached before game_sprites' output changed.
        "art_version": _PREVIEW_VERSION,
        "unlock_bonuses": unlock_bonuses,
        "unlock_replaces": unlock_replaces,
        # Cards retired into the tree, the hero panel or a Look (retired_cards):
        # the wizard no longer mirrors these into the bonus list.
        "retired_cards": sorted(__import__("retired_cards").RETIRED),
        # Units only a deliberate pick puts in a tree: never in a new civ's seed.
        "seed_excluded_units": sorted(__import__("retired_cards").SEED_EXCLUDED_UNITS),
        # A draft below it gets retired_cards' one-time tree upgrades on load.
        "tree_version": __import__("retired_cards").TREE_VERSION,
        # Display names for the identity scene ("Hagia Sophia" rather than
        # "Byzantines").  Written by scripts/import_km_art.py; absent until that
        # has been run, so the wizard falls back to civ names.
        "scene_names": _scene_names(),
        # civ option value -> KM art index (they diverge past 44; see above)
        "scene_art_index": _scene_art_index(civ_options),
        # architecture value -> the civ option value whose art it borrows, so the
        # scene can draw a concrete wonder/castle for "— Architecture Default —".
        # Mirrors _ARCH_REP_CIVS (DAT indices) shifted into the KM 0-based
        # convention the wonder/castle selects use.
        "arch_rep_civs": {
            str(i + 1): dat_idx - 1 for i, dat_idx in enumerate(_ARCH_REP_CIVS)
        },
    })


_SCENE_NAMES_PATH = Path(__file__).parent / "static" / "data" / "scene_names.json"
_scene_names_cache: dict | None = None

# KM's art arrays are indexed by HIS civ order, which matches ours only up to
# index 44.  His snapshot predates the current DAT ordering of the Three
# Kingdoms / Dynasties of China civs: he has Shu/Wu/Wei at 45-47 and
# Jurchens/Khitans at 48-49, where the live DAT has Shu=48 … Khitans=52.
# Without this remap, choosing Shu would silently render a Jurchen castle.
_SCENE_ART_OVERRIDES = {48: 45, 49: 46, 50: 47, 51: 48, 52: 49}

# Which art indices actually exist is read off disk rather than hardcoded to
# KM's 0-49, so hand-gathered additions (the South American civs, which postdate
# his snapshot) light up without touching this file.  A civ is mapped if EITHER
# a castle or a wonder exists for it; the other slot 404s to a placeholder.
_SCENE_ART_DIRS = (("castles", "castle"), ("wonders", "wonder"))
_SCENE_ART_RE = re.compile(r"^(?:castle|wonder)_(\d+)\.webp$")


def _scene_names() -> dict:
    """KM's wonder/castle/language display-name arrays, indexed by ART index."""
    global _scene_names_cache
    if _scene_names_cache is None:
        try:
            with open(_SCENE_NAMES_PATH, encoding="utf-8") as f:
                _scene_names_cache = json.load(f)
        except (OSError, json.JSONDecodeError):
            _scene_names_cache = {}
    return _scene_names_cache


def _scene_art_index(civ_options: list[dict]) -> dict[str, int]:
    """civ option value -> KM art index, omitting civs KM has no art for.

    Civs newer than KM's snapshot (Muisca, Mapuche, Tupi) are simply absent; the
    wizard renders a labelled placeholder for those rather than a broken image.
    """
    available: set[int] = set()
    base = Path(__file__).parent / "static" / "img" / "scene"
    for sub, _stem in _SCENE_ART_DIRS:
        try:
            for f in (base / sub).iterdir():
                m = _SCENE_ART_RE.match(f.name)
                if m:
                    available.add(int(m.group(1)))
        except OSError:
            pass

    out: dict[str, int] = {}
    for opt in civ_options:
        v = opt["value"]
        art = _SCENE_ART_OVERRIDES.get(v, v)
        if art in available:
            out[str(v)] = art
    return out


_TECHTREE_DATA_PATH = Path(__file__).parent / "static" / "aoe2techtree" / "data" / "data.json"
_techtree_data: dict | None = None

def _load_techtree_data() -> dict:
    global _techtree_data
    if _techtree_data is None:
        with open(_TECHTREE_DATA_PATH, encoding="utf-8") as f:
            _techtree_data = json.load(f)
    return _techtree_data


@app.route("/api/builder/techtree")
def api_builder_techtree():
    """Return a localtree array ([[unitIds], [buildingIds], [techIds]]) for a
    given civ, or the full master tree if civ=full (or omitted).

    data.json now uses SE format: top-level key 'civs' (not 'techtrees'),
    with per-civ dicts having 'Unit', 'Building', 'Tech' integer arrays.
    """
    civ = request.args.get("civ", "full")
    td  = _load_techtree_data()

    if civ == "full":
        # Every id some civ has, with units kept to the nodes the editor
        # draws.  The per-civ lists also hold units with no node (every UU, the
        # Longship, ...), and a blank civ seeded with one could never untick
        # it: the Longship rode into every new civ that way once Viking Sagas
        # made it unlockable by any civ.  Buildings and techs stay as they
        # were: the Fish Trap (199) has no node of its own, yet its presence
        # is what keeps its make-avail tech (quirk 15).
        from civ_appender import _editor_nodes
        nodes = _editor_nodes()
        all_units = set()
        all_bldgs = set()
        all_techs = set()
        for cv in td.get("civs", {}).values():
            all_units.update(cv.get("Unit", []))
            all_bldgs.update(cv.get("Building", []))
            all_techs.update(cv.get("Tech", []))
        return jsonify({
            "units":     sorted(all_units & nodes["units"]),
            "buildings": sorted(all_bldgs),
            "techs":     sorted(all_techs),
        })

    civs = td.get("civs", {})
    if civ not in civs:
        return jsonify({"error": f"Unknown civ: {civ}"}), 404

    cv = civs[civ]
    return jsonify({
        "units":     cv.get("Unit",     []),
        # The Malay list the Harbor, which their Castle Age UT gives them; in
        # the tree it replaces the Dock from the start (2.8.0), so not here.
        "buildings": [b for b in cv.get("Building", []) if b != 1189],
        "techs":     cv.get("Tech",     []),
    })


@app.route("/api/builder/techtree/civs")
def api_builder_techtree_civs():
    td = _load_techtree_data()
    return jsonify(sorted(td.get("civs", {}).keys()))


@app.route("/api/builder/custom-bonus/catalog")
def api_builder_custom_bonus_catalog():
    """Groups, jobs, attributes and pickable units/buildings for the composer.

    Names come from the tech-tree data (no DAT needed), deduplicated by name —
    the tree lists e.g. three Town Centers, and a card on any one of them
    reaches the others through the upgrade line at build time.  Art and each
    unit's training building come from the per-civ tree layouts, which carry
    the current picture index for every node.
    """
    import custom_bonus
    from civ_appender import _string_table
    td = _load_techtree_data()
    strings = _string_table()
    static = Path(app.static_folder)
    nodes = _techtree_nodes()

    def _icon(kind: str, sid: int) -> str:
        pic = nodes.get((kind, sid), {}).get("picture")
        candidates = []
        if pic is not None:
            candidates.append(f"aoe2techtree/img/{'Unit' if kind == 'unit' else 'Building'}/{pic}.png")
        candidates.append(f"aoe2techtree/img/{'Units' if kind == 'unit' else 'Buildings'}/{sid}.jpg")
        for rel in candidates:
            if (static / rel).exists():
                return url_for("static", filename=rel)
        return ""

    def _entries(section: str, kind: str) -> list[dict]:
        out, seen = [], set()
        for sid, info in sorted(td["data"].get(section, {}).items(), key=lambda kv: int(kv[0])):
            # Display names only — internal names are codenames (ACOAR, WCTW2).
            name = strings.get(int(info.get("LanguageNameId") or -1), "")
            if kind == "building" and int(sid) in custom_bonus.PICKER_HIDDEN_BUILDINGS:
                continue
            if kind == "unit":
                if int(sid) in custom_bonus.PICKER_HIDDEN:
                    continue            # before the name dedupe, or a hidden
                                        # form can claim its partner's name
                name = custom_bonus.PICKER_NAMES.get(int(sid), name)
            if not name or name in seen:
                continue
            seen.add(name)
            entry = {"id": int(sid), "name": name, "kind": kind, "icon": _icon(kind, int(sid))}
            if kind == "unit":
                entry["category"] = nodes.get((kind, int(sid)), {}).get("category", "other")
            out.append(entry)
        if kind == "building":
            for bid, (bname, pic) in custom_bonus.PICKER_EXTRA_BUILDINGS.items():
                if bname not in seen:
                    rel = f"aoe2techtree/img/Building/{pic}.png"
                    out.append({"id": bid, "name": bname, "kind": kind,
                                "icon": url_for("static", filename=rel) if (static / rel).exists() else ""})
        return sorted(out, key=lambda e: e["name"])

    def _art(icon: str) -> str:
        # Font Awesome classes pass through; files resolve to a URL.
        return icon if icon.startswith("fa-") else url_for("static", filename=f"icons/units/{icon}")

    cat = custom_bonus.catalog()
    for item in cat["groups"] + cat["jobs"]:
        item["icon"] = _art(item["icon"])
    cat["units"]     = _entries("Unit", "unit")
    cat["buildings"] = _entries("Building", "building")
    cat["unit_categories"] = [{"id": k, "label": v} for k, v in _UNIT_CATEGORIES.items()]

    # Individual techs.  Unique techs are left out — another civ's can't be
    # researched, and the "Unique techs" tile covers this civ's own — and so are
    # the ages, which have their own tiles.
    techs, seen = [], set()
    for sid, info in sorted(td["data"].get("Tech", {}).items(), key=lambda kv: int(kv[0])):
        tid = int(sid)
        node = nodes.get(("tech", tid), {})
        if tid in custom_bonus.TECH_AGES or node.get("node_type") == "UniqueTech" or not node:
            continue
        name = strings.get(int(info.get("LanguageNameId") or -1), "")
        if not name or name in seen:
            continue
        seen.add(name)
        rel = f"aoe2techtree/img/Tech/{node.get('picture')}.png"
        techs.append({"id": tid, "name": name, "kind": "tech", "category": node.get("category", "other"),
                      "icon": url_for("static", filename=rel) if (static / rel).exists() else ""})
    # Revetments and Fort Walls (#173): the tree's "+" makes them per civ, so a
    # card names them by a placeholder the build swaps (added_lines.
    # UPGRADE_CARD_TECHS), with Fortified Wall's picture as in the tree.
    from added_lines import BUILDING_UPGRADES, UPGRADE_CARD_TECHS
    wall = nodes.get(("tech", 194), {}).get("picture")
    rel = f"aoe2techtree/img/Tech/{wall}.png"
    for key, tid in UPGRADE_CARD_TECHS.items():
        techs.append({"id": tid, "name": BUILDING_UPGRADES[key]["tech"], "kind": "tech", "category": "tc",
                      "icon": url_for("static", filename=rel) if wall and (static / rel).exists() else ""})
    cat["techs"] = sorted(techs, key=lambda e: e["name"])
    cat["tech_categories"] = [{"id": k, "label": v} for k, v in _TECH_CATEGORIES.items()]

    # Which effects each target can take, from the DAT's unit stats (garrison
    # space only where something can garrison, range only on ranged units...).
    # The DAT may still be loading on a first visit: then offer everything, as
    # before, and say so — the composer asks again shortly.
    dat_path = session.get("dat_path") or find_game_dat()
    if dat_path and str(dat_path) in _DAT_OBJ_CACHE:
        dat_path = str(dat_path)
        if dat_path not in _CB_ALLOWED_CACHE:
            _CB_ALLOWED_CACHE[dat_path] = _custom_bonus_dat_parts(_get_dat(dat_path), cat)
        parts = _CB_ALLOWED_CACHE[dat_path]
        cat["allowed"] = parts["allowed"]
        cat["bonus_classes"] = parts["bonus_classes"]
        cat["lines"] = parts["lines"]
        for u in cat["units"]:
            u["top"] = u["id"] in parts["tops"]
    else:
        cat["allowed_pending"] = True
        if dat_path and str(dat_path) not in _DAT_LOADING:
            dat_path = str(dat_path)
            _DAT_LOADING.add(dat_path)

            def _warm():
                try:
                    _get_dat(dat_path)
                finally:
                    _DAT_LOADING.discard(dat_path)
            threading.Thread(target=_warm, daemon=True).start()
    return jsonify(cat)


# dat_path -> _custom_bonus_dat_parts result; the DAT never changes under a path.
_CB_ALLOWED_CACHE: dict[str, dict] = {}


def _custom_bonus_dat_parts(dat, cat: dict) -> dict:
    """The composer's DAT-derived parts: effects per target, unit lines, tops.

    A single-unit pick means "this unit and up" (#63), so its effects are
    judged on that chain; a line tile on the whole line.  `tops` are units
    nothing upgrades from — their "and up" is just themselves."""
    names = {u["id"]: u["name"] for u in cat["units"]}
    icons = {u["id"]: u["icon"] for u in cat["units"]}
    fwd = custom_bonus.upgrade_edges(dat)
    lines = custom_bonus.unit_lines(dat, set(names))
    entries = ([(f"unit:{uid}", "unit", custom_bonus.upgrades_after(fwd, uid)) for uid in names]
               + [(f"building:{b['id']}", "building", b["id"]) for b in cat["buildings"]]
               + [(f"line:{ln['base']}", "unit", ln["members"]) for ln in lines])
    return {
        "allowed": custom_bonus.allowed_attrs(dat, entries),
        "bonus_classes": custom_bonus.bonus_classes(dat, entries),
        "lines": [{"id": ln["base"], "name": f"{names[ln['base']]} line",
                   "building": ln["building"], "building_name": ln["building_name"],
                   "category": _CATEGORY_OF_BUILDING.get(ln["building"], "other"),
                   "icon": icons.get(ln["base"], ""),
                   "members": [names[m] for m in ln["members"]]} for ln in lines],
        "tops": {uid for uid in names if not (fwd.get(uid, set()) - {uid})},
    }


# Training building -> picker chip.  Order matters: a unit trained in two places
# (Spearman at the Barracks and a Bohemian building) files under the first.
_UNIT_CATEGORIES = {
    "barracks": "Barracks", "archery": "Archery Range", "stable": "Stable",
    "siege": "Siege Workshop", "dock": "Dock", "castle": "Castle", "other": "Other",
}
_CATEGORY_OF_BUILDING = {12: "barracks", 87: "archery", 101: "stable",
                         49: "siege", 45: "dock", 82: "castle"}
_TECH_CATEGORIES = {
    "tc": "Town Center", "eco": "Economy", "blacksmith": "Blacksmith", "university": "University",
    "monastery": "Monastery", "military": "Military", "dock": "Dock", "castle": "Castle", "other": "Other",
}
_TECH_CATEGORY_OF_BUILDING = {
    109: "tc", 68: "eco", 562: "eco", 584: "eco", 84: "eco", 2556: "eco", 1808: "eco", 1734: "eco",
    103: "blacksmith", 209: "university", 104: "monastery", 1806: "monastery",
    12: "military", 87: "military", 101: "military", 49: "military", 45: "dock", 82: "castle",
}
_techtree_node_cache: dict | None = None


def _techtree_nodes() -> dict:
    """(kind, id) -> {"picture", "category"} from every civ's tree layout."""
    global _techtree_node_cache
    if _techtree_node_cache is None:
        order = list(_CATEGORY_OF_BUILDING)
        nodes: dict = {}
        for path in sorted((_TECHTREE_DATA_PATH.parent / "trees").glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for n in data.get("units_techs", []) + data.get("buildings", []):
                use = n.get("use_type")
                if use not in ("Unit", "Building", "Tech"):
                    continue
                key = (use.lower(), n.get("node_id"))
                entry = nodes.setdefault(key, {"picture": n.get("picture_index"), "buildings": set(),
                                               "node_type": n.get("node_type")})
                if n.get("building_id") is not None:
                    entry["buildings"].add(n["building_id"])
        for (kind, _), entry in nodes.items():
            if kind == "tech":
                # Techs file under the building that researches them.
                b = sorted(entry["buildings"])
                entry["category"] = next((_TECH_CATEGORY_OF_BUILDING[x] for x in b
                                          if x in _TECH_CATEGORY_OF_BUILDING), "other")
            else:
                known = [b for b in order if b in entry["buildings"]]
                entry["category"] = _CATEGORY_OF_BUILDING[known[0]] if known else "other"
            del entry["buildings"]
        _techtree_node_cache = nodes
    return _techtree_node_cache


# ── Custom bonus library ─────────────────────────────────────────────────────
# The player's cards, independent of any civ — see custom_bonus.py "Library".

@app.route("/builder/custom-bonuses")
def builder_custom_bonuses():
    return render_template("custom_bonuses.html")


@app.route("/builder/units")
def builder_unit_library():
    return render_template("unit_library.html")


@app.route("/api/custom-bonuses", methods=["GET"])
def api_custom_bonuses_list():
    import custom_bonus
    return jsonify({"bonuses": custom_bonus.load_library(),
                    "path": str(custom_bonus.library_path())})


@app.route("/api/custom-bonuses", methods=["POST"])
def api_custom_bonuses_save():
    import custom_bonus
    card = custom_bonus.upsert(request.get_json(silent=True) or {})
    if card is None:
        return jsonify({"error": "That bonus has no target or no valid effects."}), 400
    return jsonify(card)


@app.route("/api/custom-bonuses/<card_id>", methods=["DELETE"])
def api_custom_bonuses_delete(card_id):
    import custom_bonus
    if not custom_bonus.delete(card_id):
        return jsonify({"error": "No such bonus."}), 404
    return jsonify({"ok": True})


@app.route("/api/custom-bonuses/import", methods=["POST"])
def api_custom_bonuses_import():
    import custom_bonus
    f = request.files.get("file")
    try:
        data = json.loads(f.read().decode("utf-8")) if f else request.get_json(force=True)
    except (ValueError, UnicodeDecodeError):
        return jsonify({"error": "That file isn't valid JSON."}), 400
    if not custom_bonus.unpack(data):
        return jsonify({"error": "No custom bonuses found in that file."}), 400
    return jsonify(custom_bonus.import_cards(data))


@app.route("/api/custom-bonuses/export")
def api_custom_bonuses_export():
    """Download the library, or just ?ids=a,b — as a shareable pack file."""
    import custom_bonus
    cards = custom_bonus.load_library()
    ids = {i for i in (request.args.get("ids") or "").split(",") if i}
    if ids:
        cards = [c for c in cards if c["id"] in ids]
    body = json.dumps(custom_bonus.pack(cards), indent=2)
    name = "custom_bonus.json" if len(cards) == 1 else "custom_bonuses.json"
    return app.response_class(body, mimetype="application/json", headers={
        "Content-Disposition": f'attachment; filename="{name}"'})


# ── Unit library (#150) ──────────────────────────────────────────────────────
# Added lines and line edits saved from the tech tree editor — unit_library.py.

@app.route("/api/unit-library", methods=["GET"])
def api_unit_library_list():
    import unit_library
    return jsonify({"units": unit_library.load_library(), "path": str(unit_library.library_path())})


@app.route("/api/unit-library", methods=["POST"])
def api_unit_library_save():
    import unit_library
    entry = unit_library.upsert(request.get_json(silent=True) or {})
    if entry is None:
        return jsonify({"error": "There's nothing to save in that unit."}), 400
    return jsonify(entry)


@app.route("/api/unit-library/<entry_id>", methods=["DELETE"])
def api_unit_library_delete(entry_id):
    import unit_library
    if not unit_library.delete(entry_id):
        return jsonify({"error": "No such unit."}), 404
    return jsonify({"ok": True})


@app.route("/api/unit-library/import", methods=["POST"])
def api_unit_library_import():
    import unit_library
    f = request.files.get("file")
    try:
        data = json.loads(f.read().decode("utf-8")) if f else request.get_json(force=True)
    except (ValueError, UnicodeDecodeError):
        return jsonify({"error": "That file isn't valid JSON."}), 400
    if not unit_library.unpack(data):
        return jsonify({"error": "No saved units found in that file."}), 400
    return jsonify(unit_library.import_entries(data))


@app.route("/api/unit-library/export")
def api_unit_library_export():
    """Download the library, or just ?ids=a,b — as a shareable file."""
    import unit_library
    entries = unit_library.load_library()
    ids = {i for i in (request.args.get("ids") or "").split(",") if i}
    if ids:
        entries = [e for e in entries if e["id"] in ids]
    body = json.dumps(unit_library.pack(entries), indent=2)
    stem = "".join(c if c.isalnum() else "_" for c in entries[0]["name"]).strip("_") if len(entries) == 1 else ""
    name = f"{stem or 'unit'}.json" if len(entries) == 1 else "custom_units.json"
    return app.response_class(body, mimetype="application/json", headers={
        "Content-Disposition": f'attachment; filename="{name}"'})


@app.route("/api/builder/bonuses/catalog")
def api_builder_bonuses_catalog():
    from bonus_names import (unsupported_bonuses, unsupported_team_bonuses,
                             DEPRECATED_BONUSES)
    with open(Path(__file__).parent / "bonus_names.json", encoding="utf-8") as f:
        names = json.load(f)
    with open(Path(__file__).parent / "team_bonus_names.json", encoding="utf-8") as f:
        team_names = json.load(f)
    unsupported_ids = {b["id"] for b in unsupported_bonuses()}
    # Deprecated bonuses still build for civs that reference them; they are just
    # not offered for new picks. See bonus_names.DEPRECATED_BONUSES.
    hidden_ids = unsupported_ids | set(DEPRECATED_BONUSES)
    # Unit cards retired into the tech tree, the hero panel or a Look: a civ
    # that carries one is converted on load (/api/builder/retire-cards).
    from retired_cards import HERO_CARDS, RETIRED as RETIRED_UNIT_CARDS
    hidden_ids |= RETIRED_UNIT_CARDS

    # ...and, as for unique techs and unique units, a bonus the PLAYER's OWN DAT
    # cannot implement.  A card is built by cloning its techs' effect commands,
    # so the twelve Viking Sagas bonuses are inert for anyone still on the
    # previous patch, where those tech slots are nameless and empty.  Only
    # bonuses that HAVE techs are judged this way: plenty are implemented from
    # `ec_list` instead and carry none, and hiding those would empty the picker.
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if dat_path:
        try:
            _d = _get_dat(dat_path)
            from bonus_catalog import civ_bonus_techs, team_bonus_tech

            def _live(tech_id: int) -> bool:
                if tech_id >= len(_d.techs):
                    return False
                eid = _d.techs[tech_id].effect_id
                return 0 <= eid < len(_d.effects) and bool(_d.effects[eid].effect_commands)

            for k in names:
                techs = civ_bonus_techs(int(k)) or []
                if techs and not any(_live(int(x)) for x in techs):
                    hidden_ids.add(int(k))
        except Exception:                                        # noqa: BLE001
            pass
    civ_bonuses = [
        {"id": int(k), "label": v}
        for k, v in sorted(names.items(), key=lambda x: int(x[0]))
        if int(k) not in hidden_ids
    ]
    # Team bonuses get the same treatment as civ bonuses: an id the catalog
    # cannot implement is not offered.  This list used to be unfiltered, so a
    # team bonus with no catalog entry was pickable and then silently dropped at
    # build time.
    unsupported_team_ids = {b["id"] for b in unsupported_team_bonuses()}
    # Same for team bonuses, which copy a vanilla effect wholesale: an effect
    # this DAT ships empty leaves the card doing nothing, unless a team_ec_list
    # entry stands in for it (which is exactly how the three bonuses Viking
    # Sagas hollowed out keep working).
    if dat_path:
        try:
            from bonus_catalog import team_bonus_ec_list
            for k in team_names:
                ei = team_bonus_tech(int(k))
                if ei is None:
                    continue                      # no mapping; ec_list decides
                # Out of range counts as empty, not as "cannot tell": the three
                # new civs' effects (1455-1457) simply do not exist in a DAT
                # from before the DLC, which is precisely when the card must
                # not be offered.
                live = (0 <= ei < len(_d.effects)
                        and bool(_d.effects[ei].effect_commands))
                if not live and not team_bonus_ec_list(int(k)):
                    unsupported_team_ids.add(int(k))
        except Exception:                                        # noqa: BLE001
            pass
    team_bonuses = [
        {"id": int(k), "label": v}
        for k, v in sorted(team_names.items(), key=lambda x: int(x[0]))
        if int(k) not in unsupported_team_ids
    ]
    # Everything hidden above, named, so the wizard can show an older civ the
    # cards it still carries and let the player remove them (issue #78) —
    # otherwise they are invisible in the grid but still in the file.
    # A card can also stay in the catalog but be hidden by its card override
    # (bonus_cards.json); its note says where the choice went, if anywhere.
    with open(Path(__file__).parent / "static/data/bonus_cards.json", encoding="utf-8") as f:
        cards = json.load(f)

    def _successor(k: str) -> str | None:
        if int(k) in RETIRED_UNIT_CARDS:
            return "the hero panel" if int(k) in HERO_CARDS else "the tech tree"
        if (sup := DEPRECATED_BONUSES.get(int(k))) is not None:
            return names.get(str(sup))
        note = (cards.get(k) or {}).get("_note", "")
        if m := re.search(r"Superseded by bonus (\d+)", note):
            return names.get(m.group(1))
        return "the tech tree" if "tech tree" in note else None

    card_hidden = {int(k) for k, v in cards.items()
                   if isinstance(v, dict) and (v.get("hidden") or v.get("type") == "hidden")}
    retired = {
        "civ": {k: {"label": v, "successor": _successor(k)}
                for k, v in names.items() if int(k) in hidden_ids | card_hidden},
        "team": {k: {"label": v} for k, v in team_names.items()
                 if int(k) in unsupported_team_ids},
    }
    return jsonify({"civ": civ_bonuses, "team": team_bonuses, "retired": retired})


def _ignores_armor(u) -> bool:
    """The unit ships ignoring armor: Combat Ability (attribute 63) bit 1, as
    the Leitis and the Composite Bowman do (#210)."""
    return bool(u is not None and u.type_50 and int(u.type_50.break_off_combat or 0) & 1)


def _unit_stats_block(u, graphics=None) -> dict:
    """Extract display stats from a genieutils unit object."""
    from civ_overrides import attack_delay, unit_pop
    t50 = u.type_50
    bonuses = []
    for a in t50.attacks:
        if a.class_ in _SKIP_ATTACK_CLASSES or a.amount <= 0:
            continue
        name = _ATTACK_CLASS_NAMES.get(a.class_)
        if name:
            bonuses.append([name, a.amount])
    bonuses.sort(key=lambda x: -x[1])
    try:
        train_time = int(u.creatable.train_time)
    except (AttributeError, TypeError):
        train_time = None
    return {
        "hp":          u.hit_points,
        "attack":      t50.displayed_attack,
        "melee_armor": t50.displayed_melee_armour,
        "pierce_armor": u.creatable.displayed_pierce_armour,
        "range":       t50.max_range if t50.max_range > 0 else None,
        "min_range":   t50.min_range if t50.min_range > 0 else None,
        "reflect":     round(t50.damage_reflection * 100, 2),
        "reload_time": round(t50.reload_time, 2),
        "attack_delay": attack_delay(u, graphics) if t50.max_range > 0 else None,   # #148
        "speed":       round(u.speed, 2),
        "train_time":  train_time,
        "pop":         unit_pop(u),
        "bonuses":     bonuses,
    }


def _builds_info(dat, u) -> dict:
    """#194: the one building a builder unit puts up (the Serjeant's Donjon),
    and what else it may — the tech tree editor's land buildings, by name
    (Gaia's copy, which no build renames).  {} for any other unit."""
    import civ_overrides as co
    from civ_appender import _editor_nodes, _string_table
    b = co.own_building(u)
    if b is None and not co.can_build(u):
        return {}
    units, names = dat.civs[0].units, _string_table()
    name = lambda i: names.get(units[i].language_dll_name) if 0 <= i < len(units) and units[i] is not None else None  # noqa: E731
    opts = sorted(({"id": i, "name": name(i)} for i in _editor_nodes()["buildings"]
                   if i not in (199, 45) and i < len(units) and units[i] is not None
                   and units[i].type == 80 and name(i)), key=lambda o: o["name"])
    if b is None:                     # a soldier with no building of its own (2.8.0)
        return {"builds": None, "can_build": True, "build_options": opts}
    return {"builds": b, "builds_name": name(b) or f"building {b}", "build_options": opts}


_UU_COMBAT_CACHE: dict[tuple, dict] = {}


def _uu_units(dat, km_idx: int):
    """(base, elite, ids) of a unique unit as the mod builds it: a vanilla
    UU's own units, from its make-avail and elite techs; a custom or scenario
    one copied and given its preset (km_custom_uu._apply_preset_stats).  Elite
    None when it has none of its own; ids (base, elite) are the game units
    read, for icons and forms.  (None, None, None) for one the DAT can't resolve."""
    import civ_appender as ca
    import km_custom_uu as kcu
    from copy import deepcopy
    units = dat.civs[1].units
    if km_idx in ca._KM_UU_TECHS:
        t1, t2 = ca._KM_UU_TECHS[km_idx]
        base = next((int(c.a) for c in dat.effects[dat.techs[t1].effect_id].effect_commands if c.type == 2), None)
        if base is None:
            return None, None, None
        elite = next((int(c.b) for c in dat.effects[dat.techs[t2].effect_id].effect_commands
                      if c.type == 3 and int(c.a) == base), None)
        eu = units[elite] if elite is not None and elite != base else None
        return units[base], eu, (base, elite if eu is not None else None)
    if (p := getattr(kcu, "PRESETS", {}).get(km_idx)) is not None:
        b, e = p["base_unit_id"], p.get("elite_unit_id") or p["base_unit_id"]
        bu, eu = deepcopy(units[b]), deepcopy(units[e])
        kcu._apply_preset_stats(bu, eu, p)               # the build's own step
        return bu, eu, (b, e)
    return None, None, None


def _uu_combat(dat_path: str, km_idx: int) -> dict | None:
    """The UU's attack and armour classes, base and elite, built the way the
    mod builds it: a vanilla UU's units from its make-avail and elite techs,
    a custom or scenario one copied and given its preset (km_custom_uu.
    _apply_preset_stats).  {base: {attacks, armours}, elite: {...} | None},
    each {"<class>": amount}; None for a UU the DAT can't resolve."""
    key = (dat_path, km_idx)
    if key in _UU_COMBAT_CACHE:
        return _UU_COMBAT_CACHE[key]
    bu, eu, _ = _uu_units(_get_dat(dat_path), km_idx)
    if bu is None or bu.type_50 is None:
        return None

    def tier(u):
        if u is None or u.type_50 is None:
            return None
        return {"attacks": {str(a.class_): int(a.amount) for a in u.type_50.attacks},
                "armours": {str(a.class_): int(a.amount) for a in u.type_50.armours}}
    out = {"base": tier(bu), "elite": tier(eu)}
    _UU_COMBAT_CACHE[key] = out
    return out


@app.route("/api/builder/uu/combat")
def api_builder_uu_combat():
    """The UU tab's bonus damage and armour rows: the unit's classes (_uu_combat)
    and the names to show them by.  ?km_idx=N."""
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path or not Path(dat_path).exists():
        return jsonify({"status": "no_dat"})
    try:
        km_idx = int(request.args.get("km_idx", ""))
    except ValueError:
        return jsonify({"status": "error", "error": "bad km_idx"}), 400
    combat = _uu_combat(dat_path, km_idx)
    if combat is None:
        return jsonify({"status": "error", "error": "unknown unit"}), 404
    return jsonify({"status": "ok", **combat,
                    "bonus_classes": [{"cls": c, "name": n} for c, n in sorted(_PANEL_CLASS_NAMES.items(),
                                                                               key=lambda kv: kv[1])]})


def _build_all_uu_stats(dat_path: str) -> dict[int, dict]:
    """
    Compute full stats for every UU from the DAT file.
    Returns km_idx → {base, elite, ranged, traits, cost}.
    Cached in _UU_STATS_CACHE keyed by dat_path.
    """
    import civ_appender as ca
    import km_custom_uu as kcu

    if dat_path in _UU_STATS_CACHE:
        return _UU_STATS_CACHE[dat_path]

    # Try the disk cache — survives app restarts, keyed by DAT mtime.
    cached = _load_uu_stats_disk(dat_path)
    if cached is not None:
        _UU_STATS_CACHE[dat_path] = cached
        return cached

    dat  = _get_dat(dat_path)
    out: dict[int, dict] = {}
    vanilla_keys = set(ca._KM_UU_TECHS.keys())
    presets      = getattr(kcu, "PRESETS", {})
    RES          = {0: "F", 1: "W", 2: "S", 3: "G"}

    # ── Vanilla units ────────────────────────────────────────────────────────
    for km_idx in vanilla_keys:
        try:
            t1, t2 = ca._KM_UU_TECHS[km_idx]
            eff1   = dat.effects[dat.techs[t1].effect_id]
            eff2   = dat.effects[dat.techs[t2].effect_id]

            base_uid: int | None = None
            for cmd in eff1.effect_commands:
                if cmd.type == 2:          # EC_ENABLE
                    base_uid = int(cmd.a); break

            if base_uid is None:
                continue

            # Match EC_UPGRADE in elite tech where a == base_uid
            elite_uid: int | None = None
            for cmd in eff2.effect_commands:
                if cmd.type == 3 and int(cmd.a) == base_uid:
                    elite_uid = int(cmd.b); break

            bu = dat.civs[0].units[base_uid]
            eu = dat.civs[0].units[elite_uid] if elite_uid is not None else None

            cost_parts: list[str] = []
            for civ_i in range(min(2, len(dat.civs))):
                parts = [
                    f"{int(rc.amount)}{RES[rc.type]}"
                    for rc in dat.civs[civ_i].units[base_uid].creatable.resource_costs
                    if rc.type in RES and rc.amount > 0
                ]
                if parts:
                    cost_parts = parts
                    break

            out[km_idx] = {
                "base":   {**_unit_stats_block(bu, dat.graphics), **_builds_info(dat, bu)},
                "elite":  _unit_stats_block(eu, dat.graphics) if eu else None,
                "ranged": bu.type_50.max_range > 0,
                "traits": _UU_TRAITS.get(km_idx, []),
                "ignores_armor": _ignores_armor(bu),
                "cost":   " ".join(cost_parts),
            }
        except Exception:
            pass

    # ── Custom units (PRESETS) ───────────────────────────────────────────────
    for km_idx, p in presets.items():
        if p.get("mode") == "scenario":
            # Built the way the mod builds them, then read — so the popup
            # can't disagree with the game (km_custom_uu.scenario_elite).
            try:
                from copy import deepcopy
                units = dat.civs[0].units
                bu = deepcopy(units[p["base_unit_id"]])
                eu = deepcopy(units[p.get("elite_unit_id") or p["base_unit_id"]])
                kcu._apply_preset_stats(bu, eu, p)     # the build's own step
                cost = " ".join(f"{int(c.amount)}{RES[c.type]}" for c in bu.creatable.resource_costs
                                if c.type in RES and c.amount > 0)
                out[km_idx] = {
                    "base":   _unit_stats_block(bu, dat.graphics),
                    "elite":  _unit_stats_block(eu, dat.graphics),
                    "ranged": bool(bu.type_50.max_range > 1),
                    "traits": _UU_TRAITS.get(km_idx, []),
                    "ignores_armor": _ignores_armor(bu),
                    "cost":   cost or None,
                }
            except Exception as e:                               # noqa: BLE001
                print(f"  WARNING: no stats for scenario unit {km_idx}: {e}", flush=True)
            continue
        try:
            base_uid = p.get("base_unit_id")
            bu = dat.civs[0].units[base_uid] if base_uid is not None else None

            hp      = p.get("hp",     (None, None)) or (None, None)
            speed_p = p.get("speed",  (None, None)) or (None, None)
            da      = p.get("displayed_attack",    (None, None)) or (None, None)
            dma     = p.get("displayed_melee_armor",  (None, None)) or (None, None)
            dpa     = p.get("displayed_pierce_armor", (None, None)) or (None, None)

            mode    = p.get("mode", "replace")
            attacks = p.get("attacks") or ([], [])

            # Derive displayed_attack from class 4 (melee) when not set explicitly
            def _class4_atk(atk_list):
                if not atk_list:
                    return None
                for item in atk_list:
                    if len(item) == 2 and isinstance(item[0], int) and item[0] == 4:
                        return item[1]
                return None

            def _r(pair, fallback):
                b = pair[0] if pair[0] is not None else (fallback() if callable(fallback) else fallback)
                e = pair[1] if pair[1] is not None else b
                return b, e

            # For attack: prefer explicit da, then class-4 amount, then base_unit field
            c4_base  = _class4_atk(attacks[0] if attacks else [])
            c4_elite = _class4_atk(attacks[1] if len(attacks) > 1 else [])
            base_da  = da[0] if da[0] is not None else (c4_base if c4_base is not None else
                        (bu.type_50.displayed_attack if bu else None))
            elite_da = da[1] if da[1] is not None else (c4_elite if c4_elite is not None else base_da)

            base_ma, elite_ma = _r(dma, lambda: bu.type_50.displayed_melee_armour    if bu else None)
            base_pa, elite_pa = _r(dpa, lambda: bu.creatable.displayed_pierce_armour if bu else None)

            base_range  = bu.type_50.max_range   if bu else None
            base_reload = bu.type_50.reload_time if bu else None
            base_speed  = round(bu.speed, 2)     if bu else None

            spd_b = speed_p[0] or base_speed
            spd_e = (speed_p[1] if len(speed_p) > 1 else None) or spd_b

            # Attack bonuses — only works cleanly in 'replace' mode; skip class 4 (main attack)
            def _parse_attacks(lst):
                result = []
                if mode != "replace":
                    return result
                for item in (lst or []):
                    if len(item) == 2 and isinstance(item[0], int):
                        cls, amt = item[0], item[1]
                        # class 4 = melee base attack, already shown as Attack field
                        if cls == 4 or cls in _SKIP_ATTACK_CLASSES or amt <= 0:
                            continue
                        nm = _ATTACK_CLASS_NAMES.get(cls)
                        if nm:
                            result.append([nm, amt])
                return sorted(result, key=lambda x: -x[1])

            base_bon  = _parse_attacks(attacks[0] if attacks else [])
            elite_bon = _parse_attacks(attacks[1] if len(attacks) > 1 else [])

            # Training cost — unit_cost may be None
            uc       = p.get("unit_cost") or {}
            uu_tup   = uc.get("uu") if uc else None
            cost_mode = uc.get("mode", "full")
            if cost_mode == "full" and isinstance(uu_tup, (tuple, list)) and len(uu_tup) == 4:
                cost_str = " ".join(f"{int(v)}{['F','W','S','G'][i]}"
                                    for i, v in enumerate(uu_tup) if v)
            elif cost_mode == "amount" and isinstance(uu_tup, list) and bu is not None:
                # [(slot_idx, amount), ...] — slot index into base unit's ResourceCosts array,
                # keeps the inherited resource type, only amount is overridden.
                slot_amts = {int(si): int(amt) for si, amt in uu_tup}
                parts = []
                for si, rc in enumerate(bu.creatable.resource_costs):
                    amt = slot_amts.get(si, int(rc.amount))
                    if rc.type in RES and amt > 0:
                        parts.append(f"{amt}{RES[rc.type]}")
                cost_str = " ".join(parts) if parts else None
            else:
                cost_str = None

            hp_b = hp[0]
            hp_e = hp[1] if len(hp) > 1 and hp[1] is not None else hp_b

            def _tier(hp_v, da_v, ma_v, pa_v, spd_v, bons):
                return {
                    "hp":          hp_v,
                    "attack":      da_v,
                    "melee_armor": ma_v,
                    "pierce_armor":pa_v,
                    "range":       base_range if base_range and base_range > 0 else None,
                    "min_range":   None,
                    "reload_time": round(base_reload, 2) if base_reload else None,
                    "speed":       spd_v,
                    "bonuses":     bons,
                }

            out[km_idx] = {
                "base":   _tier(hp_b, base_da,  base_ma,  base_pa,  spd_b, base_bon),
                "elite":  _tier(hp_e, elite_da, elite_ma, elite_pa, spd_e, elite_bon),
                "ranged": bool(base_range and base_range > 0),
                "traits": _UU_TRAITS.get(km_idx, []),
                "ignores_armor": _ignores_armor(bu),
                "cost":   cost_str,
            }
        except Exception:
            pass

    _UU_STATS_CACHE[dat_path] = out
    _save_uu_stats_disk(dat_path, out)   # persist so future restarts skip the parse
    return out


def _resolve_dat_path(arg: str | None = None) -> str:
    """The DAT to read, from the request, then the session, then detection.

    The wizard sends `draft.dat_path`, but **`civ_schema` strips `dat_path`
    when a civ is saved** — correctly, since it is machine-specific and has no
    business in a shared `.civbuilder.json`.  So every draft loaded from a saved
    civ arrives without one.

    `/builder/build` has always fallen back to the session, so builds kept
    working; these read-only helper routes did not, so they silently returned
    nothing.  The visible result was that **loading a saved civ made every
    unique unit's stat popup read "No stats available"** while the civ still
    built fine — reported by a user 2026-09-21, and impossible to connect to
    "you opened a saved civ" from the outside.

    Each candidate has to exist on disk before it wins, so a path that has gone
    stale — a moved install, a civ file edited by hand, a drive that is not
    mounted — falls through to the next one instead of being honoured into a
    blank screen.
    """
    for candidate in (_clean_path(arg),
                      _clean_path(session.get("dat_path")),
                      str(find_game_dat() or "")):
        if candidate and Path(candidate).exists():
            return candidate
    return ""


@app.route("/api/builder/prewarm")
def api_builder_prewarm():
    """Start DAT parsing + UU stat computation in a background thread.

    Called by the JS as soon as dat_path is known (step 1 page load), so the
    cache is warm long before the user reaches the UU picker step.
    """
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path:
        return jsonify({"status": "skipped", "reason": "no dat_path"})
    if dat_path not in _PREVIEWS_WARMED:
        _PREVIEWS_WARMED.add(dat_path)
        threading.Thread(target=_warm_previews, args=(dat_path,), daemon=True).start()
    if dat_path in _UU_STATS_CACHE:
        return jsonify({"status": "already_cached"})

    def _warm():
        try:
            _build_all_uu_stats(dat_path)
        except Exception as exc:
            print(f"[prewarm] {exc}")

    threading.Thread(target=_warm, daemon=True).start()
    return jsonify({"status": "warming"})


@app.route("/civ/view")
def civ_view():
    """Show off a civ (#57): an in-game-style card, Markdown / text to copy,
    and a print layout.  The civ comes from the Builder (localStorage) or a
    dropped .civbuilder.json; the page posts it to /api/civ/summary."""
    return render_template("civ_view.html")


def _summary_unit_name():
    """The game's unit names for the civ view's Units (#153), when the game is
    found; None leaves the tech tree's names."""
    try:
        dat_path = _resolve_dat_path(None)
        if not dat_path:
            return None
        from civ_appender import _display_name
        units = _get_dat(dat_path).civs[0].units
        return lambda uid: (_display_name(units[uid].language_dll_name, None)
                            if 0 <= uid < len(units) and units[uid] is not None else None)
    except Exception:                           # noqa: BLE001 — names are a nicety here
        return None


@app.route("/api/civ/summary", methods=["POST"])
def api_civ_summary():
    import civ_summary
    from civ_schema import from_draft, is_empireforge, is_km_format
    raw = (request.get_json(silent=True) or {}).get("civ")
    if not isinstance(raw, dict) or not raw:
        return jsonify({"error": "No civ given."}), 400
    try:
        # A Builder draft has no `format` either, so is_km_format would take it
        # for a KM file: tell them apart first (drafts carry _draftVer, and
        # their bonuses are dicts where KM's are nested lists).
        bonuses = raw.get("bonuses") or []
        is_draft = "_draftVer" in raw or (bonuses and isinstance(bonuses[0], dict))
        if is_empireforge(raw):
            schema = raw
        elif is_draft or not is_km_format(raw):
            schema = from_draft(raw)
        else:
            schema = from_draft(_km_to_draft(raw))
        techtree = json.loads(_FULL_TREE_FILE.read_text(encoding="utf-8"))
        summary = civ_summary.summarize(schema, _uu_catalog_entries(), techtree, _summary_unit_name())
    except Exception as exc:                    # noqa: BLE001 — a bad file is the user's, not a 500
        return jsonify({"error": f"Couldn't read that civ: {exc}"}), 400
    # The civ as a file, for "Save civ with this description": an Empire Forge
    # file exactly as it came in; a Builder draft or KM file converted.
    return jsonify({"summary": summary,
                    "markdown": civ_summary.to_markdown(summary),
                    "text": civ_summary.to_text(summary),
                    "civ_file": raw if is_empireforge(raw) else schema,
                    "converted": not is_empireforge(raw)})


@app.route("/api/civ/render", methods=["POST"])
def api_civ_render():
    """Markdown and plain text for a summary the player edited on the card
    (contenteditable lists, description, show/hide options) — the same
    renderer as /api/civ/summary, so edits reach the copies."""
    import civ_summary
    summary = (request.get_json(silent=True) or {}).get("summary")
    if not isinstance(summary, dict) or not summary.get("name"):
        return jsonify({"error": "No summary given."}), 400
    try:
        return jsonify({"markdown": civ_summary.to_markdown(summary), "text": civ_summary.to_text(summary)})
    except (KeyError, TypeError, AttributeError) as exc:
        return jsonify({"error": f"Couldn't render that summary: {exc}"}), 400


_FULL_TREE_FILE = Path(__file__).parent / "static" / "aoe2techtree" / "data" / "trees" / "FULL.json"


@app.route("/api/builder/uu/catalog")
def api_builder_uu_catalog():
    return jsonify(_uu_catalog_entries())


def _uu_catalog_entries() -> list[dict]:
    """The UU picker's entries: km_idx, name, icon, stats, training cost.

    Shared by the picker endpoint and the civ share page (#57), so a unit
    looks the same in both."""
    import civ_appender as ca
    import km_custom_uu as kcu

    # km_idx → icon filename (only confirmed-present entries)
    _ICON_MAP: dict[int, str] = {
        0:  "041_50730.png",   # Longbowman
        1:  "046_50730.png",   # Throwing Axeman
        2:  "050_50730.png",   # Huskarl
        4:  "044_50730.png",   # Samurai
        5:  "036_50730.png",   # Chu Ko Nu
        6:  "035_50730.png",   # Cataphract
        7:  "037_50730.png",   # Mameluke
        8:  "043_50730.png",   # War Elephant
        11: "042_50730.png",   # Mangudai
        12: "047_50730.png",   # Woad Raider
        13: "106_50730.png",   # Conquistador
        14: "110_50730.png",   # Jaguar Warrior
        16: "105_50730.png",   # Tarkan
        17: "117_50730.png",   # War Wagon
        18: "133_50730.png",   # Genoese Crossbowman
        21: "099_50730.png",   # Magyar Huszar
        22: "114_50730.png",   # Boyar
        23: "190_50730.png",   # Organ Gun
        24: "195_50730.png",   # Shotel Warrior
        26: "191_50730.png",   # Camel Archer
        27: "231_50730.png",   # Ballista Elephant
        29: "230_50730.png",   # Arambai
        30: "232_50730.png",   # Rattan Archer
        32: "251_50730.png",   # Keshik
        33: "252_50730.png",   # Kipchak
        34: "253_50730.png",   # Leitis
        35: "355_50730.png",   # Coustillier
        36: "356_50730.png",   # Serjeant
        37: "369_50730.png",   # Obuch
        38: "370_50730.png",   # Hussite Wagon
        45: "405_50730.png",   # Centurion
        82: "408_50730.png",   # Monaspa
        84: "436_50730.png",   # Fire Archer
        86: "461_50730.png",   # Iron Pagoda
        87: "463_50730.png",   # Liao Dao
        3:  "045_50730.png",   # Teutonic Knight
        9:  "039_50730.png",   # Janissary
        10: "038_50730.png",   # Berserk
        15: "108_50730.png",   # Plumed Archer
        19: "385_50730.png",   # Ghulam
        20: "097_50730.png",   # Kamayuk
        25: "197_50730.png",   # Gbeto
        28: "233_50730.png",   # Karambit Warrior
        31: "249_50730.png",   # Konnik
        78: "390_50730.png",   # Chakram Thrower
        79: "386_50730.png",   # Urumi Swordsman
        80: "389_50730.png",   # Ratha
        81: "407_50730.png",   # Composite Bowman
        83: "434_50730.png",   # White Feather Guard
        85: "432_50730.png",   # Tiger Cavalry
        # Custom units
        39: "377_50730.png",   # Crusader Knight
        40: "351_50730.png",   # Xolotl Warrior
        41: "058_50730.png",   # Saboteur
        42: "299_50730.png",   # Ninja
        43: "144_50730.png",   # Flamethrower
        44: "300_50730.png",   # Photonman
        46: "319_50730.png",   # Apukispay
        48: "166_50730.png",   # Amazon Warrior
        49: "165_50730.png",   # Amazon Archer
        50: "297_50730.png",   # Iroquois Warrior
        51: "357_50730.png",   # Hetaireia
        52: "260_50730.png",   # Gendarme
        54: "379_50730.png",   # Ritterbruder
        55: "256_50730.png",   # Kazak
        56: "376_50730.png",   # Szlachcic
        58: "236_50730.png",   # Rajput
        60: "207_50730.png",   # Numidian Javelinman
        61: "350_50730.png",   # Sosso Guard
        62: "136_50730.png",   # Swiss Pikeman
        63: "359_50730.png",   # Headhunter
        64: "368_50730.png",   # Teulu
        65: "366_50730.png",   # Maillotins
        66: "206_50730.png",   # Hashashin
        67: "163_50730.png",   # Highlander
        68: "361_50730.png",   # Stradiot
        69: "216_50730.png",   # Ahosi
        70: "162_50730.png",   # Landsknecht
        71: "181_50730.png",   # Clibinarii
        72: "259_50730.png",   # Silahtar
        73: "119_50730.png",   # Jaridah
        74: "081_50730.png",   # Wolf Warrior
        76: "375_50730.png",   # Castellan
        53: "317_50730.png",   # Cuahchiqueh
        57: "244_50730.png",   # Cuirassier
        59: "180_50730.png",   # Seljuk Archer
        77: "306_50730.png",   # Wind Warrior
    }

    from civ_schema import RETIRED_UUS
    unsupported = {47, 75}
    vanilla_keys = set(ca._KM_UU_TECHS.keys())
    catalog = []

    # Load full stats from DAT if a path is available
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    stats_map: dict[int, dict] = {}
    if dat_path:
        try:
            stats_map = _build_all_uu_stats(dat_path)
        except Exception as e:                                   # noqa: BLE001
            # Was a bare `pass`.  A DAT that will not parse then looked exactly
            # like a unit that has no stats, and the popup said "No stats
            # available" with nothing anywhere explaining why.
            print(f"  WARNING: could not read unit stats from {dat_path!r}: {e}",
                  flush=True)

    # A vanilla UU is built by cloning its make-avail and elite techs, so one
    # whose techs are empty placeholders in THIS DAT cannot be built at all —
    # the three Viking Sagas units are empty slots for anyone who has not
    # updated.  Same rule the UT catalog uses.  KM-custom UUs are unaffected:
    # they are built from a base unit, not from a DAT tech.
    missing_in_dat: set[int] = set()
    derived_icons: dict[int, str] = {}
    elite_upgrades: dict[int, dict] = {}     # km_idx -> the game's Elite upgrade cost/time (#68)
    if dat_path:
        try:
            _d = _get_dat(dat_path)
            _res = {0: "food", 1: "wood", 2: "stone", 3: "gold"}
            for i, (_mk, _el) in ca._KM_UU_TECHS.items():
                if 0 <= _el < len(_d.techs):
                    _t = _d.techs[_el]
                    elite_upgrades[i] = {
                        "cost": {_res[c.type]: c.amount for c in _t.resource_costs
                                 if c.type in _res and c.amount > 0},
                        "time": next((loc.research_time for loc in _t.research_locations
                                      if loc.location_id >= 0), None),
                    }

            def _tech_live(tech_id: int) -> bool:
                if tech_id >= len(_d.techs):
                    return False
                eid = _d.techs[tech_id].effect_id
                return 0 <= eid < len(_d.effects) and bool(_d.effects[eid].effect_commands)

            missing_in_dat = {i for i, pair in ca._KM_UU_TECHS.items()
                              if not all(_tech_live(t) for t in pair)}

            # A vanilla UU's icon file is always "<base unit's icon_id>_50730.png"
            # — checked against all 50 hand-listed vanilla entries, and every
            # one matches.  So derive it rather than hand-listing the next one:
            # the six South American units and the three Viking Sagas units were
            # all missing purely because nobody had added a map entry.  The
            # 36 KM-custom entries stay hand-listed (their cloned base unit does
            # not carry the right icon) and still win as an override.
            def _base_unit(tech_id: int) -> int | None:
                if not _tech_live(tech_id):
                    return None
                for c in _d.effects[_d.techs[tech_id].effect_id].effect_commands:
                    if c.type in (2, 3):
                        return int(c.a)
                return None

            for i, pair in ca._KM_UU_TECHS.items():
                if i in _ICON_MAP or i in missing_in_dat:
                    continue
                uid = _base_unit(pair[0])
                if uid is None:
                    continue
                u = next((cv.units[uid] for cv in _d.civs
                          if cv.units and len(cv.units) > uid and cv.units[uid]), None)
                icon_id = getattr(u, "icon_id", -1) if u else -1
                if isinstance(icon_id, int) and icon_id >= 0:
                    derived_icons[i] = f"{icon_id:03d}_50730.png"
        except Exception:                                        # noqa: BLE001
            missing_in_dat = set()
            derived_icons = {}

    # Only offer an icon whose file is actually there.  A map entry pointing at
    # a missing PNG renders as a broken image; `None` renders as no image, which
    # is what an un-illustrated unit should look like.  The upshot is that
    # dropping a new file into uniticons/ is the whole job — no code change.
    _icon_dir = Path(__file__).parent / "uniticons"
    preview_units: dict[int, int] = {}
    if dat_path:
        try:
            preview_units = _uu_preview_units(_get_dat(dat_path))
        except Exception:                                        # noqa: BLE001
            preview_units = {}

    for km_idx, name in ca._KM_UU_NAMES.items():
        if km_idx in unsupported or km_idx in missing_in_dat:
            continue
        icon_file = _ICON_MAP.get(km_idx) or derived_icons.get(km_idx)
        if icon_file and not (_icon_dir / icon_file).exists():
            icon_file = None
        is_vanilla = km_idx in vanilla_keys
        entry_stats = stats_map.get(km_idx)

        catalog.append({
            "km_idx":        km_idx,
            "name":          name,
            "vanilla":       is_vanilla,
            # A Chronicles Castle unit (Immortal, Strategos, ...): built like a
            # vanilla UU, shown under its own filter and badge.
            "chronicles":    km_idx in ca._CHRONICLES_UU_CARDS,
            # A scenario unit's icon is the game's own, read from the player's
            # install (/api/unit-icon) — nothing for it is bundled.
            "icon":          (f"/api/unit-icon/{kcu.SCENARIO_UUS[km_idx][1]}" if km_idx in kcu.SCENARIO_UUS
                              else f"/resources/uniticons/{icon_file}" if icon_file else None),
            "scenario":      km_idx in kcu.SCENARIO_UUS,
            # KM's custom units (civ_schema.RETIRED_UUS): listed so a civ that
            # already has one still shows it, but the picker offers it to no one else.
            "retired":       km_idx in RETIRED_UUS,
            # The game unit /api/unit-preview shows for it (None: no preview).
            "preview_unit":  preview_units.get(km_idx),
            "stats":         entry_stats,
            # The base unit ignores armor already: the trait box shows ticked (#210).
            "ignores_armor": bool(entry_stats and entry_stats.get("ignores_armor")),
            "training_cost": entry_stats["cost"] if entry_stats else None,
            "elite_upgrade": elite_upgrades.get(km_idx) or (
                {"cost": {r: v for r, v in zip(("food", "wood", "stone", "gold"),
                                               kcu.SCENARIO_ELITE_TECH["cost"]) if v},
                 "time": kcu.SCENARIO_ELITE_TECH["time"]} if km_idx in kcu.SCENARIO_UUS else None),
        })
    catalog.sort(key=lambda x: x["name"])
    return catalog


def _split_ut_label(label: str) -> tuple[str, str]:
    """'Garland Wars (Infantry +4 attack)' → ('Garland Wars', 'Infantry +4 attack')"""
    m = re.match(r'^(.+?)\s*\((.+)\)\s*$', label)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return label, ""


@app.route("/api/builder/ut/catalog")
def api_builder_ut_catalog():
    from civ_appender import _KM_CASTLE_UT_TECHS, _KM_IMP_UT_TECHS, _UT_BUILT

    # A preset is only offered if the PLAYER's OWN DAT implements its source
    # tech, because the preset works by cloning that tech's effect commands.
    # Ordonnance Companies (castle 64) is tech 1496, which is a nameless empty
    # placeholder until Viking Sagas fills it in — offering it to someone who
    # has not updated would ship a unique tech that researches and does
    # nothing.  Exactly one preset is affected today, but keying on "does this
    # tech have an effect here" rather than a version check means the next DLC
    # preset is safe the day it is added.
    #
    # If no DAT can be read we offer everything, which is the old behaviour:
    # the catalog is also used for browsing, and hiding the whole list because
    # we could not find a DAT would be worse than listing one dud.
    has_effect = None
    built_ok = lambda tier, i: True                                  # noqa: E731
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if dat_path and Path(dat_path).exists():
        try:
            dat = _get_dat(dat_path)
            # A preset built here (no vanilla source) says itself whether this game can.
            built_ok = lambda tier, i: _UT_BUILT[(tier, i)]["available"](dat)   # noqa: E731

            def has_effect(tech_id: int) -> bool:       # noqa: F811
                if tech_id >= len(dat.techs):
                    return False
                eid = dat.techs[tech_id].effect_id
                return (0 <= eid < len(dat.effects)
                        and bool(dat.effects[eid].effect_commands))
        except Exception:
            has_effect = None

    def _entries(strings, table, tier):
        out = []
        for i, label in enumerate(strings):
            if (tier, i) in _UT_BUILT:
                if not built_ok(tier, i):
                    continue
            else:
                tech_id = table.get(i)
                if tech_id is None:
                    continue
                if has_effect is not None and not has_effect(tech_id):
                    continue
            name, desc = _split_ut_label(label)
            out.append({"id": i, "label": label, "name": name, "desc": desc})
        return out

    return jsonify({"castle":   _entries(_UNIQUE_CASTLE_STRINGS, _KM_CASTLE_UT_TECHS, "castle"),
                    "imperial": _entries(_UNIQUE_IMP_STRINGS, _KM_IMP_UT_TECHS, "imperial")})


# ── Where a card comes from (#95) ───────────────────────────────────────────
# A vanilla bonus or unique tech wears the emblem of the civ it was taken
# from.  The source is the game's own: the civ-gated techs a bonus copies
# (tech.civ), the civ whose team bonus effect a team card copies, and a unique
# tech's vanilla tech.  A card that resolves to no civ, or to more than one
# (Stone Miners also generate gold: the Poles' and a Gaia tech), shows none.
# Emblems come from the player's game (every civ, newest DLC included), else
# the aoe2techtree set this app ships (fine to use, the user said 2026-11-18).
_CARD_SOURCES_CACHE: dict[str, dict] = {}
# DAT civ names that aren't the emblem's (and display) name.
_CIV_EMBLEM_NAMES = {"british": ("britons", "Britons"), "french": ("franks", "Franks"),
                     "byzantine": ("byzantines", "Byzantines"), "mayan": ("mayans", "Mayans")}
_GAME_EMBLEM_FILES = {"hindustanis": "indians"}           # the game's file name, where it differs
_DISK_EMBLEMS = Path(__file__).parent / "static" / "aoe2techtree" / "img" / "Civs"


def _civ_emblem_path(dat_path: str | None, key: str) -> Path | None:
    """The emblem for `key`: the game's civ-picker shield (<game>/widgetui/
    textures/menu/civs; not resources/_common/wpfg/resources/civ_emblems, which
    holds wide pen sketches), else the copy on disk; None if neither has it."""
    if dat_path:
        game = (Path(dat_path).parents[3] / "widgetui" / "textures" / "menu" / "civs"
                / f"{_GAME_EMBLEM_FILES.get(key, key)}.png")
        if game.exists():
            return game
    disk = _DISK_EMBLEMS / f"{key}.png"
    return disk if disk.exists() else None


# Bonuses the techs can't place: built from an effect list or a handler (no
# civ-gated tech), or one the DAT gives to two civs (281: the Poles' and a
# Gaia tech), or a bonus a second civ has since been given (Caravanserai).
# Checked bullet by bullet against every civ's in-game help text (2026-11-18,
# the aoe2techtree help strings); a card whose numbers differ from today's is
# listed when it is that civ's bonus at an older value (128: Aztecs 11%).
_CARD_SOURCE_EXTRA: dict[str, dict[int, tuple[str, ...]]] = {"civ": {
    105: ("Burgundians",), 103: ("Burgundians",), 138: ("Burgundians",),
    110: ("Franks",), 111: ("Magyars",), 112: ("Slavs",), 113: ("Byzantines",),
    114: ("Teutons",), 115: ("Turks",), 117: ("Vikings",), 119: ("Vietnamese",),
    120: ("Slavs",), 121: ("Italians",), 122: ("Italians",), 123: ("Italians",),
    124: ("Byzantines",), 125: ("Spanish",), 126: ("Spanish",), 127: ("Spanish",),
    128: ("Aztecs",), 129: ("Aztecs",), 131: ("Huns",), 132: ("Mayans",), 133: ("Mayans",),
    135: ("Koreans",), 136: ("Vietnamese",), 137: ("Bulgarians",), 149: ("Malay",),
    202: ("Bohemians",), 212: ("Hindustanis",), 219: ("Slavs",), 221: ("Armenians",),
    227: ("Spanish",), 247: ("Persians",), 281: ("Poles",), 283: ("Bohemians",),
    287: ("Persians",), 290: ("Dravidians",), 339: ("Wu",), 352: ("Jurchens",),
    356: ("Khitans",), 404: ("Bohemians",), 424: ("Persians",), 425: ("Persians",),
    427: ("Aztecs",), 52: ("Italians",), 81: ("Khmer",),
    116: ("Turks",), 118: ("Koreans",),
    461: ("Huns",), 462: ("Poles",), 463: ("Turks",),        # added from this pass
}, "team": {}}


def _card_sources(dat_path: str) -> dict:
    if dat_path in _CARD_SOURCES_CACHE:
        return _CARD_SOURCES_CACHE[dat_path]
    from bonus_catalog import civ_bonus_techs, team_bonus_tech
    from civ_appender import _KM_CASTLE_UT_TECHS, _KM_IMP_UT_TECHS
    dat = _get_dat(dat_path)
    civs: dict[int, dict] = {}
    for i, c in enumerate(dat.civs):
        key, name = _CIV_EMBLEM_NAMES.get(c.name.lower(), (c.name.lower(), c.name))
        if i > 0 and _civ_emblem_path(dat_path, key):
            civs[i] = {"name": name, "emblem": key}

    def one(slots) -> list[int] | None:
        """[the one civ], or None for none, several, or one without an emblem."""
        return [next(iter(slots))] if len(slots) == 1 and next(iter(slots)) in civs else None

    def tech_civ(tid: int) -> int:
        return dat.techs[tid].civ if 0 <= tid < len(dat.techs) else -1

    out = {"civs": {str(i): v for i, v in civs.items()}, "civ": {}, "team": {}, "castle": {}, "imperial": {}}
    with open(Path(__file__).parent / "bonus_names.json", encoding="utf-8") as f:
        for k in json.load(f):
            if (s := one({tech_civ(int(t)) for t in civ_bonus_techs(int(k)) or []} - {-1})) is not None:
                out["civ"][k] = s
    team_owner: dict[int, set] = {}
    for i, c in enumerate(dat.civs):
        team_owner.setdefault(c.team_bonus_id, set()).add(i)
    with open(Path(__file__).parent / "team_bonus_names.json", encoding="utf-8") as f:
        for k in json.load(f):
            e = team_bonus_tech(int(k))
            if e is not None and (s := one(team_owner.get(e, set()))) is not None:
                out["team"][k] = s
    for tier, table in (("castle", _KM_CASTLE_UT_TECHS), ("imperial", _KM_IMP_UT_TECHS)):
        for k, tid in table.items():
            if (s := one({tech_civ(tid)} - {-1})) is not None:
                out[tier][str(k)] = s
    slot_of = {v["name"]: i for i, v in civs.items()}
    for kind, table in _CARD_SOURCE_EXTRA.items():
        for k, names in table.items():
            have = out[kind].setdefault(str(k), [])
            have += [slot_of[n] for n in names if n in slot_of and slot_of[n] not in have]
            if not have:
                del out[kind][str(k)]
    _CARD_SOURCES_CACHE[dat_path] = out
    return out


@app.route("/api/builder/card-sources")
def api_builder_card_sources():
    """{civs: {slot: {name, emblem}}, civ|team|castle|imperial: {card id: [slots]}}
    — the civ each vanilla card comes from (_card_sources); empty without a game."""
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path or not Path(dat_path).exists():
        return jsonify({"civs": {}, "civ": {}, "team": {}, "castle": {}, "imperial": {}})
    return jsonify(_card_sources(dat_path))


@app.route("/api/civ-emblem/<name>")
def api_civ_emblem(name: str):
    """A civ's emblem (_civ_emblem_path): the player's game, else the copy on disk."""
    if not re.fullmatch(r"[a-z_]+", name):
        return ("", 404)
    path = _civ_emblem_path(_resolve_dat_path(request.args.get("dat_path")), name)
    if path is None:
        return ("", 404)
    return send_file(path, mimetype="image/png", max_age=0)


_HERO_CATALOG_CACHE: dict[str, list] = {}


@app.route("/api/builder/heroes")
def api_builder_heroes():
    """The Heroes tab's catalog, from the player's DAT (heroes.hero_catalog).
    Empty when no game is found: the tab then says so instead of guessing."""
    import added_lines
    import heroes
    from civ_appender import _string_table
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path:
        return jsonify({"heroes": [], "from_game": False})
    if dat_path not in _HERO_CATALOG_CACHE:
        dat = _get_dat(dat_path)
        # Chronicles heroes (Alexander, Leonidas) are named in their own
        # strings file; the build writes the hero's name as our own string.
        names, chron = _string_table(), added_lines.chronicles_strings()
        _HERO_CATALOG_CACHE[dat_path] = heroes.hero_catalog(
            dat, _unit_stats_block, lambda u: names.get(u.language_dll_name) or chron.get(u.language_dll_name))
    return jsonify({"heroes": _HERO_CATALOG_CACHE[dat_path], "from_game": True})


@app.route("/api/unit-icon/<int:unit_id>")
def api_unit_icon(unit_id: int):
    """A unit's in-game icon, read from the player's game and cached as WebP.

    Nothing is bundled: the picture is the one the game shows on the unit's
    button (its `icon_id`), so a DLC unit has one the day it ships.  404 when
    the game or the icon isn't found; the page falls back to its placeholder."""
    import game_art
    from dat_reader import find_unit_icon
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path:
        return ("", 404)
    dat = _get_dat(dat_path)
    # ?civ=N: that civ's own version of the unit (a Look: the Athenians' Palintonon).
    civ = request.args.get("civ", type=int)
    from civ_appender import _original_civ
    units = (_original_civ(dat, civ) if civ is not None and 0 <= civ < len(dat.civs) else dat.civs[0]).units
    if not 0 <= unit_id < len(units) or units[unit_id] is None:
        return ("", 404)
    icon_id = units[unit_id].icon_id
    game = hashlib.md5(str(Path(dat_path).resolve()).encode()).hexdigest()[:10]
    # Folder renamed whenever the conversion changes, so old copies are not served.
    cached = _cache_dir() / "icons-blue" / game / f"{icon_id}.webp"
    if not cached.exists():
        src = find_unit_icon(dat_path, icon_id)
        if src is None:
            return ("", 404)
        cached.parent.mkdir(parents=True, exist_ok=True)
        tmp = cached.with_suffix(".tmp")
        # The alpha channel is the player-colour mask: painted Player 1 Blue.
        game_art.icon_rgb(src).save(tmp, "WEBP", quality=85)
        tmp.replace(cached)
    return send_file(cached, mimetype="image/webp", max_age=0)


_PREVIEW_VERSION = "v7"        # bump when game_sprites' output changes;
                               # prune_caches() deletes the older folders
                               # (v2: kept blocks across a moved box — square holes;
                               #  v3: frames under 20 ms dropped — browsers slowed them;
                               #  v5: ships' kept blocks from the key — oar specks;
                               #  v6: the scene's waypoint flag waves;
                               #  v7: the scene doubles standard-graphics sprites)
_PREVIEWS_WARMED: set[str] = set()


def _preview_path(dat_path: str, unit_id: int, kind: str, civ: int | None = None) -> Path:
    game = hashlib.md5(str(Path(dat_path).resolve()).encode()).hexdigest()[:10]
    mine = f"_civ{civ}" if civ is not None else ""
    return _cache_dir() / f"previews-{_PREVIEW_VERSION}" / game / f"{kind}_{unit_id}{mine}.webp"


def _render_preview(dat_path: str, unit_id: int, kind: str, civ: int | None = None) -> Path | None:
    """The cached preview, rendered from the player's sprites on first ask:
    kind "still" (first idle frame) or one of game_sprites.ANIMATIONS.
    `civ`: that civ's own version of the unit (a Look: the Palintonon)."""
    import game_sprites
    from civ_appender import _original_civ
    cached = _preview_path(dat_path, unit_id, kind, civ)
    if cached.exists():
        return cached
    dat = _get_dat(dat_path)
    units = (_original_civ(dat, civ) if civ is not None and 0 <= civ < len(dat.civs) else dat.civs[0]).units
    if not 0 <= unit_id < len(units) or units[unit_id] is None:
        return None
    unit = units[unit_id]
    data = (game_sprites.still_webp(dat, dat_path, unit) if kind == "still"
            else game_sprites.animation_webp(dat, dat_path, unit, kind))
    if data is None:
        return None
    cached.parent.mkdir(parents=True, exist_ok=True)
    tmp = cached.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(cached)
    return cached


def _art_delay() -> None:
    """For trying the loaders: EF_ART_DELAY=<seconds> holds every scene-art
    and unit-preview answer that long, as a slow first render would."""
    delay = os.environ.get("EF_ART_DELAY")
    if delay:
        try:
            time.sleep(float(delay))
        except ValueError:
            pass


_SCENE_ANIMATING: set = set()          # (dat_path, slot, value) being rendered in the background


def _render_scene_art(dat_path: str, slot: str, value: int, wait: bool = False) -> Path | None:
    """The cached art for one identity-scene slot (game_sprites.scene_webp).
    A moving building (the Tupi waterfall: about a minute) answers with its
    still and renders the animation on a thread — the scene picks it up the
    next time it draws.  `wait` renders it here instead (the prewarm)."""
    import game_sprites
    kind = game_sprites.SCENE_CACHE_KIND.get(slot, f"scene-{slot}")
    cached = _preview_path(dat_path, value, kind)
    if cached.exists():
        return cached
    dat = _get_dat(dat_path)

    def write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
        return path

    if not wait and game_sprites.scene_animated(dat, slot, value):
        key = (dat_path, slot, value)
        if key not in _SCENE_ANIMATING:
            _SCENE_ANIMATING.add(key)

            def animate():
                try:
                    _render_scene_art(dat_path, slot, value, wait=True)
                finally:
                    _SCENE_ANIMATING.discard(key)
            threading.Thread(target=animate, daemon=True).start()
        still = _preview_path(dat_path, value, f"{kind}-still")
        if still.exists():
            return still
        data = game_sprites.scene_webp(dat, dat_path, slot, value, still=True)
        return write(still, data) if data is not None else None
    data = game_sprites.scene_webp(dat, dat_path, slot, value)
    return write(cached, data) if data is not None else None


@app.route("/api/scene-art/<slot>/<int:value>/size")
def api_scene_art_size(slot: str, value: int):
    """{"w", "h"} of a scene slot's art before it is drawn, so the scene can
    reserve the spot: the saved picture's size when there is one, else read
    from the sprite headers (game_sprites.scene_size)."""
    import game_sprites
    from PIL import Image
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if slot not in game_sprites.SCENE_SLOTS or not dat_path:
        return jsonify({})
    base = game_sprites.SCENE_CACHE_KIND.get(slot, f"scene-{slot}")
    for kind in (base, f"{base}-still"):
        cached = _preview_path(dat_path, value, kind)
        if cached.exists():
            with Image.open(cached) as im:
                return jsonify({"w": im.width, "h": im.height})
    size = game_sprites.scene_size(_get_dat(dat_path), dat_path, slot, value)
    return jsonify({"w": size[0], "h": size[1]} if size else {})


@app.route("/api/scene-art/<slot>/<int:value>")
def api_scene_art(slot: str, value: int):
    """Step 1's scene, drawn from the player's game: a Town Center by
    architecture, a civ's wonder, castle or Monk, a starting scout.  404 when
    the game or the sprite isn't found — the wizard then shows the bundled
    picture."""
    import game_sprites
    if slot not in game_sprites.SCENE_SLOTS:
        return ("", 404)
    _art_delay()
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path:
        return ("", 404)
    path = _render_scene_art(dat_path, slot, value)
    if path is None:
        return ("", 404)
    # A still standing in for an animation mustn't be cached by the browser,
    # and says so: the scene asks again until the animation is ready.
    still = "-still_" in path.name
    resp = send_file(path, mimetype="image/webp", max_age=0)
    if still:
        resp.headers["X-Scene-Still"] = "1"
    return resp


@app.route("/api/builder/appearances")
def api_builder_appearances():
    """Looks a unique unit may wear (civ_appender.appearance_ok): every hero and
    every unit in the UU picker of the same kind and size.  ?unit=<game unit id>
    is the UU itself (its catalog entry's preview_unit)."""
    import added_lines
    import heroes
    from civ_appender import appearance_ok, _string_table
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    try:
        target = int(request.args.get("unit", ""))
    except ValueError:
        return jsonify({"looks": []})
    if not dat_path:
        return jsonify({"looks": []})
    dat = _get_dat(dat_path)
    units = dat.civs[0].units
    if not 0 <= target < len(units) or units[target] is None:
        return jsonify({"looks": []})
    # The Chronicles units' names live in their own strings file: read from
    # the main one only, the Hippeus had no name and was left out (#151).
    names, chron = _string_table(), added_lines.chronicles_strings()
    shown = lambda u: names.get(u.language_dll_name) or chron.get(u.language_dll_name)   # noqa: E731
    hero_ids = {h["id"] for h in heroes.hero_catalog(dat, _unit_stats_block, shown)}
    pool = hero_ids | set(_uu_preview_units(dat).values())
    looks, seen = [], set()
    for uid in sorted(pool):
        u = units[uid] if 0 <= uid < len(units) else None
        name = shown(u) if u is not None else None
        if not name or name in seen or not appearance_ok(u, units[target]):
            continue
        seen.add(name)
        looks.append({"id": uid, "name": name, "hero": uid in hero_ids})
    looks.sort(key=lambda x: x["name"].casefold())
    return jsonify({"looks": looks})


@app.route("/api/unit-preview/<int:unit_id>/meta")
def api_unit_preview_meta(unit_id: int):
    """What the preview window needs to scroll the ground under a walking unit:
    its speed (tiles per second at game speed 1.0) and its sprites' scale
    against the standard ones (2 for Enhanced Graphics' _x2)."""
    import game_sprites
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path:
        return jsonify({"speed": 0, "scale": 1})
    dat = _get_dat(dat_path)
    units = dat.civs[0].units
    if not 0 <= unit_id < len(units) or units[unit_id] is None:
        return jsonify({"speed": 0, "scale": 1})
    unit = units[unit_id]
    walk = game_sprites.unit_graphic(unit, "walk")
    # Ships sail on water (a galley's own walk graphic has no file: the scale
    # comes from its hull, or the water scrolled at half speed).
    return jsonify({"speed": round(float(unit.speed), 3),
                    "scale": game_sprites.sprite_scale(dat, dat_path, walk) if walk >= 0 else 1,
                    "water": unit.class_ in game_sprites.SHIP_CLASSES})


_WAKE_ANCHORS: dict = {}               # (dat_path, unit, civ) -> wake answer


@app.route("/api/unit-preview/<int:unit_id>/wake")
def api_unit_preview_wake(unit_id: int):
    """A ship's wake for the preview window's walk (game_sprites' "A ship's
    wake"): its size, each part's puff, and where the hull sits in the walk
    preview's frames, to drop the puffs there.  {} for any other unit."""
    import game_sprites
    from civ_appender import _original_civ
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path:
        return jsonify({})
    civ = request.args.get("civ", type=int)
    key = (dat_path, unit_id, civ)
    if key not in _WAKE_ANCHORS:
        dat = _get_dat(dat_path)
        units = (_original_civ(dat, civ) if civ is not None and 0 <= civ < len(dat.civs) else dat.civs[0]).units
        unit = units[unit_id] if 0 <= unit_id < len(units) else None
        size = game_sprites.wake_size(dat, dat_path, unit) if unit is not None else None
        effect = game_sprites.wake_effect(dat_path, size) if size else None
        anchor: list = []
        if effect and game_sprites.graphic_frames(dat, dat_path, game_sprites.unit_graphic(unit, "walk"),
                                                  anchor=anchor, from_key=True) is None:
            effect = None
        _WAKE_ANCHORS[key] = {"size": size, "anchor": anchor, **effect} if effect else {}
    return jsonify(_WAKE_ANCHORS[key])


@app.route("/api/wake/<part>")
def api_wake_strip(part: str):
    """One part of a ship's wake, facing south-west: its frames side by side
    (game_sprites.wake_strip), from the player's game.  404 without it."""
    import game_sprites
    if part not in game_sprites.WAKE_PARTS:
        return ("", 404)
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path:
        return ("", 404)
    cached = _preview_path(dat_path, 0, f"wake-{part}")
    if not cached.exists():
        data = game_sprites.wake_strip(dat_path, part)
        if data is None:
            return ("", 404)
        cached.parent.mkdir(parents=True, exist_ok=True)
        tmp = cached.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_bytes(data)
        tmp.replace(cached)
    return send_file(cached, mimetype="image/webp", max_age=0)


@app.route("/api/unit-preview/<int:unit_id>/<kind>")
def api_unit_preview(unit_id: int, kind: str):
    """A unit as it looks in the game, facing south-west in Player 1 Blue:
    `still`, or an animated `idle` / `walk` / `attack` at Normal speed.
    Rendered from the player's own sprites (game_sprites) and cached; 404 when
    the game or the sprite isn't found."""
    import game_sprites
    if kind != "still" and kind not in game_sprites.ANIMATIONS:
        return ("", 404)
    _art_delay()
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path:
        return ("", 404)
    path = _render_preview(dat_path, unit_id, kind, request.args.get("civ", type=int))
    if path is None:
        return ("", 404)
    return send_file(path, mimetype="image/webp", max_age=0)


def _warm_previews(dat_path: str) -> None:
    """Render every hero's and unique unit's still in the background, so the
    pickers show them at once (the user's idea, 2026-10-22).  ~6 s for all."""
    import added_lines
    import game_sprites
    import heroes
    from civ_appender import _string_table
    try:
        dat = _get_dat(dat_path)
        names, chron = _string_table(), added_lines.chronicles_strings()
        ids = {h["id"] for h in heroes.hero_catalog(
            dat, _unit_stats_block, lambda u: names.get(u.language_dll_name) or chron.get(u.language_dll_name))}
        ids |= set(_uu_preview_units(dat).values())
        for uid in sorted(ids):
            _render_preview(dat_path, uid, "still")
        # The identity scene, every option of every slot (the pickers show them all).
        from civ_appender import MONK_SKIN_OPTIONS, MONASTERY_SKIN_OPTIONS, _WOODEN_FORT
        scene = [("architecture", v) for v in sorted({c.icon_set for c in dat.civs[1:]})]
        scene += [("monastery_skin_building", o["value"]) for o in MONASTERY_SKIN_OPTIONS]
        scene += [(s, i - 1) for i in range(1, len(dat.civs)) for s in ("wonder", "castle")]
        scene += [("monk_skin", o["value"]) for o in MONK_SKIN_OPTIONS]
        from civ_appender import UNIT_SKIN_AXES, skin_axis_options
        scene += [(a, o["value"]) for a in UNIT_SKIN_AXES for o in skin_axis_options(dat, a)]   # #157
        scene += [("starting_scout", o["value"]) for o in _SCOUT_OPTIONS]
        scene += [("building", _WOODEN_FORT)]                         # card 460's Castle
        scene += [("waypoint_flag", i) for i in range(1, len(dat.civs))]   # by DAT civ index
        # Moving buildings last: the Tupi waterfall alone takes about a minute.
        scene.sort(key=lambda sv: game_sprites.scene_animated(dat, *sv))
        for slot, value in scene:
            _render_scene_art(dat_path, slot, value, wait=True)
    except Exception as exc:                                      # noqa: BLE001
        print(f"[previews] {exc}", flush=True)


def _uu_preview_units(dat) -> dict[int, int]:
    """km_idx -> the game unit a unique unit looks like: a vanilla UU's own
    unit (from its make-avail tech), a preset's base unit."""
    import civ_appender as ca
    import km_custom_uu as kcu
    out: dict[int, int] = {i: p["base_unit_id"] for i, p in kcu.PRESETS.items()}
    for i, (make_avail, _elite) in ca._KM_UU_TECHS.items():
        if 0 <= make_avail < len(dat.techs) and dat.techs[make_avail].effect_id >= 0:
            for c in dat.effects[dat.techs[make_avail].effect_id].effect_commands:
                if c.type in (2, 3) and c.a >= 0:
                    out[i] = int(c.a)
                    break
    return out


@app.route("/api/builder/ut/costs")
def api_builder_ut_costs():
    """Return vanilla tech research costs (from DAT) for all UT catalog entries."""
    from civ_appender import _KM_CASTLE_UT_TECHS, _KM_IMP_UT_TECHS, _UT_BUILT
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path or not Path(dat_path).exists():
        return jsonify({"castle": {}, "imperial": {}})

    if dat_path not in _DAT_COSTS_CACHE:
        try:
            dat = _get_dat(dat_path)
            RES_MAP = {0: "food", 1: "wood", 2: "stone", 3: "gold"}

            def _tech_cost(tech_id: int) -> dict | None:
                if tech_id >= len(dat.techs):
                    return None
                t = dat.techs[tech_id]
                cost = {"food": 0, "wood": 0, "stone": 0, "gold": 0}
                for rc in t.resource_costs:
                    if rc.type in RES_MAP and rc.amount > 0:
                        cost[RES_MAP[rc.type]] = int(rc.amount)
                time_s = (t.research_locations[0].research_time
                          if t.research_locations else 60)
                return {"cost": cost, "time": int(time_s)}

            castle   = {str(k): v for k, tid in (*_KM_CASTLE_UT_TECHS.items(),
                                                  *((i, b["like"]) for (t, i), b in _UT_BUILT.items()
                                                    if t == "castle"))
                        if (v := _tech_cost(tid)) is not None}
            imperial = {str(k): v for k, tid in _KM_IMP_UT_TECHS.items()
                        if (v := _tech_cost(tid)) is not None}
            _DAT_COSTS_CACHE[dat_path] = {"castle": castle, "imperial": imperial}
        except Exception:
            return jsonify({"castle": {}, "imperial": {}})

    return jsonify(_DAT_COSTS_CACHE[dat_path])


# ── Tech tree side panel ──────────────────────────────────────────────────────

_LINES_CACHE: dict[str, dict] = {}


def _tree_lines(dat_path: str) -> dict:
    """Every unit's place in its upgrade line, from the DAT (cached per DAT):
    {"after": {uid: [later tiers]}, "before": {uid: [ancestors, latest first —
    the order the build's _flow_down picks an inherited cost in]},
    "upgrade": {uid: the researchable tech that produces it}}."""
    if dat_path in _LINES_CACHE:
        return _LINES_CACHE[dat_path]
    import civ_overrides as co
    dat = _get_dat(dat_path)
    succ = co.upgrade_successors(dat)
    pred: dict[int, list[int]] = {}
    for a, bs in succ.items():
        for b in bs:
            pred.setdefault(b, []).append(a)
    pred_sets = {k: set(v) for k, v in pred.items()}

    def walk(start, graph):
        out, todo = [], list(graph.get(start, ()))
        while todo:
            x = todo.pop(0)
            if x not in out and x != start:
                out.append(x)
                todo += sorted(graph.get(x, ()))
        return out

    memo: dict[int, int] = {}

    def depth(x, seen=()):
        if x not in memo:
            memo[x] = 1 + max((depth(p, seen + (x,)) for p in pred.get(x, ()) if p not in seen),
                              default=-1)
        return memo[x]

    upgrade: dict[int, int] = {}
    for tid, t in enumerate(dat.techs):
        if tid in co._AGE_TECHS or t.civ != -1 or not 0 <= t.effect_id < len(dat.effects):
            continue
        if not any(rl.location_id >= 0 for rl in t.research_locations):
            continue
        for c in dat.effects[t.effect_id].effect_commands:
            if c.type == 3:
                upgrade.setdefault(int(c.b), tid)
    nodes = set(succ) | set(pred)
    _LINES_CACHE[dat_path] = {
        "after": {u: walk(u, succ) for u in nodes if walk(u, succ)},
        "before": {u: sorted(walk(u, pred_sets), key=lambda x: (-depth(x), x))
                   for u in nodes if walk(u, pred_sets)},
        "upgrade": upgrade,
    }
    return _LINES_CACHE[dat_path]


@app.route("/api/builder/tree-lines")
def api_builder_tree_lines():
    """Every unit's line and upgrade tech at once, so the tree can mark a node
    edited through its line (or its upgrade's cost) before it is ever opened."""
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path or not Path(dat_path).exists():
        return jsonify({"status": "no_dat"})
    lines = _tree_lines(dat_path)
    return jsonify({"status": "ok", "before": lines["before"], "upgrade": lines["upgrade"]})

# Every armour class a bonus can aim at, for the panel's picker.  Names from the
# UGC guide's damage_calculation table, except 10 (villagers carry it, found
# for card 243) and 31, which the guide calls unused but is the
# cavalry-vs-buildings class.  3 and 4 are the unit's own pierce/melee attack.
_PANEL_CLASS_NAMES: dict[int, str] = {
    **{c: n for c, n in _ATTACK_CLASS_NAMES.items()},
    0: "wonders", 10: "villagers", 11: "all buildings", 13: "stone defenses",
    14: "predator animals", 17: "rams, trebuchets, siege towers", 22: "walls and gates",
    23: "gunpowder units", 25: "monks", 26: "castles", 35: "mamelukes",
    36: "heroes and kings", 37: "hussite wagons",
}


# Armour class names: custom_bonus.DAMAGE_CLASSES, which the "bonus damage"
# card effect offers too.
ARMOUR_CLASS_NAMES: dict[int, str] = custom_bonus.DAMAGE_CLASSES
# Never offered: the melee and pierce stats (4, 3), class 31 (on nearly every
# unit, attacked by nothing), and the buildings', walls', trees' and animals'
# own classes, which no unit should carry.
_ARMOUR_NOT_OFFERED = frozenset({3, 4, 31, 0, 11, 13, 14, 18, 21, 22, 24, 26})
_DAMAGE_CLASSES_CACHE: dict[str, list] = {}


def _damage_classes(dat_path: str) -> list[dict]:
    """[{cls, name, attackers: [{name, amount}]}]: each armour class the
    panels offer, with every trainable, non-hero unit that deals bonus damage
    to it (best first, one row per name)."""
    if dat_path in _DAMAGE_CLASSES_CACHE:
        return _DAMAGE_CLASSES_CACHE[dat_path]
    from civ_appender import _display_name
    dat = _get_dat(dat_path)
    best: dict[int, dict[str, int]] = {}
    for u in dat.civs[1].units:
        if (u is None or u.type_50 is None or u.creatable is None or u.type >= 80
                or u.creatable.hero_mode or not any(tl.unit_id >= 0 for tl in u.creatable.train_locations)):
            continue
        name = _display_name(u.language_dll_name, None)
        if not name:
            continue
        for a in u.type_50.attacks:
            if a.amount > 0 and a.class_ not in _ARMOUR_NOT_OFFERED:
                row = best.setdefault(a.class_, {})
                row[name] = max(row.get(name, 0), int(a.amount))
    out = [{"cls": c, "name": ARMOUR_CLASS_NAMES.get(c, f"Class {c}"),
            "attackers": [{"name": n, "amount": a} for n, a in sorted(row.items(), key=lambda kv: (-kv[1], kv[0]))]}
           for c, row in sorted(best.items()) if c in ARMOUR_CLASS_NAMES]
    _DAMAGE_CLASSES_CACHE[dat_path] = out
    return out


@app.route("/api/builder/damage-classes")
def api_builder_damage_classes():
    """The armour classes a unit's "Advanced: armour classes" section offers,
    with who deals bonus damage to each (_damage_classes)."""
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path or not Path(dat_path).exists():
        return jsonify({"status": "no_dat"})
    return jsonify({"status": "ok", "classes": _damage_classes(dat_path)})


_ADD_OPTIONS_CACHE: dict[str, dict] = {}


def _says_error(view):
    """A crash answers {status: "error", error} so the page can show why (the
    unit picker, reported stuck on "Loading units…" 2026-12-29)."""
    @functools.wraps(view)
    def wrapped(*a, **k):
        try:
            return view(*a, **k)
        except Exception as e:
            import traceback
            traceback.print_exc()
            return jsonify({"status": "error", "error": f"{type(e).__name__}: {e}"}), 500
    return wrapped


@app.route("/api/builder/add-unit-options")
@_says_error
def api_builder_add_unit_options():
    """What the tree page's "+ Add Unit" offers: every unit some building
    trains (a line's base, read from the Britons template like node-info), with
    the ones this building trains first, and the AI's unit lines (roles) from
    the player's unitlines.json.  ?building=N."""
    import added_lines
    from civ_appender import _display_name
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path or not Path(dat_path).exists():
        return jsonify({"status": "no_dat"})
    try:
        building = int(request.args.get("building", ""))
    except ValueError:
        return jsonify({"status": "error", "error": "bad building"}), 400
    if dat_path not in _ADD_OPTIONS_CACHE:
        dat = _get_dat(dat_path)
        bases, seen = [], set()
        for uid, u in enumerate(dat.civs[1].units):
            # Units only: Villagers "train" buildings (type 80) too.
            if u is None or u.creatable is None or u.type >= 80:
                continue
            at = sorted({tl.unit_id for tl in u.creatable.train_locations if tl.unit_id >= 0})
            name = _display_name(u.language_dll_name, None) if at else None
            if not name or (name, u.icon_id) in seen:
                continue
            seen.add((name, u.icon_id))
            bases.append({"id": uid, "name": name, "icon": u.icon_id, "at": at, "cls": u.class_})
        bases.sort(key=lambda b: b["name"].lower())
        roles = sorted(({"id": int(l["LineID"]), "name": l.get("Name") or str(l["LineID"]),
                         "units": list(l.get("IDChain") or [])}
                        for l in added_lines.game_unit_lines(dat_path) if "LineID" in l),
                       key=lambda r: r["name"].lower())
        _ADD_OPTIONS_CACHE[dat_path] = {"bases": bases, "roles": roles}
    opts = _ADD_OPTIONS_CACHE[dat_path]
    here = [b for b in opts["bases"] if building in b["at"]]
    rest = [b for b in opts["bases"] if building not in b["at"]]
    return jsonify({"status": "ok", "here": here, "other": rest, "roles": opts["roles"]})


_UNIT_CATALOG_CACHE: dict[str, list] = {}


@app.route("/api/builder/retire-cards", methods=["POST"])
def api_builder_retire_cards():
    """Move a draft's retired unit cards to their homes (retired_cards): the
    wizard calls this when it loads a draft that carries one.  Returns the
    draft, converted, and one note per card moved."""
    from retired_cards import retire_cards
    body = request.get_json(silent=True) or {}
    draft = body.get("draft")
    if not isinstance(draft, dict):
        return jsonify({"error": "no draft"}), 400
    dat_path = _resolve_dat_path(body.get("dat_path"))
    dat = _get_dat(dat_path) if dat_path and Path(dat_path).exists() else None
    notes = retire_cards(draft, dat)
    return jsonify({"draft": draft, "notes": notes})


@app.route("/api/builder/unit-catalog")
@_says_error
def api_builder_unit_catalog():
    """The tree page's unit picker: every military unit in the player's game
    (added_lines.unit_catalog), grouped, with the stats its cards show.
    ?look_for=<unit id> keeps only the looks that unit may wear
    (civ_appender.appearance_ok), for the Appearance picker;
    ?suggest_for=<unit id> instead returns the upgrades suggested after that
    unit (added_lines.suggested_upgrades)."""
    import added_lines
    from civ_appender import _string_table, appearance_ok
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path or not Path(dat_path).exists():
        return jsonify({"status": "no_dat", "units": []})
    dat = _get_dat(dat_path)
    if dat_path not in _UNIT_CATALOG_CACHE:
        names, chron = _string_table(), added_lines.chronicles_strings()
        res = {0: "food", 1: "wood", 2: "stone", 3: "gold"}
        art = Path(app.static_folder) / "aoe2techtree" / "img" / "Unit"
        rows = added_lines.unit_catalog(
            dat, dat_path, lambda u: names.get(u.language_dll_name) or chron.get(u.language_dll_name))
        for r in rows:
            u = dat.civs[0].units[r["id"]]
            s = _unit_stats_block(u)
            r.update({
                "art": (art / f"{r['icon']}.png").exists(),
                "hp": int(s["hp"]), "attack": int(s["attack"] or 0),
                "ma": int(s["melee_armor"] or 0), "pa": int(s["pierce_armor"] or 0),
                "range": s["range"] or 0,
                "cost": {res[rc.type]: int(rc.amount) for rc in u.creatable.resource_costs
                         if rc.type in res and rc.amount > 0},
            })
        _UNIT_CATALOG_CACHE[dat_path] = rows
    rows = _UNIT_CATALOG_CACHE[dat_path]
    suggest_for = request.args.get("suggest_for")
    if suggest_for not in (None, ""):
        # The "+" under a vanilla unit: the upgrades past it worth offering first.
        try:
            frm = int(suggest_for)
        except ValueError:
            return jsonify({"status": "error", "units": []}), 400
        # &tier=1: for a tier of an added line, which has no tree node to leave
        # the game's own upgrades (Long Swordsman) to.
        return jsonify({"status": "ok", "suggested": added_lines.suggested_upgrades(
            dat, frm, rows, tier=request.args.get("tier") == "1")})
    real_for = request.args.get("real_for")
    if real_for not in (None, ""):
        # The "+" at a building: the game's own units it can add as themselves.
        try:
            bld = None if real_for == "all" else int(real_for)
        except ValueError:
            return jsonify({"status": "error", "units": []}), 400
        return jsonify({"status": "ok", "real": added_lines.real_units(dat, bld, rows),
                        "replacements": added_lines.real_replacements(dat, rows)})
    look_for = request.args.get("look_for")
    if look_for not in (None, ""):
        try:
            target = dat.civs[0].units[int(look_for)]
        except (ValueError, IndexError):
            return jsonify({"status": "error", "units": []}), 400
        # A Chronicles version is judged as that civ's unit (#159: the
        # Gastraphetoros, the Athenians' Hand Cannoneer, fits any foot archer
        # and the Hand Cannoneer itself); the picker saves it as appearance_civ.
        from civ_appender import look_units
        rows = [r for r in rows if (lu := look_units(dat, r.get("skin"))) is not None
                and appearance_ok(lu[r["id"]], target)]
    return jsonify({"status": "ok", "units": rows})


@app.route("/api/builder/added-line-info")
def api_builder_added_line_info():
    """A line's defaults for the side panel: the AI role its base implies and,
    per age, the upgrade cost and time the build will use unless edited (copied
    from the role's vanilla upgrade at that age, else the Militia line's).
    ?base=N[&role=LineID]."""
    import added_lines
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path or not Path(dat_path).exists():
        return jsonify({"status": "no_dat"})
    try:
        base = int(request.args.get("base", ""))
        role = int(request.args["role"]) if request.args.get("role") not in (None, "") else None
        frm = int(request.args["from"]) if request.args.get("from") not in (None, "") else None
    except ValueError:
        return jsonify({"status": "error", "error": "bad id"}), 400
    dat = _get_dat(dat_path)
    lines = added_lines.game_unit_lines(dat_path)
    # An extension plays the role of the unit it upgrades from.
    default = added_lines.default_role(lines, frm if frm is not None else base)
    from civ_appender import _display_name
    rides = added_lines.role_upgrades_by_age(
        dat, added_lines.role_chain(lines, role if role is not None else default), after=frm)
    names = {0: "food", 1: "wood", 2: "stone", 3: "gold"}

    def one(tid):
        t = dat.techs[tid]
        cost = {names[rc.type]: int(rc.amount) for rc in t.resource_costs if rc.type in names and rc.amount > 0}
        time = next((rl.research_time for rl in t.research_locations if rl.location_id >= 0), 40)
        return {"cost": cost, "time": time, "from": tid,
                "from_name": _display_name(t.language_dll_name, t.name) or t.name}

    upgrades, seq = {}, {}
    for age in (1, 2, 3, 4):
        if rides.get(age):
            seq[age] = [one(t) for t in rides[age]]
            upgrades[age] = seq[age][0]
        elif age in added_lines._DEFAULT_UPGRADE:
            c, time = added_lines._DEFAULT_UPGRADE[age]
            upgrades[age] = {"cost": {names[r]: a for r, a in c.items()}, "time": time, "from": None}
            seq[age] = [upgrades[age]]
    # upgrades_seq[age][i]: the default for the i-th tier of a line in that age
    # (added_lines.apply_added_lines picks the same).
    return jsonify({"status": "ok", "default_role": default, "upgrades": upgrades, "upgrades_seq": seq})


@app.route("/api/builder/node-info")
def api_builder_node_info():
    """The base values the tech tree's side panel shows and edits for one node.

    Read from the Britons, the template every custom civ clones, so they are
    exactly what an edit replaces.  ?kind=unit|building|tech&id=N."""
    import civ_overrides as co
    from civ_appender import APPEARANCE_KINDS, _display_name, unit_skins
    dat_path = _resolve_dat_path(request.args.get("dat_path"))
    if not dat_path or not Path(dat_path).exists():
        return jsonify({"status": "no_dat"})
    kind = request.args.get("kind", "unit")
    try:
        nid = int(request.args.get("id", ""))
    except ValueError:
        return jsonify({"status": "error", "error": "bad id"}), 400
    dat = _get_dat(dat_path)
    res_names = {v: k for k, v in co._RES.items()}

    def cost_of(slots) -> dict:
        c = {r: 0 for r in co._RES}
        for rc in slots:
            if rc.type in res_names and rc.amount > 0:
                c[res_names[rc.type]] = int(rc.amount)
        return c

    if kind == "tech":
        if not 0 <= nid < len(dat.techs):
            return jsonify({"status": "error", "error": "unknown tech"}), 404
        t = dat.techs[nid]
        return jsonify({"status": "ok", "kind": "tech", "id": nid,
                        "name": _display_name(t.language_dll_name, t.name) or t.name,
                        "icon": _tech_icon(nid, None, dat),
                        "cost": cost_of(t.resource_costs), "time": co._tech_time(t),
                        "age_move": _age_move_info(dat, nid)})

    units = dat.civs[1].units
    # #202: a unique unit's tier (?uu=<km_idx>&tier=0|1), read as the mod builds
    # it, for the tree's own unit pane.
    uu_km = request.args.get("uu")
    uu_unit = None
    if uu_km not in (None, ""):
        try:
            bu, eu, ids = _uu_units(dat, int(uu_km))
        except (ValueError, KeyError, IndexError):
            bu = None
        elite = request.args.get("tier") == "1"
        uu_unit = (eu if elite else bu) if bu is not None else None
        if uu_unit is None:
            return jsonify({"status": "error", "error": "unknown unit"}), 404
        nid = ids[1] if elite else ids[0]
    if not (0 <= nid < len(units)) or units[nid] is None:
        return jsonify({"status": "error", "error": "unknown unit"}), 404
    # A wall a building upgrade readies shows as the build leaves it (the
    # City Wall's 4800 HP, not the unused unit's own).
    u = uu_unit or co.upgraded_wall(dat, 1, nid) or units[nid]
    lines = _tree_lines(dat_path)
    # The upgrade that produces this unit (Cavalier for the Cavalier node).
    upgrade = None
    if nid in lines["upgrade"] and uu_unit is None:
        tid = lines["upgrade"][nid]
        t = dat.techs[tid]
        upgrade = {"id": tid, "name": _display_name(t.language_dll_name, t.name) or t.name,
                   "cost": cost_of(t.resource_costs), "time": co._tech_time(t)}

    stats = co.read_unit_stats(u, dat.graphics, units)
    slots = u.creatable.resource_costs if u.creatable else ()
    spendable = sum(1 for rc in slots if rc.type in co._SPENDABLE or rc.type == -1)
    bonus = []
    if u.type_50 is not None:
        bonus = [{"cls": a.class_, "amount": int(a.amount),
                  "name": _PANEL_CLASS_NAMES.get(a.class_)}
                 for a in u.type_50.attacks if a.class_ not in (3, 4) and a.amount > 0]
    trains = [tl.train_time for tl in u.creatable.train_locations] if u.creatable else []
    forms = co.unit_forms(dat, units, nid)
    # #155: the form it switches into (the Ratha's melee mode), and how it fights.
    sw = co.switch_partner(units, nid) if kind == "unit" else None
    switch = None
    if sw is not None:
        su, ss = units[sw], co.read_unit_stats(units[sw], dat.graphics)
        switch = {"id": sw, "name": _display_name(su.language_dll_name, su.name) or su.name,
                  "fights": co._fights(su), "attack": int(ss.get("attack") or 0),
                  "range": round(ss.get("range") or 0, 2), "min_range": round(ss.get("min_range") or 0, 2),
                  "reload": round(ss.get("reload") or 0, 3), "attack_delay": ss.get("attack_delay"),
                  "attack_delay_max": co.attack_delay_max(su, dat.graphics)}
    out = {
        "status": "ok", "kind": kind, "id": nid,
        "name": _display_name(u.language_dll_name, u.name) or u.name,
        "icon": (_building_icon if kind == "building" else _unit_icon)(nid, dat),
        "hp": int(stats["hp"]), "speed": round(stats["speed"], 3), "los": round(stats["los"], 2),
        "attack": int(stats.get("attack") or 0), "melee": int(stats.get("melee") or 0),
        "pierce": int(stats.get("pierce") or 0),
        "range": round(stats.get("range") or 0, 2), "reload": round(stats.get("reload") or 0, 3),
        "min_range": round(stats.get("min_range") or 0, 2), "reflect": stats.get("reflect") or 0,
        # #189 / #181: a ranged unit's chance to hit and its shot's speed.
        "accuracy": stats.get("accuracy"), "proj_speed": stats.get("proj_speed"),
        "injured_bonus": stats.get("injured_bonus"),                       # #193
        "builds": co.own_building(u),                                      # #194: the Serjeant's Donjon
        "can_build": co.can_build(u) if kind == "unit" else False,        # any other soldier (2.8.0)
        # #148: seconds before the shot (game speed 1.0), and the most its
        # attack animation allows.
        "attack_delay": stats.get("attack_delay"),
        "attack_delay_max": co.attack_delay_max(u, dat.graphics),
        # #139: conversion (seconds a Monk needs first; 32767 = can't be).
        "convert_resist": (stats.get("convert_resist") or 0) if (stats.get("convert_resist") or 0) < 32767 else 0,
        "no_convert": (stats.get("convert_resist") or 0) >= 32767,
        "monk": u.class_ == 18,
        # "Also needs" (#144): whether a tech can be added to what gives it.
        "needs": co.needs_plan(dat, 1, nid) if kind != "tech" else None,
        # Its own charge (#137): an attack charge (type 1, the Coustillier's),
        # a dodge (5 melee: Iron Pagoda; 4 projectiles: Shrivamsha), or another
        # the panel doesn't offer (the Fire Archer's charged volley, 6).
        "charge": (None if u.creatable is None or not u.creatable.charge_type else {
            "kind": {1: "attack", 5: "melee", 4: "ranged"}.get(u.creatable.charge_type, "other"),
            "pool": round(u.creatable.max_charge, 2), "rate": round(u.creatable.recharge_rate, 4),
            "secs": round(1 / u.creatable.recharge_rate, 1) if u.creatable.recharge_rate > 0 else None}),
        # A Monk tier's look (#139): the identity step's Monk skins this game has.
        "monk_skins": ([{"value": o["value"], "label": o["label"]}
                        for o in __import__("civ_appender").MONK_SKIN_OPTIONS
                        if __import__("civ_appender").monk_skin_units(dat, o["value"]) is not None]
                       if co.relic_partner(units, nid) is not None else None),
        # Resources villagers already drop here in the game (#165), by the
        # gatherers' drop-off lists; None for a unit.
        "drop_off": ([r for r, jobs in __import__("civ_schema").DROP_OFF_JOBS.items()
                      if any(nid in (units[j].bird.drop_sites if units[j] is not None and units[j].bird else ())
                             for job in jobs for j in __import__("custom_bonus").JOBS[job]["units"])]
                     if u.type == 80 else None),
        # The game's own upgrades a "+" under this building offers (#141: Revetments).
        "building_upgrades": [{"id": k, **{f: v[f] for f in ("from", "to", "name", "tech", "age", "cost", "time", "summary")},
                               "after": v.get("after"), "game": "template" in v,
                               "where": {109: "Town Center", 209: "University"}.get(v["at"], "Town Center")}
                              for k, v in __import__("added_lines").BUILDING_UPGRADES.items() if v["from"] == nid],
        # None: it houses others (a House, a Castle), or has no room to hold one.
        "pop": stats.get("pop"),
        "fights": co._fights(u), "moves": bool(u.speed),
        "train": int(trains[0]) if trains else 0,
        "cost": cost_of(slots), "cost_slots": spendable,
        "bonus": bonus,
        "armours": ({str(a.class_): int(a.amount) for a in u.type_50.armours}
                    if u.type_50 is not None else {}),
        "bonus_classes": [{"cls": c, "name": n} for c, n in sorted(_PANEL_CLASS_NAMES.items(),
                                                                   key=lambda kv: kv[1])],
        # Ancestors latest first (Paladin: Cavalier, then Knight), the order the
        # build's _flow_down picks an inherited cost in.
        "line_after": lines["after"].get(nid, []),
        "line_before": lines["before"].get(nid, []),
        "forms": len(forms),
        "switch": switch,
        "upgrade": upgrade,
        "desc": _unit_desc(dat, nid),
        # A building too (#122): the Cumans' Feudal Siege Workshop, for anyone.
        # A regional one (Feitoria) is its civ's tech here; the build moves the
        # civ's own copy of it.
        "age_move": _age_move_info(dat, co.enabling_tech(dat, 1, nid)
                                   if co.enabling_tech(dat, 1, nid) is not None
                                   else co.enabling_tech(dat, None, nid)),
        # ...or later: "Also needs" with the age's tech (civ_overrides.add_unit_need).
        "age_later": co.needs_plan(dat, 1, nid)["ok"],
        "game_age": co.unit_age(dat, 1, nid),
        # Other civs' versions of it, for the Look row (Palintonon for the Trebuchet).
        "skins": unit_skins(dat, nid) if kind == "unit" else [],
        # Whether it may wear another unit's look (civ_appender.appearance_ok's kinds).
        "looks": kind == "unit" and u.class_ in APPEARANCE_KINDS,
    }
    if uu_unit is not None:
        # Its place is the Castle's, its line is its own two tiers (the pane
        # links them), and its upgrade is the Elite's (the catalog's price).
        entry = next((e for e in _uu_catalog_entries() if e["km_idx"] == int(uu_km)), None)
        up = (entry or {}).get("elite_upgrade") if request.args.get("tier") == "1" else None
        out.update(line_after=[], line_before=[], needs=None, age_move=None, age_later=False,
                   game_age=3 if request.args.get("tier") != "1" else 4, building_upgrades=[], skins=[],
                   upgrade=({"name": "", "cost": {r: int((up.get("cost") or {}).get(r) or 0) for r in co._RES},
                             "time": int(up.get("time") or 0)} if up else None),
                   desc=(entry or {}).get("description") or out.get("desc"))
        castle = [tl.train_time for tl in (u.creatable.train_locations if u.creatable else ()) if tl.unit_id == 82]
        if castle:                                   # the build trains it there (the Huskarl's Barracks aside)
            out["train"] = int(castle[0])
    return jsonify(out)


def _age_move_info(dat, tid) -> dict | None:
    """Whether the panel's "Available from" can move this node earlier
    (civ_overrides.age_move_plan): {ok, age, why}."""
    import civ_overrides as co
    if tid is None:
        return None
    plan = co.age_move_plan(dat, tid)
    return {"ok": plan["ok"], "age": plan["age"], "why": plan["why"]}


def _unit_desc(dat, uid: int) -> str:
    """The second line of the unit's Castle tooltip (+21000), its description,
    as plain text: "Strong vs. cavalry." for the Spearman.  Read through
    Gaia's copy, which a build never renames."""
    import re as _re
    from civ_appender import _string_table
    try:
        sid = dat.civs[0].units[uid].language_dll_name
    except (IndexError, TypeError, AttributeError):
        return ""
    lines = (_string_table().get(sid + 21000) or "").split("\\n")
    if len(lines) < 2 or lines[1].startswith("<GREY>"):
        return ""
    return _re.sub(r"<[^>]*>", "", lines[1]).strip()


# Parsed in the background on first use: the preview must never block on the
# ~16s DAT load (2.2.0 hung on exactly that), so a cold call says "loading".
_DAT_LOADING: set[str] = set()


def _unit_icon(uids, dat=None) -> str:
    """Best available portrait for a unit line, first id first.

    The tech-tree art (static/aoe2techtree/img/Unit, from our aoe2techtree
    fork) is keyed by PICTURE INDEX — the unit's icon_id — and is current
    through the newest DLC.  img/Units/<unit id>.jpg is an older set kept as a
    fallback, then the game icons in uniticons/.  Every member of the line is
    tried, since a base can lack art of its own.
    """
    uids = [uids] if isinstance(uids, int) else list(uids)
    static = Path(app.static_folder)
    units = dat.civs[1].units if dat is not None else []
    for uid in uids:
        unit = units[uid] if uid < len(units) else None
        if unit is not None and unit.icon_id >= 0:
            rel = f"aoe2techtree/img/Unit/{unit.icon_id}.png"
            if (static / rel).exists():
                return url_for("static", filename=rel)
    for uid in uids:
        rel = f"aoe2techtree/img/Units/{uid}.jpg"
        if (static / rel).exists():
            return url_for("static", filename=rel)
    icons_dir = Path(__file__).parent / "uniticons"
    for uid in uids:
        unit = units[uid] if uid < len(units) else None
        if unit is not None and unit.icon_id >= 0:
            name = f"{unit.icon_id:03d}_50730.png"
            if (icons_dir / name).exists():
                return f"/resources/uniticons/{name}"
    return url_for("static", filename="aoe2techtree/img/missing.png")


def _building_icon(uids, dat=None) -> str:
    """Best available art for a building.  A building's icon_id indexes the
    BUILDING icon sheet, so _unit_icon would show whatever unit shares the
    number; aoe2techtree keeps building art in img/Building/<picture index>
    (equal to icon_id for every building checked), img/Buildings/<id> as a
    fallback."""
    uids = [uids] if isinstance(uids, int) else list(uids)
    static = Path(app.static_folder)
    units = dat.civs[1].units if dat is not None else []
    for uid in uids:
        unit = units[uid] if uid < len(units) else None
        if unit is not None and unit.icon_id >= 0:
            rel = f"aoe2techtree/img/Building/{unit.icon_id}.png"
            if (static / rel).exists():
                return url_for("static", filename=rel)
    for uid in uids:
        for ext in ("png", "jpg"):
            rel = f"aoe2techtree/img/Buildings/{uid}.{ext}"
            if (static / rel).exists():
                return url_for("static", filename=rel)
    return url_for("static", filename="aoe2techtree/img/missing.png")


def _tech_icon(tid: int, upgrades_to: int | None, dat=None) -> str:
    """An upgrade shows the unit it produces; anything else its own tech icon."""
    if upgrades_to is not None:
        return _unit_icon(upgrades_to, dat)
    if dat is not None and 0 <= tid < len(dat.techs) and dat.techs[tid].icon_id >= 0:
        rel = f"aoe2techtree/img/Tech/{dat.techs[tid].icon_id}.png"
        if (Path(app.static_folder) / rel).exists():
            return url_for("static", filename=rel)
    return url_for("static", filename="aoe2techtree/img/missing.png")


@app.route("/api/builder/button-layout", methods=["POST"])
def api_builder_button_layout():
    """Where each clashing unit line lands, for the wizard's final screen.

    Runs the same planner the build uses (civ_appender.button_layout_preview),
    so the grid the player sees is the one that gets built.  Returns
    {"status": "loading"} until the DAT is parsed; the page retries.
    """
    draft = request.get_json(silent=True) or {}
    dat_path = _resolve_dat_path(draft.get("dat_path"))
    if not dat_path:
        return jsonify({"status": "no_dat", "buildings": []})
    if dat_path not in _DAT_OBJ_CACHE:
        if dat_path not in _DAT_LOADING:
            _DAT_LOADING.add(dat_path)

            def _warm():
                try:
                    _get_dat(dat_path)
                finally:
                    _DAT_LOADING.discard(dat_path)
            threading.Thread(target=_warm, daemon=True).start()
        return jsonify({"status": "loading", "buildings": []})

    from wizard_build import _draft_to_civ_def
    from build_civ import _tree_sets
    civ_def = _draft_to_civ_def(draft)
    dat = _get_dat(dat_path)
    buildings = button_layout_preview(dat, civ_def, _tree_sets(civ_def)[2])
    for b in buildings:
        for line in (l for c in b["conflicts"] for l in c["lines"]):
            line["icon"] = _unit_icon([line["base"], *line["units"]], dat)
        for page in b["pages"]:
            for cell in page:
                for item in cell.get("items", []):
                    item["icon"] = (_unit_icon([item["id"], *item.get("units", [])], dat)
                                    if item["kind"] == "unit"
                                    else _tech_icon(item["id"], item.get("upgrades_to"), dat))
    return jsonify({"status": "ok", "buildings": buildings})


# Train buildings in tech-tree order; anything else falls in after them.
_FU_GROUP_ORDER = (109, 12, 87, 101, 49, 82, 104, 45)
# Enabled for every civ but not a choice: the Rice Farm is the Farm's variant
# for maps with lots of shallow water.
_FU_HIDDEN = {1187}


@app.route("/api/builder/fu-stats", methods=["POST"])
def api_builder_fu_stats():
    """Fully-upgraded stats for every unit line of the draft (review step).

    Builds the civ into a fresh copy of the DAT through the same
    apply_civ_with_overrides the mod build uses, then simulates a post-Imperial
    start (fu_stats).  On demand only: it costs a build, a few seconds."""
    import traceback
    draft = request.get_json(silent=True) or {}
    dat_path = _resolve_dat_path(draft.get("dat_path"))
    if not dat_path:
        return jsonify({"status": "no_dat"})
    try:
        return jsonify({"status": "ok", **_fu_stats_preview(draft, dat_path)})
    except Exception as e:                                   # noqa: BLE001
        traceback.print_exc()
        return jsonify({"status": "error", "error": str(e)}), 500


def _tech_labeler(dat, draft: dict, civ_def: dict, result: dict):
    """(tech_label, card_techs) for a built civ.  A change's source in the
    player's words: card text for a civ bonus, the UT's name, else the game's
    name for the tech.  card_techs: the techs that carry the civ's bonus cards."""
    from build_all import _ut_name, _ut_source
    from civ_appender import _display_name
    br = result.get("bonus_results") or {}
    labels: dict[int, str] = {int(tid): bonus_name(int(bid))
                              for tid, bid in (br.get("tech_cards") or {}).items()}
    labels.update({int(k): v for k, v in (br.get("custom_labels") or {}).items()})
    cards = set(labels)
    for key, group, tid in (("castle_ut", 2, result.get("castle_ut_tech_id")),
                            ("imperial_ut", 3, result.get("imp_ut_tech_id"))):
        if tid is not None:
            own = ((draft.get(key) or {}).get("name") or "").strip()
            labels[tid] = own or _ut_name(*_ut_source(civ_def, group)).split(" (")[0]

    def tech_label(tid: int) -> str:
        if tid in labels:
            return labels[tid]
        t = dat.techs[tid]
        name = _display_name(t.language_dll_name, t.name) or t.name
        return name.removeprefix("C-Bonus, ")
    return tech_label, cards


# The tree's side panel shows each stat "with cards" and "fully upgraded".  A
# build costs ~15 s, so it runs once per set of cards: with every tech and
# building in the editor switched on, each step tagged with the tree tech it
# comes from (`node`), and the panel drops the steps of techs the live tree has
# off.  Toggling a node, or typing an edit, never rebuilds.
_TREE_STEPS: dict = {"want": None, "built": collections.OrderedDict()}   # key -> data, newest last
_TREE_STEPS_KEEP = 4
_TREE_STEPS_LOCK = threading.Lock()
_STEP_FIELDS = {0: "hp", 1: "los", 5: "speed", 10: "reload", 12: "range", 101: "train"}
_STEP_INT = {"hp", "train"}
_COST_RES = {103: "food", 104: "wood", 105: "gold", 106: "stone"}


def _tree_steps_split(draft: dict) -> tuple[dict, dict]:
    """(basis, tree) for a wizard draft, which is always in the builder's shape.

    The basis is what the steps are built from and keyed on: the tree left out
    (every editor tech and building is switched on instead), and so are the
    edits and the Unlock cards the tree derives from its units — they make a
    unit available rather than change a stat, and keeping them would rebuild on
    every such click."""
    from civ_appender import _UNLOCK_UNIT_BONUSES
    basis = {k: v for k, v in draft.items() if k not in ("unit_edits", "tech_edits", "tree", "added_lines")}
    basis["bonuses"] = [b for b in draft.get("bonuses") or []
                        if not (isinstance(b, dict) and b.get("id") in _UNLOCK_UNIT_BONUSES)]
    return basis, draft.get("tree") or {}


def _tree_steps_build(basis: dict, tree: dict, dat_path: str, exact: bool = False) -> dict:
    """`exact` builds `tree` as it is (the tests compare against it)."""
    import fu_stats
    from build_civ import _find_civ_slot
    from civ_appender import _editor_nodes, _original_civ
    from civ_overrides import _dominant_attack
    from wizard_build import _draft_to_civ_def

    nodes = _editor_nodes()
    extra = {"buildings": set(), "techs": set()} if exact else nodes
    draft = dict(basis, tree={
        "units": list(tree.get("units") or []),
        "buildings": sorted(set(tree.get("buildings") or []) | extra["buildings"]),
        "techs": sorted(set(tree.get("techs") or []) | extra["techs"]),
    })
    civ_def = _draft_to_civ_def(draft)
    dat = load_dat(dat_path)
    slot = _find_civ_slot(dat, "Goths")
    with contextlib.redirect_stdout(io.StringIO()):
        result, _ = apply_civ_with_overrides(dat, civ_def, slot, draft)
    sim = fu_stats.Simulation(dat, slot)
    tech_label, cards = _tech_labeler(dat, draft, civ_def, result)
    game = _original_civ(dat, 1).units

    def main_cls(uid):
        u = game[uid] if 0 <= uid < len(game) else None
        if u is None or u.type_50 is None:
            return None
        dom = _dominant_attack(u)
        return dom.class_ if dom is not None else None

    steps: dict[int, list] = {}
    for uid, log in sim.log.items():
        out, mc = [], main_cls(uid)
        for c in log:
            if c.get("unmodelled") or c["op"] not in ("set", "add", "multiply"):
                continue
            attr, d = c["attr"], float(c["d"])
            r = None
            if attr in (8, 9):
                key = ({4: "melee", 3: "pierce"}.get(c["cls"]) if attr == 8
                       else "attack" if c["cls"] == mc else f"bonus:{c['cls']}")
                if key is None:
                    continue
                val = abs(int(d)) & 0xFF
                v = val / 100 if c["op"] == "multiply" else (-val if c["op"] == "add" and d < 0 else val)
                r = "round" if c["op"] == "multiply" else None
            elif attr in _STEP_FIELDS:
                key, v = _STEP_FIELDS[attr], d
                r = "trunc" if key in _STEP_INT else None
            elif attr in _COST_RES:
                key, v, r = f"cost:{_COST_RES[attr]}", d, "trunc"
            elif attr == 13:
                key, v = "work_rate", d
            else:
                continue
            tid = c["tech"]
            out.append({"key": key, "op": c["op"], "v": v, "r": r,
                        "source": c["source"] if tid is None else tech_label(tid),
                        "card": tid is None or tid in cards,
                        "node": tid if tid in nodes["techs"] else None})
        if out:
            steps[uid] = out
    rates, train_at = {}, {}
    needs = _tree_node_needs(dat, slot, nodes)
    for u in dat.civs[slot].units:
        if u is None:
            continue
        if u.bird is not None and u.bird.work_rate:
            rates[u.id] = u.bird.work_rate
        if u.creatable is not None:
            b = next((t.unit_id for t in u.creatable.train_locations if t.unit_id >= 0), None)
            if b is not None:
                train_at[u.id] = b
    return {"steps": steps, "rates": rates, "train_at": train_at, "needs": needs}


def _tree_node_needs(dat, slot: int, nodes: dict) -> dict:
    """{"t<id>" / "u<id>": [tree techs it needs]} for every editor node.

    The build keeps an unticked tech when a ticked node needs it (the Hand
    Cannoneer keeps Chemistry; civ_appender Step 3b'), so the panel counts a
    tech while it is ticked OR some ticked node needs it.  A unit or building
    needs what the techs producing it need.  Prerequisites the civ disables and
    the player can't tick (Chronicles' shadow techs) are not followed, and a
    tech that needs only k of its n listed prerequisites follows just the ones
    not already met by something always on (Gillnets: Castle Age + 912 + 906,
    two of three, where 912 itself needs 906)."""
    from civ_appender import _PROTECTED_TECHS, _is_enable
    techs, effects = dat.techs, dat.effects
    civ = dat.civs[slot]
    off = ({int(ec.d) for ec in effects[civ.tech_tree_id].effect_commands if ec.type == 102}
           if 0 <= civ.tech_tree_id < len(effects) else set())
    node_t = nodes["techs"] - _PROTECTED_TECHS
    memo: dict[int, frozenset] = {}

    def need(tid: int) -> frozenset:
        if tid in memo:
            return memo[tid]
        memo[tid] = frozenset()                     # a cycle needs nothing more
        t = techs[tid]
        reqs = [r for r in t.required_techs if 0 <= r < len(techs)
                and not (r in off and r not in node_t)]
        k = min(t.required_tech_count, len(reqs))
        fixed = [r for r in reqs if r not in node_t and not need(r)]   # always met
        out: set[int] = set()
        if len(fixed) < k:
            for r in reqs:
                if r in node_t:
                    out.add(r)
                out |= need(r)
        memo[tid] = frozenset(out)
        return memo[tid]

    producers: dict[int, set[int]] = {}
    for tid, t in enumerate(techs):
        if t.civ not in (-1, slot) or not 0 <= t.effect_id < len(effects) or tid in off:
            continue
        for c in effects[t.effect_id].effect_commands:
            o = int(c.b) if c.type == 3 else int(c.a) if _is_enable(c) else None
            if o is not None:
                producers.setdefault(o, set()).add(tid)

    out: dict[str, list[int]] = {}
    for tid in nodes["techs"]:
        if 0 <= tid < len(techs) and need(tid):
            out[f"t{tid}"] = sorted(need(tid))
    for uid in nodes["units"] | nodes["buildings"]:
        n: set[int] = set()
        for p in producers.get(uid, ()):
            n |= need(p) | ({p} & node_t)
        if n:
            out[f"u{uid}"] = sorted(n)
    return out


@app.route("/api/builder/tree-steps", methods=["POST"])
def api_builder_tree_steps():
    """The tech steps behind a unit's "with cards" and "fully upgraded" numbers
    in the tree's side panel: {status, steps: [...], train: {building, rate,
    steps}}.  The first call per set of cards builds the civ (~15 s); later ones are
    instant."""
    import traceback
    body = request.get_json(silent=True) or {}
    draft = body.get("draft") or {}
    dat_path = _resolve_dat_path(body.get("dat_path") or draft.get("dat_path"))
    if not dat_path:
        return jsonify({"status": "no_dat"})
    basis, tree = _tree_steps_split(draft)
    key = hashlib.sha1((dat_path + json.dumps(basis, sort_keys=True, default=str)).encode()).hexdigest()
    # Builds run one at a time; a request still waiting when a newer set of
    # cards arrives is skipped, not built.
    _TREE_STEPS["want"] = key
    try:
        with _TREE_STEPS_LOCK:
            built = _TREE_STEPS["built"]
            if key not in built:
                if _TREE_STEPS["want"] != key:
                    return jsonify({"status": "stale"})
                built[key] = _tree_steps_build(basis, tree, dat_path)
                while len(built) > _TREE_STEPS_KEEP:
                    built.popitem(last=False)
            built.move_to_end(key)
            data = built[key]
    except Exception as e:                                   # noqa: BLE001
        traceback.print_exc()
        return jsonify({"status": "error", "error": str(e)}), 500
    try:
        uid = int(body.get("id"))
    except (TypeError, ValueError):
        return jsonify({"status": "ok", "key": key})        # a warm-up call
    out = {"status": "ok", "key": key, "steps": data["steps"].get(uid, []), "needs": data["needs"]}
    b = data["train_at"].get(uid)
    if b is not None:
        out["train"] = {"building": b, "rate": data["rates"].get(b, 1.0),
                        "steps": [s for s in data["steps"].get(b, []) if s["key"] == "work_rate"]}
    return jsonify(out)


# The effect-command meter.  Any Effect over ~189 commands crashes the game at
# startup; the tech tree and team bonus effects grow with the civ and can't be
# split (cards and custom UTs split themselves), so the meter shows those two,
# counted from a real build (~3 s) — exact, not an estimate.  Text the build
# never reads is left out of the key, so typing a name doesn't recount.
_CMD_COUNT: dict = {"want": None, "built": collections.OrderedDict()}
_CMD_COUNT_LOCK = threading.Lock()
_CMD_COUNT_TEXT = {"alias", "tagline", "description", "share_description", "emblem",
                   "flag_palette", "customFlag", "customFlagData"}


@app.route("/api/builder/command-count", methods=["POST"])
def api_builder_command_count():
    """{status, tree, team, limit, soft_limit} for the draft in the body."""
    import traceback
    from build_civ import _find_civ_slot
    from civ_appender import _EFFECT_COMMAND_SOFT_LIMIT
    from wizard_build import _draft_to_civ_def
    body = request.get_json(silent=True) or {}
    draft = body.get("draft") or {}
    dat_path = _resolve_dat_path(body.get("dat_path") or draft.get("dat_path"))
    if not dat_path:
        return jsonify({"status": "no_dat"})
    basis = {k: v for k, v in draft.items() if k not in _CMD_COUNT_TEXT}
    key = hashlib.sha1((dat_path + json.dumps(basis, sort_keys=True, default=str)).encode()).hexdigest()
    _CMD_COUNT["want"] = key
    try:
        with _CMD_COUNT_LOCK:
            built = _CMD_COUNT["built"]
            if key not in built:
                if _CMD_COUNT["want"] != key:
                    return jsonify({"status": "stale"})       # a newer draft is waiting
                dat = load_dat(dat_path)
                slot = _find_civ_slot(dat, "Goths")
                with contextlib.redirect_stdout(io.StringIO()):
                    result, _ = apply_civ_with_overrides(dat, _draft_to_civ_def(draft), slot, draft)
                cc = result["command_counts"]          # what the build itself checks
                built[key] = {"tree": cc["tech_tree"], "team": cc["team_bonus"]}
                while len(built) > 8:
                    built.popitem(last=False)
            built.move_to_end(key)
            data = built[key]
    except Exception as e:                                   # noqa: BLE001
        traceback.print_exc()
        return jsonify({"status": "error", "error": str(e)}), 500
    return jsonify({"status": "ok", **data, "limit": 189, "soft_limit": _EFFECT_COMMAND_SOFT_LIMIT})


def _fu_stats_preview(draft: dict, dat_path: str) -> dict:
    import fu_stats
    from bonus_names import bonus_name
    from build_all import _ut_name, _ut_source
    from build_civ import _find_civ_slot
    from civ_appender import _display_name, _hero_unit_id, get_civ_bonuses
    from wizard_build import _draft_to_civ_def

    civ_def = _draft_to_civ_def(draft)
    dat = load_dat(dat_path)            # a fresh copy: the build mutates it
    slot = _find_civ_slot(dat, "Goths")
    with contextlib.redirect_stdout(io.StringIO()):
        result, uu_info = apply_civ_with_overrides(dat, civ_def, slot, draft)
    sim = fu_stats.Simulation(dat, slot)

    tech_label, _ = _tech_labeler(dat, draft, civ_def, result)

    def name(change: dict) -> str:
        return "Team bonus" if change["tech"] is None else tech_label(change["tech"])

    def unit_name(uid: int) -> str:
        if uu_info and uid in (uu_info.get("unit_id"), uu_info.get("elite_id")):
            own = ((draft.get("unique_unit") or {}).get("name") or "").strip()
            if own:
                return ("Elite " + own) if uid == uu_info.get("elite_id") else own
        u = dat.civs[slot].units[uid]
        return _display_name(u.language_dll_name, u.name) or u.name

    # What the built civ can actually make, not the draft's tree list (which
    # carries every UU and other ids the editor never shows).  A unit with no
    # in-game name (GUECHA_D0) isn't something a player meets.
    # Our own UU's name lives in the string pool (and the draft), so it is
    # always kept.
    own_units = {uu_info.get("unit_id"), uu_info.get("elite_id")} if uu_info else set()
    own_units.add(_hero_unit_id(civ_def))
    lines = [b for b in sim.available_lines() if sim.final_unit(b) not in _FU_HIDDEN
             and (b in own_units or sim.final_unit(b) in own_units
             or _display_name(sim.units[sim.final_unit(b)].language_dll_name, None))]
    # Tree edits are written onto the civ's units; show them against the
    # template civ's units as shipped (what the side panel calls "game").
    from civ_appender import _original_civ
    from civ_overrides import edited_fields
    built_units = dat.civs[slot].units
    edited = edited_fields(dat, built_units, draft.get("unit_edits"))
    game_units = _original_civ(dat, 1).units if edited else None
    cards = [fu_stats.card(sim, base, name, game_units, edited) for base in lines]
    own = {tid for tid in sim.techs if dat.techs[tid].civ == slot}
    shaping = {s for c in cards for s in c["sources"]} & own
    shaping |= {st["tech"] for c in cards for t in c.get("train", []) for st in t["steps"]
                if st["tech"] in own}
    groups: dict[str, list] = {}
    for c in cards:
        u = sim.units[c["unit"]]
        trains = [t["building"] for t in c.get("train", [])]
        group = (trains[0] if trains else None)
        c["name"] = unit_name(c["unit"])

        # Buildings "train" at the Villager; a packed Trebuchet is type 80 too
        # but trains at the Castle, so it groups with the units.
        c["building"] = u.type == 80 and not (trains and sim.units[trains[0]] is not None
                                              and sim.units[trains[0]].type == 80)
        c["icon"] = (_building_icon if c["building"] else _unit_icon)([c["unit"], c["base_unit"]], dat)
        for t in c.get("train", []):
            t["name"] = unit_name(t["building"])
        for b in c["bonus"]:
            b["name"] = _ATTACK_CLASS_NAMES.get(b["cls"])
        c["bonus"] = [b for b in c["bonus"] if b["name"]]
        # Perfusion changes the Barracks, not the unit, yet speeds its training.
        touched = set(c["sources"]) | {st["tech"] for t in c.get("train", [])
                                       for st in t["steps"] if st["tech"] is not None}
        c["unaffected"] = sorted({tech_label(t) for t in shaping - touched})
        key = "Buildings" if c["building"] else (unit_name(group) if group is not None else "Other")
        c["_order"] = (_FU_GROUP_ORDER.index(group) if group in _FU_GROUP_ORDER
                       else len(_FU_GROUP_ORDER) + (1 if c["building"] else 0))
        groups.setdefault(key, []).append(c)
    for k, v in groups.items():     # two Town Center ids (109, 621) read the same
        seen: set[str] = set()
        groups[k] = [c for c in v if not (c["name"] in seen or seen.add(c["name"]))]
    out = [{"name": k, "units": sorted(v, key=lambda c: c["name"])}
           for k, v in sorted(groups.items(), key=lambda kv: (kv[1][0]["_order"], kv[0]))]
    for g in out:
        for c in g["units"]:
            c.pop("_order", None)
    return {"civ": civ_def.get("alias") or "", "groups": out,
            "warnings": result.get("warnings") or []}


@app.route("/builder/build", methods=["POST"])
def builder_build():
    import re
    from wizard_build import build_wizard_mod

    data        = request.get_json(silent=True) or {}
    draft       = data.get("draft", {})
    replace_civ = data.get("replace_civ", "Goths")

    if not draft.get("alias"):
        return jsonify({"error": "Draft is missing a civilization name."}), 400
    if not draft.get("architecture"):
        return jsonify({"error": "Draft is missing an architecture selection."}), 400

    # Accept dat_path from POST body (wizard self-contained), fall back to session
    dat_path = _clean_path(data.get("dat_path")) or session.get("dat_path")
    if not dat_path or not Path(dat_path).exists():
        return jsonify({
            "error": (
                "No game DAT file found. "
                "Please enter the path to your empires2_x2_p1.dat file in Step 1."
            )
        }), 400

    try:
        zip_bytes = build_wizard_mod(draft, dat_path, replace_civ)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"Build failed: {e}"}), 500

    sd       = _session_dir()
    alias    = draft.get("alias", "custom_civ")
    prefix   = re.sub(r"[^A-Za-z0-9_-]", "_", alias).lower() or "custom_civ"
    out_name = f"{prefix}_wizard_mod.zip"
    out_path = sd / out_name
    out_path.write_bytes(zip_bytes)
    session["wizard_out_file"] = str(out_path)
    session["wizard_out_name"] = out_name

    return jsonify({"url": url_for("builder_download"), "filename": out_name})


@app.route("/builder/download")
def builder_download():
    out_file = session.get("wizard_out_file")
    out_name = session.get("wizard_out_name", "wizard_mod.zip")
    if not out_file or not Path(out_file).exists():
        return "No wizard mod file available — please build first.", 404
    return send_file(out_file, as_attachment=True, download_name=out_name)


@app.route("/api/builder/export", methods=["POST"])
def builder_export():
    import io
    import re
    from civ_schema import from_draft

    data  = request.get_json(silent=True) or {}
    draft = data.get("draft", {})

    if not draft.get("alias"):
        return jsonify({"error": "Draft is missing a civilization name."}), 400

    try:
        schema = from_draft(draft)
    except Exception as e:
        return jsonify({"error": f"Export failed: {e}"}), 500
    # The versions this civ was saved with, for debugging a player's file.
    schema["saved_with"] = build_report.saved_with(_resolve_dat_path(draft.get("dat_path")))

    alias    = draft.get("alias", "custom_civ")
    filename = re.sub(r"[^A-Za-z0-9_-]", "_", alias).lower() or "custom_civ"
    filename = f"{filename}.civbuilder.json"

    json_bytes = json.dumps(schema, indent=2, ensure_ascii=False).encode("utf-8")
    return send_file(
        io.BytesIO(json_bytes),
        as_attachment=True,
        download_name=filename,
        mimetype="application/json",
    )


@app.route("/builder/convert-km")
def builder_convert_km():
    return render_template("convert_km.html")


@app.route("/api/builder/convert-km", methods=["POST"])
def api_convert_km():
    """Convert a KrakenMeister civ JSON into a wizard draft."""
    import re
    from civ_schema import is_km_format, is_empireforge, _DRAFT_VER

    data   = request.get_json(silent=True) or {}
    km_raw = data.get("km", {})

    if not km_raw:
        return jsonify({"error": "No JSON body provided."}), 400
    if is_empireforge(km_raw):
        return jsonify({"error": "This file is already in Empire Forge format — use Edit Civ instead."}), 400
    if not is_km_format(km_raw):
        return jsonify({"error": "File does not look like a KrakenMeister civ JSON."}), 400

    try:
        draft = _km_to_draft(km_raw)
    except Exception as e:
        return jsonify({"error": f"Conversion failed: {e}"}), 500

    return jsonify({"draft": draft})


def _km_to_draft(km: dict) -> dict:
    """Convert a KrakenMeister civ JSON dict to a wizard draft dict."""
    from civ_schema import _DRAFT_VER, km_implied_techs

    raw_b = km.get("bonuses", [])
    civ_bons  = raw_b[0] if len(raw_b) > 0 and isinstance(raw_b[0], list) else []
    uu_part   = raw_b[1] if len(raw_b) > 1 else []
    castle_fx = raw_b[2] if len(raw_b) > 2 and isinstance(raw_b[2], list) else []
    imp_fx    = raw_b[3] if len(raw_b) > 3 and isinstance(raw_b[3], list) else []
    team_bons = raw_b[4] if len(raw_b) > 4 and isinstance(raw_b[4], list) else []

    km_uu_idx = uu_part[0] if uu_part and isinstance(uu_part[0], int) else None

    def _norm(lst):
        out = []
        for e in lst:
            if isinstance(e, (list, tuple)) and len(e) >= 1:
                out.append({"id": int(e[0]), "multiplier": int(e[1]) if len(e) > 1 else 1})
            elif isinstance(e, int):
                out.append({"id": e, "multiplier": 1})
        return out

    def _ut(fx_list):
        # No `time` key: absence is the honest way to say "the KM file did not
        # carry one", and _override_ut_costs then leaves the vanilla tech's own.
        # The all-zero `cost` stays because the wizard's cost inputs assign into
        # it, and _override_ut_costs now reads zero as unset too.
        return {
            "mode": "vanilla", "vanilla_km_idx": None,
            "name": "", "description": "",
            "cost": {"food": 0, "wood": 0, "stone": 0, "gold": 0},
            "effects": _norm(fx_list),
        }

    raw_tree = km.get("tree", [[], [], []])
    if isinstance(raw_tree, list) and len(raw_tree) >= 3:
        tree = {
            "units":     [int(x) for x in (raw_tree[0] or [])],
            "buildings": [int(x) for x in (raw_tree[1] or [])],
            "techs":     [int(x) for x in (raw_tree[2] or [])],
        }
        tree["techs"] += sorted(km_implied_techs(tree["units"], tree["techs"])
                                - set(tree["techs"]))
    else:
        tree = {"units": [], "buildings": [], "techs": []}

    return {
        "_draftVer":    _DRAFT_VER,
        "alias":        km.get("alias", km.get("civName", "Converted Civ")),
        "tagline":      "",
        "description":  km.get("description", ""),
        "architecture": km.get("architecture", 2),
        "language":     km.get("language", 0),
        "castle":       km.get("castle", -1),
        "wonder":       km.get("wonder", -1),
        "emblem":       km.get("customFlagData", "") if km.get("customFlag") else "",
        "hero_unit":    None,
        "unique_unit":  {
            "km_idx": km_uu_idx, "name": "", "description": "",
            "overrides": {}, "advanced_flags": {},
        },
        "bonuses":      _norm(civ_bons),
        "team_bonuses": _norm(team_bons),
        "castle_ut":    _ut(castle_fx),
        "imperial_ut":  _ut(imp_fx),
        "tree":         tree,
    }


# ── Startup prewarm ───────────────────────────────────────────────────────────

def _startup_prewarm() -> None:
    """Auto-detect the DAT at boot and begin stat computation in the background.

    By the time the user opens the browser and navigates to the UU step, the
    slow first-run parse is usually already done (or served from disk cache).
    """
    try:
        raw = find_game_dat()
        if not raw:
            return
        dat_path = str(raw)
        if dat_path in _UU_STATS_CACHE:
            return
        threading.Thread(
            target=lambda: _build_all_uu_stats(dat_path),
            daemon=True,
            name="uu-startup-prewarm",
        ).start()
    except Exception:
        pass


_startup_prewarm()


# ── Dev server entry point ────────────────────────────────────────────────────

# Cache folders the current code writes.  Each was renamed when its contents
# changed (icons -> icons-rgb -> icons-blue, previews-v1..v4), so any other
# name is a dead copy from an older version.
_CACHE_DIR_PREFIXES = ("icons", "previews-")
_DAT_CACHE_KEEP = 8      # parsed-DAT indexes, newest first (one per DAT ever loaded)


def prune_caches() -> list[str]:
    """Delete what older versions left in the per-user cache; returns the names.

    Never raises: a cache that can't be cleaned is only wasted space."""
    import shutil
    from dat_lazy import _cache_path
    removed = []
    current = {"icons-blue", f"previews-{_PREVIEW_VERSION}"}
    try:
        for d in _cache_dir().iterdir():
            if d.is_dir() and d.name.startswith(_CACHE_DIR_PREFIXES) and d.name not in current:
                shutil.rmtree(d, ignore_errors=True)
                removed.append(d.name)
    except OSError:
        pass
    try:
        files = sorted(_cache_path("x").parent.glob("*"), key=lambda f: f.stat().st_mtime, reverse=True)
        for f in [f for f in files if f.suffix == ".tmp"] + [f for f in files if f.suffix == ".json"][_DAT_CACHE_KEEP:]:
            f.unlink(missing_ok=True)
            removed.append(f"dat_cache/{f.name}")
    except OSError:
        pass
    return removed


if __name__ == "__main__":
    import webbrowser

    import werkzeug.serving

    # This is a packaged single-user desktop app, not a hosted deployment —
    # Werkzeug's red "do not use in production" banner just scares users who
    # are double-clicking an exe, not running a real server. Patch out only
    # that line; keep the "Running on http://..." line, which is genuinely
    # useful if the auto-opened browser tab gets closed.
    def _quiet_log_startup(self):
        scheme = "http" if self.ssl_context is None else "https"
        werkzeug.serving._log(
            "info", f" * Running on {scheme}://{self.host}:{self.port}. \n\n Starting up Empire Forge - just a moment.\n\n"
            f" If the page doesn't load, open {scheme}://{self.host}:{self.port} in your browser yourself.\n"
            " Browser extensions that force HTTPS can block it: allow 127.0.0.1 in the extension, or switch it off.")

    werkzeug.serving.BaseWSGIServer.log_startup = _quiet_log_startup

    def _free_port(preferred: int = 8080) -> int:
        """8080, or any free port when something else holds it.

        Probed with a plain socket: Werkzeug's own server sets SO_REUSEADDR,
        which on Windows can bind over a port another program is using.
        """
        import socket
        for port in (preferred, 0):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind(("127.0.0.1", port))
                    return s.getsockname()[1]
                except OSError:
                    continue
        return preferred

    port = _free_port()

    def _open_browser():
        webbrowser.open(f"http://127.0.0.1:{port}")

    threading.Timer(1.0, _open_browser).start()
    threading.Thread(target=_run_update_check, daemon=True).start()
    threading.Thread(target=prune_caches, daemon=True).start()
    app.run(debug=False, port=port, threaded=True)
