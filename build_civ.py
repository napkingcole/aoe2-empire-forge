#!/usr/bin/env python3
"""
build_civ.py — CLI: given a civ JSON + game DAT, produce a mod zip.

Usage:
    python build_civ.py my_civ.json
    python build_civ.py my_civ.json --dat /path/to/empires2_x2_p1.dat
    python build_civ.py my_civ.json --replace saracens
    python build_civ.py my_civ.json --dat /path/to/dat --out my_mod.zip

--replace <vanilla_civ>  Overwrite the named vanilla civ's slot instead of
                         appending a new one.  The name must match exactly
                         (case-insensitive) a civ name in the DAT, e.g.:
                         "saracens", "britons", "franks".
                         UI assets (emblems, buttons) will use the vanilla
                         civ's filename so the game's selection screen works.
"""

import argparse
import base64
import io
import json
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path

from dat_reader import find_game_dat, load_dat, dat_info
from civ_appender import (apply_civ, _KM_UU_TECHS, _KM_UU_NAMES, get_km_uu_index,
                          get_civ_bonuses, get_team_bonuses,
                          UNSUPPORTED_UNIQUE_BUILDINGS, _apply_unit_replacements,
                          _UNLOCK_UNIT_BONUSES, CHRONICLES_SIDS, _help_sid, LINE_REPLACEMENTS,
                          _civ_present_units)
import km_custom_uu

# Every language folder the game ships under resources/.  KM's list had 15 and
# no "pl" or "ru", so a Polish or Russian player saw the vanilla civ names and
# none of the mod's text (found 2026-11-15).
LANGUAGES = ["br", "de", "en", "es", "fr", "hi", "it", "jp",
             "ko", "ms", "mx", "pl", "ru", "tr", "tw", "vi", "zh"]

AI_PER_STUB = b"; Civbuilder generated AI File\n; Feel free to edit as you please\n"

# Ordered list of civ names by dat slot position: index N = dat slot N+1 (Gaia is slot 0).
# name_string_id = 10271 + N, description_string_id = 10271 + N + 109879.
# Vanilla civs (0-44) match the base-game civTechTrees.json ordering.
# KM custom civs (45-55) and SA DLC civs (56-58) continue in dat-slot order.
KM_TECHTREE_ORDER = [
    # Vanilla civs — positions 0-44, dat slots 1-45
    "Britons", "Franks", "Goths", "Teutons", "Japanese", "Chinese",
    "Byzantines", "Persians", "Saracens", "Turks", "Vikings", "Mongols",
    "Celts", "Spanish", "Aztecs", "Maya", "Huns", "Koreans", "Italians",
    "Hindustanis", "Inca", "Magyars", "Slavs", "Portuguese", "Ethiopians",
    "Malians", "Berbers", "Khmer", "Malay", "Burmese", "Vietnamese",
    "Bulgarians", "Tatars", "Cumans", "Lithuanians", "Burgundians",
    "Sicilians", "Poles", "Bohemians", "Dravidians", "Bengalis",
    "Gurjaras", "Romans", "Armenians", "Georgians",
    # KM custom civs — positions 45-55, dat slots 46-56
    "Achaemenids", "Athenians", "Spartans",
    "Shu", "Wu", "Wei", "Jurchens", "Khitans",
    "Macedonians", "Thracians", "Puru",
    # South American DLC civs — positions 56-58, dat slots 57-59
    "Muisca", "Mapuche", "Tupi",
]


def _tree_sets(civ_def: dict) -> tuple[set, set, set]:
    """Return (unit_ids, building_ids, tech_ids) from either tree format.

    Old KM format: tree = [[units], [buildings], [techs]]
    Wizard format: tree = {"units": [...], "buildings": [...], "techs": [...]}
    """
    raw = civ_def.get("tree", {})
    if isinstance(raw, dict):
        u = set(raw.get("units", []))
        b = set(raw.get("buildings", []))
        t = set(raw.get("techs", []))
    else:
        u = set(raw[0]) if len(raw) > 0 and isinstance(raw[0], list) else set()
        b = set(raw[1]) if len(raw) > 1 and isinstance(raw[1], list) else set()
        t = set(raw[2]) if len(raw) > 2 and isinstance(raw[2], list) else set()
    # Drop unique buildings apply_civ cannot actually grant, so the tech tree
    # viewer agrees with the DAT instead of advertising an unbuildable Feitoria
    # (issue #31).  Filtered here rather than at each call site so every consumer
    # of the tree sees the same thing.
    b -= UNSUPPORTED_UNIQUE_BUILDINGS
    # A replacement unit takes the replaced line out of the tree (Scythian Horse
    # Archer -> no Cavalry Archer line), the same rule apply_civ reads.
    u = _apply_unit_replacements({int(x) for x in u}, civ_def)
    # The Huns bonus hides the House in the DAT whatever the tree says, so the
    # viewer should not draw one either (issue #40).
    if any(e[0] == 131 for e in get_civ_bonuses(civ_def)):
        b.discard(70)
    return u, b, t


def keeps_vanilla_hover(uu_info: dict | None, dll: int, renamed: bool, custom_desc: str,
                        dat=None, slot: int | None = None, unit_id=None) -> bool:
    """Leave the game's own Castle hover tooltip (string dll+21000, and the
    dll+100000 help) for an unchanged vanilla unique unit.

    The game's text is richer than anything we write — description, upgrades,
    and a (<cost>) token the engine renders with resource icons from the unit's
    actual cost — and the ids are the game's, shared with the civ that really
    owns the unit, so overwriting them degraded the Mongols' own Mangudai too
    (reported in-game 2026-10-05).  Only when it IS a real tooltip, though:
    57 of 59 vanilla UUs have one at +21000, but KM unit 80's slot holds "Click
    to remove this unit from the queue.", which is why the writers used to
    overwrite unconditionally.
    """
    if not uu_info or not uu_info.get("vanilla") or renamed or custom_desc:
        return False
    # A changed cost keeps our "Costs:" line: whether the game's (<cost>) token
    # shows a civ's overridden cost is untested (the confirmed Elite Budget
    # Knight tooltip carries both the token AND a literal cost).  Compared
    # against Gaia's copy of the unit, which a build never touches.
    if dat is not None and slot is not None and unit_id is not None:
        if uu_cost_text(dat, slot, unit_id) != uu_cost_text(dat, 0, unit_id):
            return False
    from civ_appender import _string_table
    return "(<cost>)" in (_string_table().get(dll + 21000) or "")


def rich_unit_tooltip(dat, unit_id, name: str, desc: str = "") -> str | None:
    """The game's own Castle tooltip for unit_id's BASE unit, renamed.

    Vanilla tooltips read: "Create <b>Name<b> (<cost>)", the description, a grey
    "Upgrades: ..." line, then "<hp> <attack> <armor> <piercearmor> <range>"; the
    engine draws the cost with resource icons, fills the stat tokens from the
    unit, and appends the hotkey.  A hero or renamed unit kept none of that — we
    wrote "Create <b>Name<b>\\nDescription\\nCosts: 500F 500G" (reported
    in-game 2026-10-05).  This keeps every line but the name (and the
    description, if one is given).

    The template is found through Gaia's copy of the unit, which a build never
    renames.  None when that unit has no real tooltip (no "(<cost>)"), so the
    caller can fall back to plain text.  `name`/`desc` must already be escaped
    for the key-value file (_kv_text).
    """
    try:
        sid = dat.civs[0].units[unit_id].language_dll_name
    except (IndexError, TypeError, AttributeError):
        return None
    from civ_appender import _string_table
    from added_lines import chronicles_strings
    # Chronicles units (the Hoplite, 405007) keep theirs in the paphos file.
    template = _string_table().get(sid + 21000) or chronicles_strings().get(sid + 21000) or ""
    if "(<cost>)" not in template:
        return None
    lines = template.split("\\n")
    lines[0] = re.sub(r"<b>.*?<b>", lambda _m: f"<b>{name}<b>", lines[0], count=1)
    if desc:
        if len(lines) > 1 and not lines[1].startswith("<GREY>"):
            lines[1] = desc
        else:
            lines.insert(1, desc)
    return "\\n".join(lines)


def renamed_uu_tooltip(dat, slot: int, uu_info: dict | None, unit_id, name: str,
                       desc: str, plain: str) -> str:
    """Tooltip for a renamed / re-described vanilla UU: the game's own, renamed
    (rich_unit_tooltip), when its cost is unchanged; otherwise `plain`, whose
    "Costs:" line is the one we know shows a changed cost."""
    if (uu_info and uu_info.get("vanilla") and unit_id is not None
            and uu_cost_text(dat, slot, unit_id) == uu_cost_text(dat, 0, unit_id)):
        return rich_unit_tooltip(dat, unit_id, name, desc) or plain
    return plain


def uu_owns_strings(dll) -> bool:
    """True when a UU's name id is one of our pool ids, not the game's.

    KM-custom UUs always own theirs; a renamed vanilla UU does since
    civ_appender._own_renamed_uu_strings.  A pool id holds campaign text until
    we write over it, so a writer must always write the name for such a unit,
    even when the player only changed the description.
    """
    from civ_appender import _CAMPAIGN_POOL_SET
    return dll in _CAMPAIGN_POOL_SET


def uu_cost_text(dat, slot: int, unit_id) -> str:
    """'Costs: 65W 30G' for a unit in this civ's slot, or '' if unavailable.

    Read from the DAT rather than the draft so it reflects the cost AFTER
    _apply_uu_overrides has run — quoting the draft would republish the vanilla
    or preset cost next to a unit that now charges something else (issue #34).
    """
    if unit_id is None:
        return ""
    try:
        unit = dat.civs[slot].units[unit_id]
        names = {0: "F", 1: "W", 2: "S", 3: "G"}
        parts = [f"{int(rc.amount)}{names[rc.type]}"
                 for rc in unit.creatable.resource_costs
                 if rc.type in names and rc.amount > 0]
        return "Costs: " + " ".join(parts) if parts else ""
    except Exception as e:
        print(f"       WARNING: could not read UU cost: {e}", flush=True)
        return ""


def _civ_file_name(civ_name: str) -> str:
    """'Stompy Bois' → 'stompy_bois'  (matches KM / game file naming)."""
    return civ_name.lower().replace(" ", "_")


# Display name → every spelling the DAT has used for that civ.  The DAT's own
# names are singular in places ('Byzantine', 'Mayan') and have changed across
# patches ('Magyar' → 'Magyars', 'Indians' → 'Hindustanis'), so an alias lists
# all of them rather than guessing one.  tests/test_civ_roster.py resolves every
# civilizations.json name against the DAT.
_CIV_NAME_ALIASES: dict[str, tuple[str, ...]] = {
    "britons":      ("british",),
    "franks":       ("french",),
    "byzantines":   ("byzantine",),
    "inca":         ("incas",),
    "maya":         ("mayan", "mayans"),
    "mayans":       ("mayan",),
    "magyar":       ("magyars",),
    "magyars":      ("magyar",),
    "hindustanis":  ("indians",),
    "indians":      ("hindustanis",),
}


def _find_civ_slot(dat, name: str) -> int | None:
    """Return the index of the civ whose name matches (case-insensitive), or None."""
    name_lower = name.lower()
    candidates = {name_lower, *_CIV_NAME_ALIASES.get(name_lower, ())}
    for i, civ in enumerate(dat.civs):
        if civ.name.lower() in candidates:
            return i
    return None


def _decode_flag(civ_def: dict) -> bytes | None:
    """Decode customFlagData base64 PNG/JPG, resize to 104×104, return PNG bytes."""
    import io
    # civbuilder_v1 wizard saves as "emblem"; old KM format used "customFlagData".
    raw = civ_def.get("customFlagData") or civ_def.get("emblem") or ""
    if not raw:
        return None
    # Strip the data-URI header for any image format — the picker also offers
    # WebP, which a fixed png/jpeg prefix list left undecodable.
    if raw.startswith("data:") and ";base64," in raw:
        raw = raw.split(";base64,", 1)[1]
    try:
        img_bytes = base64.b64decode(raw)
    except Exception as e:
        print(f"WARNING: customFlagData base64 decode failed — flag will be omitted ({e})")
        return None
    # Normalise to 104×104 PNG via Pillow (handles JPEG conversion + resize in one pass).
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(img_bytes))
        if img.size != (104, 104):
            img = img.resize((104, 104), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception as e:
        # Pillow unavailable or corrupt — return raw bytes only if already PNG.
        if img_bytes.startswith(b'\x89PNG'):
            print(f"WARNING: Pillow unavailable/failed ({e}); using raw PNG bytes as-is (no resize)")
            return img_bytes
        print(f"WARNING: Flag image could not be decoded (Pillow unavailable or corrupt image: {e}) — flag will be omitted. Install Pillow to support JPEG flags.")
        return None


def _build_ui_zip(civ_def: dict, ui_civ_name: str, name_string_id: int) -> bytes:
    """
    Build the UI inner zip in memory.

    ui_civ_name    — vanilla civ name used for filenames (e.g. 'Saracens').
    name_string_id — the language string ID the game reads for this civ's name.
                     Formula: 10271 + civTechTrees_index (KM convention).
                     We write the custom alias at that ID so the selection
                     screen shows the correct name.
    """
    alias    = civ_def.get("alias", "Custom Civ")
    fn       = _civ_file_name(ui_civ_name)
    flag_png = _decode_flag(civ_def)

    # Build string file content: civ name + "Click to play as…" tooltip.
    # 10271+N = name,  90271+N = tooltip  (KM convention from modStrings.js).
    tooltip_id = name_string_id + 80000
    string_content = (
        f'{name_string_id} "{alias}"\n'
        f'{tooltip_id} "Click to play as {alias}."\n'
    ).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:

        # AI stubs — without these the AI complains on civ load.
        ai_name = f"{alias} AI (pre-alpha)"
        zf.writestr(f"resources/_common/ai/{ai_name}.ai", b"")
        zf.writestr(f"resources/_common/ai/{ai_name}.per", AI_PER_STUB)

        if flag_png:
            # Civ-picker button (104×104) — flag PNG is the right size for this slot.
            for variant in ("", "_hover", "_pressed"):
                fname = f"menu_techtree_{fn}{variant}.png"
                zf.writestr(
                    f"resources/_common/wpfg/resources/civ_techtree/{fname}",
                    flag_png,
                )
                zf.writestr(
                    f"widgetui/textures/ingame/icons/civ_techtree_buttons/{fname}",
                    flag_png,
                )
            zf.writestr(f"widgetui/textures/menu/civs/{fn}.png", flag_png)
            # civ_emblems/{fn}.png is a 450×280 background overlay (score/loading
            # screen), NOT a badge.  Omit it — writing the 104×104 flag there
            # causes it to stretch into a giant emblem in the UI.
            # Phase 2: supply proper 450×280 artwork.

        # Language string files — every language gets the same English strings.
        # Phase 2: proper per-language translations.
        for lang in LANGUAGES:
            zf.writestr(
                f"resources/{lang}/strings/key-value/key-value-modded-strings-utf8.txt",
                string_content,
            )

    return buf.getvalue()


def _find_adjacent_json(dat_path: Path, filename: str) -> Path | None:
    """Locate a JSON file (e.g. civTechTrees.json, civilizations.json) near the DAT."""
    candidates = [dat_path.parent / filename]
    p = dat_path.parent
    for _ in range(4):
        candidates.append(p / "resources/_common/dat" / filename)
        p = p.parent
    candidates += [
        Path.home() / "Library/Application Support/Steam/steamapps/common/AoE2DE"
        / "resources/_common/dat" / filename,
        Path("C:/Program Files (x86)/Steam/steamapps/common/AoE2DE"
             "/resources/_common/dat") / filename,
        Path("C:/Program Files/Steam/steamapps/common/AoE2DE"
             "/resources/_common/dat") / filename,
        Path("C:/XboxGames/Age of Empires II Definitive Edition/Content"
             "/resources/_common/dat") / filename,
    ]   # no bundled copy: the player's game is the one source (2026-10-21)
    for p in candidates:
        if p.exists():
            return p
    return None


def _find_techtree_json(dat_path: Path) -> Path | None:
    """Try to locate civTechTrees.json near the given DAT path."""
    return _find_adjacent_json(dat_path, "civTechTrees.json")


def _find_civ_techtrees_folder(dat_path: Path) -> Path | None:
    """Locate the CivTechTrees/ folder (per-civ tech tree JSON files).

    Only ever the game's own: the copy we used to bundle as a fallback was
    frozen in June 2026 and missing the Viking Sagas civs when it was removed
    (2026-10-21).
    """
    candidates = [dat_path.parent / "CivTechTrees"]
    p = dat_path.parent
    for _ in range(4):
        candidates.append(p / "resources/_common/dat/CivTechTrees")
        p = p.parent
    candidates += [
        Path.home() / "Library/Application Support/Steam/steamapps/common/AoE2DE"
        / "resources/_common/dat/CivTechTrees",
        Path("C:/Program Files (x86)/Steam/steamapps/common/AoE2DE"
             "/resources/_common/dat/CivTechTrees"),
        Path("C:/Program Files/Steam/steamapps/common/AoE2DE"
             "/resources/_common/dat/CivTechTrees"),
        Path("C:/XboxGames/Age of Empires II Definitive Edition/Content"
             "/resources/_common/dat/CivTechTrees"),
    ]
    for p in candidates:
        if p.exists() and p.is_dir():
            return p
    return None


def _patch_techtree_entry(data: dict, replaced_civ_id: str, civ_def: dict) -> int:
    """
    Patch a single civ entry inside an already-loaded civTechTrees.json dict.
    Returns the number of changed nodes, or -1 if the civ_id wasn't found.
    Mutates data in place — call json.dumps() when done with all civs.
    """
    unit_ids, building_ids, tech_ids = _tree_sets(civ_def)

    target_id = _canonical_techtree_id(replaced_civ_id)
    entry = None
    for civ in data.get("civs", []):
        if civ.get("civ_id", "").upper() == target_id:
            entry = civ
            break
    if entry is None:
        return -1

    STATUS_OK  = "ResearchedCompleted"
    STATUS_OFF = "NotAvailable"

    def patch_nodes(nodes: list) -> int:
        changed = 0
        for node in nodes:
            use_type = node.get("Use Type", "")
            node_id  = node.get("Node ID", -1)
            if use_type == "Building":
                ok = node_id in building_ids
            elif use_type == "Tech":
                ok = node_id in tech_ids
            else:
                ok = node_id in unit_ids
            new_status = STATUS_OK if ok else STATUS_OFF
            if node.get("Node Status") != new_status:
                node["Node Status"] = new_status
                changed += 1
        return changed

    changed  = patch_nodes(entry.get("civ_techs_buildings", []))
    changed += patch_nodes(entry.get("civ_techs_units",     []))
    return changed


def _patch_techtree_json(techtree_path: Path, replaced_civ_id: str,
                         civ_def: dict) -> bytes | None:
    """
    Load civTechTrees.json, patch the entry for replaced_civ_id, return bytes.
    Use _patch_techtree_entry directly when building multiple civs in one pass.
    """
    try:
        with open(techtree_path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"  WARNING: Could not read civTechTrees.json: {e}")
        return None

    changed = _patch_techtree_entry(data, replaced_civ_id, civ_def)
    if changed == -1:
        print(f"  WARNING: {replaced_civ_id!r} not found in civTechTrees.json — skipping display patch")
        return None

    print(f"  civTechTrees.json: {changed} node statuses updated for {replaced_civ_id}")
    return json.dumps(data, separators=(",", ":")).encode("utf-8")


def _uu_actual_unit_id(dat, make_avail_tech_id: int) -> int:
    """Return the unit ID enabled by a make-avail tech's EC_ENABLE command, or tech_id as fallback."""
    if 0 <= make_avail_tech_id < len(dat.techs):
        eff_id = dat.techs[make_avail_tech_id].effect_id
        if 0 <= eff_id < len(dat.effects):
            for ec in dat.effects[eff_id].effect_commands:
                if ec.type == 2 and ec.b != 0:  # EC_ENABLE: b=1 or -1 (Hearth Troop) shows
                    return ec.a
    return make_avail_tech_id


def _uu_actual_elite_id(dat, elite_tech_id: int, base_unit_id: int) -> int:
    """Return the upgraded-to unit ID from an elite upgrade tech's EC_UPGRADE command, or base_unit_id as fallback."""
    if 0 <= elite_tech_id < len(dat.techs):
        eff_id = dat.techs[elite_tech_id].effect_id
        if 0 <= eff_id < len(dat.effects):
            for ec in dat.effects[eff_id].effect_commands:
                if ec.type == 3 and ec.a == base_unit_id:  # EC_UPGRADE from base
                    return ec.b
    return base_unit_id


def _resolve_uu_info(civ_def: dict, dat, slot: int,
                     civ_result: dict | None = None) -> dict | None:
    """Return {unit_id, elite_id, icon_id, dll_name, name} for the civ's KM UU, or None.

    Two paths depending on which KM UU index this civ picked (bonuses[1][0]):
      - Vanilla DE unit (0-38, 45, 78-87): looked up via the fixed _KM_UU_TECHS
        (make_avail_tech_id, elite_tech_id) pair.
      - KM-custom unit (39-77, minus 45/47/75): no fixed tech IDs exist — the
        make-avail/elite techs are allocated fresh per civ by km_custom_uu.py
        and returned in civ_result (km_uu_make_avail_tech_id/km_uu_elite_tech_id).
        Without civ_result, custom UUs can't be resolved here at all — caller
        must pass it through (apply_civ's return value).
    """
    km_uu_idx = get_km_uu_index(civ_def)
    if km_uu_idx is None:
        return None

    pair = _KM_UU_TECHS.get(km_uu_idx)
    if pair:
        # pair[0]/pair[1] are TECH indices; extract actual unit IDs from the techs' EC commands.
        unit_id  = _uu_actual_unit_id(dat, pair[0])
        elite_id = _uu_actual_elite_id(dat, pair[1], unit_id)
    elif civ_result and km_uu_idx in km_custom_uu.PRESETS:
        make_avail_id = civ_result.get("km_uu_make_avail_tech_id", -1)
        elite_tech_id = civ_result.get("km_uu_elite_tech_id", -1)
        if make_avail_id is None or make_avail_id < 0:
            return None
        unit_id  = _uu_actual_unit_id(dat, make_avail_id)
        elite_id = _uu_actual_elite_id(dat, elite_tech_id, unit_id)
    else:
        return None

    try:
        u = dat.civs[slot].units[unit_id]
        return {
            "unit_id":  unit_id,
            "elite_id": elite_id,
            "icon_id":  u.icon_id,
            "dll_name": u.language_dll_name,
            # For KM-custom UUs this is the EXACT id km_custom_uu.py wrote
            # the rich tooltip to (a pool-allocated existing id — see
            # civ_appender.CAMPAIGN_STRING_POOL). For vanilla UUs it's
            # whatever vanilla's own language_dll_help already is. Either
            # way it's a real, valid id — unlike "dll_name+100000", which is
            # only safe to assume for the vanilla path (coincidentally
            # matches vanilla's own offset convention) and silently breaks
            # for KM-custom ones (pool ids aren't offset-related at all).
            "dll_help": u.language_dll_help,
            # A vanilla DE unit: its name and tooltip strings are the GAME's,
            # shared with the civ that really owns it (the Mongols' Mangudai).
            # The writers leave them alone unless the player renamed or
            # re-described the unit — the vanilla tooltip is richer than any
            # we write (description, upgrades, <cost> icons).
            "vanilla":  bool(pair),
            # Custom name from wizard overrides the KM name table.
            "name":     (civ_def.get("unique_unit") or {}).get("name") or _KM_UU_NAMES.get(km_uu_idx, "Unique Unit"),
        }
    except (IndexError, AttributeError):
        return None


# Maps opt-in regional unit_id → preferred source civ JSON filename.
# These units use the "RegionalUnit" Node Type and are only present in the
# CivTechTrees JSON of the civs that natively have them.  Custom civs that
# include these units via tree[0] need the nodes injected so the F2 viewer
# shows them.  First entry in each list is preferred; others are fallbacks.
_OPT_IN_UNIT_NODE_SOURCES: dict[int, list[str]] = {
    185:  ["INCAS.json"],                # Slinger
    873:  ["DRAVIDIANS.json",  "BENGALIS.json"],  # Elephant Archer
    875:  ["DRAVIDIANS.json",  "BENGALIS.json"],  # Elite Elephant Archer
    1132: ["BURMESE.json",     "BENGALIS.json"],  # Battle Elephant
    1134: ["BURMESE.json",     "BENGALIS.json"],  # Elite Battle Elephant (1133 is its corpse)
    1370: ["MONGOLS.json",     "CUMANS.json"],     # Steppe Lancer
    1372: ["MONGOLS.json",     "CUMANS.json"],     # Elite Steppe Lancer
    1744: ["BENGALIS.json",    "DRAVIDIANS.json"], # Armored Elephant
    1746: ["BENGALIS.json",    "DRAVIDIANS.json"], # Siege Elephant (elite upgrade)
    1795: ["BYZANTINES.json"],            # Dromon
    1901: ["CHINESE.json",     "KOREANS.json"],    # Fire Lancer
    1903: ["CHINESE.json",     "KOREANS.json"],    # Elite Fire Lancer
    1904: ["CHINESE.json",     "KOREANS.json"],    # Rocket Cart
    1907: ["CHINESE.json",     "KOREANS.json"],    # Heavy Rocket Cart
    1942: ["SHU.json",         "WEI.json"],        # Traction Trebuchet
    1944: ["SHU.json",         "WEI.json"],        # Hei Guang Cavalry
    1946: ["SHU.json",         "WEI.json"],        # Heavy Hei Guang Cavalry
    1948: ["CHINESE.json",     "SHU.json"],        # Lou Chuan
    2150: ["ACHAEMENIDS.json"],           # War Chariot
    2151: ["ACHAEMENIDS.json"],           # Elite War Chariot
    329:  ["SARACENS.json",    "PERSIANS.json"],   # Camel Rider
    330:  ["SARACENS.json",    "PERSIANS.json"],   # Heavy Camel Rider
    751:  ["AZTECS.json",      "MAYANS.json"],     # Eagle Scout
    753:  ["AZTECS.json",      "MAYANS.json"],     # Eagle Warrior
    752:  ["AZTECS.json",      "MAYANS.json"],     # Elite Eagle Warrior
    2700: ["FRANKS.json",      "BRITONS.json"],    # Mounted Crossbowman (Viking Sagas)
    2701: ["FRANKS.json",      "BRITONS.json"],    # Heavy Mounted Crossbowman
    2703: ["VIKINGS.json",     "DANES.json"],      # Varangian Guard (Viking Sagas)
    2704: ["VIKINGS.json",     "DANES.json"],      # Elite Varangian Guard
    2550: ["INCAS.json",       "MAPUCHE.json"],    # Champi Scout
    2552: ["INCAS.json",       "MAPUCHE.json"],    # Champi Warrior
    2554: ["INCAS.json",       "MAPUCHE.json"],    # Elite Champi Warrior
    2588: ["INCAS.json",       "MAPUCHE.json"],    # Champi Runner
    2633: ["AZTECS.json",      "INCAS.json"],      # Catapult Galleon
    1302: ["CHINESE.json"],                 # Dragon Ship
    250:  ["VIKINGS.json",     "DANES.json"],      # Longship (regional since Viking Sagas)
    533:  ["VIKINGS.json",     "DANES.json"],      # Elite Longship
    2110: ["ATHENIANS.json",   "SPARTANS.json"],   # Hoplite (Chronicles)
    2111: ["ATHENIANS.json",   "SPARTANS.json"],   # Elite Hoplite
}


_SHIPPED_UNIT_NODES: dict[tuple[str, int], dict | None] = {}


def _shipped_unit_node(civ_json_dir: Path | None, uid: int) -> dict | None:
    """The first shipped CivTechTrees node drawing unit uid (Savar: the
    Persians'), for its name, strings and picture."""
    if civ_json_dir is None or not Path(civ_json_dir).is_dir():
        return None
    key = (str(civ_json_dir), uid)
    if key not in _SHIPPED_UNIT_NODES:
        _SHIPPED_UNIT_NODES[key] = None
        for f in sorted(Path(civ_json_dir).glob("*.json")):
            try:
                nodes = json.loads(f.read_text(encoding="utf-8")).get("civ_techs_units", [])
            except (OSError, ValueError, AttributeError):
                continue
            hit = next((n for n in nodes if n.get("Node ID") == uid and n.get("Use Type") == "Unit"), None)
            if hit is not None:
                _SHIPPED_UNIT_NODES[key] = hit
                break
    return _SHIPPED_UNIT_NODES[key]


def _retarget_replaced_nodes(data: dict, unit_ids: set, dat, slot,
                             civ_json_dir: Path | None = None) -> int:
    """A replacement unit takes over the replaced line's nodes in the viewer
    (civ_appender.LINE_REPLACEMENTS): the Paladin node becomes the Savar, the
    Cavalry Archer and Heavy Cavalry Archer the Scythian and Elite Scythian.
    Names, strings and picture come from the unit's shipped node (the
    Persians' Savar), or our Chronicles strings where no civ has one.  A
    replaced unit with no pair (the Champion, after the Legionary) is taken
    out, as the Romans' tree has none.  Only Unit nodes — Husbandry shares
    Node ID 39."""
    remap: dict[int, int] = {}
    gone: set[int] = set()
    for spec in LINE_REPLACEMENTS.values():
        if set(spec["units"]) & unit_ids:
            remap.update(zip(spec["replaces"], spec["units"]))
            gone |= set(spec["replaces"][len(spec["units"]):])
    if not remap and not gone:
        return 0
    changed = 0
    nodes = data.get("civ_techs_units", [])
    for node in list(nodes):
        if node.get("Use Type") == "Unit" and node.get("Node ID") in gone:
            nodes.remove(node)
            changed += 1
    for key in ("civ_techs_units", "civ_techs_buildings"):
        for node in data.get(key, []):
            if node.get("Use Type") != "Unit":
                continue
            old = node.get("Node ID")
            if old in remap:
                new = remap[old]
                node["Node ID"] = new
                shipped = _shipped_unit_node(civ_json_dir, new)
                if shipped is not None:
                    for f in ("Name", "Name String ID", "Help String ID", "Picture Index"):
                        if f in shipped:
                            node[f] = shipped[f]
                else:
                    spec_names = next(sp["names"] for sp in _UNLOCK_UNIT_BONUSES.values()
                                      if new in sp.get("names", {}))
                    sid = CHRONICLES_SIDS[("unit", new)]
                    node["Name"] = spec_names[new]
                    node["Name String ID"] = sid
                    node["Help String ID"] = _help_sid(sid)
                    if dat is not None and slot is not None:
                        node["Picture Index"] = dat.civs[slot].units[new].icon_id
                changed += 1
            if node.get("Link ID") in remap:
                node["Link ID"] = remap[node["Link ID"]]
    return changed


def _inject_regional_unit_nodes(data: dict, tree_units: set,
                                  civ_json_dir: Path) -> int:
    """
    Inject RegionalUnit nodes for opt-in units in tree_units that are not yet
    present in data["civ_techs_units"].  Sources nodes from native civ JSONs.
    Returns number of nodes injected.
    """
    # Index existing unit node IDs so we don't duplicate.
    existing_ids: set[int] = set()
    for node in data.get("civ_techs_units", []):
        nid = node.get("Node ID")
        if nid is not None and node.get("Use Type") == "Unit":
            existing_ids.add(int(nid))

    def _collect_regional_nodes(src_data: dict, uid: int) -> list[dict]:
        """Recursively find RegionalUnit nodes with Node ID == uid."""
        results: list[dict] = []
        if isinstance(src_data, dict):
            if (src_data.get("Node ID") == uid
                    and src_data.get("Node Type") == "RegionalUnit"
                    and src_data.get("Use Type") == "Unit"):
                results.append(dict(src_data))
            for v in src_data.values():
                results.extend(_collect_regional_nodes(v, uid))
        elif isinstance(src_data, list):
            for item in src_data:
                results.extend(_collect_regional_nodes(item, uid))
        return results

    # Cache loaded source JSONs to avoid re-reading the same file.
    _src_cache: dict[str, dict] = {}

    def _load_src(fname: str) -> dict | None:
        if fname not in _src_cache:
            path = civ_json_dir / fname
            if not path.exists():
                return None
            try:
                with open(path, encoding="utf-8") as f:
                    _src_cache[fname] = json.load(f)
            except Exception:
                return None
        return _src_cache[fname]

    injected = 0
    STATUS_OK  = "ResearchedCompleted"
    STATUS_OFF = "NotAvailable"

    for uid in sorted(_OPT_IN_UNIT_NODE_SOURCES):
        if uid in existing_ids:
            continue  # already has a node
        if uid not in tree_units:
            continue  # civ doesn't have this unit

        for src_fname in _OPT_IN_UNIT_NODE_SOURCES[uid]:
            src_data = _load_src(src_fname)
            if src_data is None:
                continue
            nodes = _collect_regional_nodes(src_data, uid)
            if not nodes:
                continue
            for node in nodes:
                node["Node Status"] = STATUS_OK if uid in tree_units else STATUS_OFF
            data.setdefault("civ_techs_units", []).extend(nodes)
            existing_ids.add(uid)
            injected += len(nodes)
            break  # found in preferred source; stop trying fallbacks

    # The game's own units a tree "+" adds (added_lines.real_unit_lines: the
    # regional units cards used to unlock, the Genitour, the Chronicles Castle
    # units...): their node is copied from whichever shipped tree has one —
    # the owner civ's, where the unit is a UniqueUnit or RegionalUnit.  Taken
    # in as a RegionalUnit, so no later pass mistakes it for the civ's own
    # unique unit.  A unit no shipped tree draws gets no node.
    from added_lines import real_unit_lines
    wanted = [u for ids in real_unit_lines() for u in ids if u in tree_units and u not in existing_ids]
    if wanted:
        def _unit_nodes(src: dict, uid: int) -> list[dict]:
            return [dict(n) for key in ("civ_techs_units",) for n in src.get(key, [])
                    if n.get("Node ID") == uid and n.get("Use Type") == "Unit"]
        files = sorted(p.name for p in civ_json_dir.glob("*.json"))
        for uid in wanted:
            for fname in files:
                src = _load_src(fname)
                nodes = _unit_nodes(src, uid) if src else []
                if not nodes:
                    continue
                for node in nodes:
                    node["Node Status"] = STATUS_OK
                    if node.get("Node Type") == "UniqueUnit":
                        node["Node Type"] = "RegionalUnit"
                    if node.get("Link Node Type") == "UniqueUnit":
                        node["Link Node Type"] = "RegionalUnit"
                data.setdefault("civ_techs_units", []).extend(nodes[:1])
                existing_ids.add(uid)
                injected += 1
                break

    return injected


# ── Regional resource buildings in the in-game tech tree viewer ───────────────
#
# The Settlement, Folwark and Mule Cart each replace one or more of the standard
# resource camps and absorb their techs.  In the shipped CivTechTrees files only
# the civs that natively own one are laid out that way; every other civ's file
# has the three camps and no such node at all.  Since a custom civ can now pick
# any of them from any starting template, the reshape has to be applied to
# whichever civ's file the custom civ replaces — otherwise the F2 viewer shows a
# tech tree that doesn't match the civ the player is actually playing.
#
# Node ordering in these files is layout-independent (unlike the wizard's tree
# JSONs there are no grid coordinates — the game positions nodes from Building
# ID + Age ID), so injecting a node and repointing Building IDs is sufficient.
#
# The reverse direction matters just as much: a custom civ built on the Armenian,
# Georgian, Polish or a South American slot inherits a file whose camp techs hang
# off a building it can't build, so those get folded back onto the camps.
_FARM_NODE_ID = 50
# Which camp each absorbed tech belongs to when no regional building owns it.
# NOTE: these are TECH ids — several collide with unit ids in the same node list
# (13 is Heavy Plow as a Tech and Fishing Ship as a Unit, 279 is Stone Shaft
# Mining and Scorpion), so every lookup must filter on Use Type == "Tech".
_CAMP_TECH_HOME = {
    202: 562, 203: 562, 221: 562,        # Double-Bit Axe → Bow Saw → Two-Man Saw
    14: 68,   13: 68,   12: 68,          # Horse Collar → Heavy Plow → Crop Rotation
    1014: 68, 1013: 68, 1012: 68,        # ...a Pasture civ's (#162): Domestication → Transhumance
    55: 584,  182: 584, 278: 584, 279: 584,   # Gold / Stone Mining + shaft upgrades
}
# regional building id → what it replaces, where the Farm goes when it owns the
# Mill, and which shipped civ files to lift its node from.
_REGIONAL_CAMP_SWAPS = {
    2556: {"name": "Settlement", "replaces": (68, 562, 584), "farm": 50,
           "sources": ["MAPUCHE.json", "INCAS.json", "MUISCA.json", "TUPI.json"]},
    1734: {"name": "Folwark",    "replaces": (68,),          "farm": 1734,
           "sources": ["POLES.json"]},
    1808: {"name": "Mule Cart",  "replaces": (562, 584),     "farm": None,
           "sources": ["ARMENIANS.json", "GEORGIANS.json"]},
}
# Files to lift a standard camp node from when the replaced slot's file lacks one.
_CAMP_NODE_SOURCES = ["FRANKS.json", "BRITONS.json", "GOTHS.json"]


def _load_civ_json(civ_json_dir: Path, fname: str) -> dict | None:
    path = civ_json_dir / fname
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _inject_pasture_nodes(data: dict, building_ids: set, civ_json_dir: Path) -> int:
    """A Pasture civ (#162): the Khitans' Pasture node and their three Mill
    upgrades, added when this file has none.  The Farm and its upgrades stay,
    as the Khitans' own file keeps them, switched off by the tree."""
    from civ_appender import PASTURE, PASTURE_TECHS
    if PASTURE not in building_ids:
        return 0
    src = _load_civ_json(civ_json_dir, "KHITANS.json")
    if src is None:
        print("  WARNING: Pasture picked but KHITANS.json wasn't found; the F2 tech tree won't show it")
        return 0
    added = 0
    for key, ids in (("civ_techs_buildings", {PASTURE}), ("civ_techs_units", set(PASTURE_TECHS.values()))):
        mine = data.setdefault(key, [])
        have = {n.get("Node ID") for n in mine if n.get("Use Type") in ("Building", "Tech")}
        for n in src.get(key, []):
            if n.get("Node ID") in ids - have and n.get("Use Type") in ("Building", "Tech"):
                mine.append(dict(n))
                added += 1
    return added


# The civ-unique buildings the tree holds (2.8.0): each one's node comes from
# the file of a civ that has it.  The Harbor is in no file (the Malay reach it
# by a UT), so it takes the Dock's node, and the Dock's ships and techs move
# under it, as the Fortified Church takes the Monastery's.
_UNIQUE_BUILDING_FILES = {1251: "BULGARIANS.json", 1665: "SICILIANS.json",
                          1021: "PORTUGUESE.json", 1754: "INDIANS.json"}
_HARBOR_NODE = {"Name": "Harbor", "Node ID": 1189, "Building ID": 1189, "Picture Index": 56,
                "Name String ID": 14249, "Help String ID": 105249, "Node Type": "UniqueBuilding"}


def _inject_unique_buildings(data: dict, building_ids: set, civ_json_dir: Path) -> int:
    """The Krepost, Donjon, Feitoria and Caravanserai nodes for a tree that
    holds them, and the Harbor in the Dock's place."""
    if not building_ids:
        return 0                                # no tree: the slot's own file stands
    bldgs = data.setdefault("civ_techs_buildings", [])
    is_node = lambda n, bid: n.get("Node ID") == bid and n.get("Use Type") == "Building"   # noqa: E731
    changed = 0
    for bid, fname in _UNIQUE_BUILDING_FILES.items():
        if bid not in building_ids or any(is_node(n, bid) for n in bldgs):
            continue
        node = next((dict(n) for n in (_load_civ_json(civ_json_dir, fname) or {}).get("civ_techs_buildings", [])
                     if is_node(n, bid)), None)
        if node is None:
            print(f"  WARNING: no node for building {bid} in {fname}; the F2 tech tree won't show it")
            continue
        bldgs.append(node)
        changed += 1
    dock = next((n for n in bldgs if is_node(n, 45)), None)
    if 1189 in building_ids and dock is not None:
        dock.update(_HARBOR_NODE)
        for n in data.get("civ_techs_units", []):
            if n.get("Building ID") == 45:
                n["Building ID"] = 1189
                changed += 1
        changed += 1
    return changed


def _swap_monastery_church(data: dict, building_ids: set, civ_json_dir: Path) -> int:
    """The Fortified Church (#171) or the Monastery, whichever the tree holds:
    that one's node, with the other's Monk and techs moved under it (they name
    their building only by "Building ID"), and the other's node gone.  The
    Armenians' and Georgians' files have only the church, every other only the
    Monastery, so the missing node comes from ARMENIANS.json or BRITONS.json."""
    from civ_appender import FORTIFIED_CHURCH, MONASTERY
    if not building_ids:
        return 0                                # no tree: the slot's own file stands
    church = FORTIFIED_CHURCH in building_ids
    owner, other = (FORTIFIED_CHURCH, MONASTERY) if church else (MONASTERY, FORTIFIED_CHURCH)
    bldgs = data.setdefault("civ_techs_buildings", [])
    is_node = lambda n, bid: n.get("Node ID") == bid and n.get("Use Type") == "Building"   # noqa: E731
    changed = 0
    if not any(is_node(n, owner) for n in bldgs):
        src = _load_civ_json(civ_json_dir, "ARMENIANS.json" if church else "BRITONS.json") or {}
        node = next((dict(n) for n in src.get("civ_techs_buildings", []) if is_node(n, owner)), None)
        if node is None:
            print(f"  WARNING: no {'Fortified Church' if church else 'Monastery'} node found; "
                  "the F2 tech tree won't show it")
            return 0
        bldgs.append(node)
        changed += 1
    for n in data.get("civ_techs_units", []):
        if n.get("Building ID") == other:
            n["Building ID"] = owner
            changed += 1
    kept = [n for n in bldgs if not is_node(n, other)]
    changed += len(bldgs) - len(kept)
    bldgs[:] = kept
    return changed


def _apply_regional_camp_swaps(data: dict, building_ids: set,
                               civ_json_dir: Path) -> int:
    """
    Reshape a CivTechTrees JSON around whichever regional resource buildings the
    custom civ selected.

    Selected: inject the node if the file lacks one, and repoint the replaced
    camps' techs onto it.  Not selected: fold those techs back onto the Mill /
    Lumber Camp / Mining Camp and hide the regional building.

    Two can be active at once when they replace different camps (Folwark takes
    the Mill, Mule Cart takes the Lumber and Mining Camps).  Node Status for the
    camps themselves is left to the caller's tree-membership pass.  Returns the
    number of nodes changed.
    """
    unit_nodes = data.get("civ_techs_units", [])
    bldg_nodes = data.get("civ_techs_buildings", [])
    changed = 0

    def _building_node(node_id):
        return next((n for n in bldg_nodes
                     if n.get("Node ID") == node_id and n.get("Use Type") == "Building"),
                    None)

    def _camp_techs():
        for n in unit_nodes:
            if n.get("Use Type") == "Tech" and n.get("Node ID") in _CAMP_TECH_HOME:
                yield n

    active = [b for b in _REGIONAL_CAMP_SWAPS if b in building_ids]
    present = [b for b in _REGIONAL_CAMP_SWAPS if _building_node(b) is not None]
    if not active and not present:
        return 0   # ordinary civ, ordinary camps — nothing to do

    # Make sure every selected regional building has a node to hang techs off.
    for bid in list(active):
        if _building_node(bid) is not None:
            continue
        spec = _REGIONAL_CAMP_SWAPS[bid]
        node = None
        for fname in spec["sources"]:
            src = _load_civ_json(civ_json_dir, fname)
            if src is None:
                continue
            node = next((dict(n) for n in src.get("civ_techs_buildings", [])
                         if n.get("Node ID") == bid and n.get("Use Type") == "Building"), None)
            if node is not None:
                break
        if node is None:
            print(f"  WARNING: {spec['name']} selected but no source node found; "
                  "the F2 tech tree will not show it")
            active.remove(bid)
            continue
        node["Node Status"] = "ResearchedCompleted"
        bldg_nodes.append(node)
        changed += 1

    # Which regional building (if any) has taken over each camp.
    owner = {}
    for bid in active:
        for camp in _REGIONAL_CAMP_SWAPS[bid]["replaces"]:
            owner[camp] = bid

    # A camp that is about to receive techs needs a node to receive them onto.
    # POLES.json has no Mill node at all — the Folwark replaced it — so a custom
    # civ on that slot using the standard camps would otherwise end up with
    # Horse Collar and friends hanging off a building that isn't in the file.
    for camp in sorted(set(_CAMP_TECH_HOME.values())):
        if camp in owner or _building_node(camp) is not None:
            continue
        for fname in _CAMP_NODE_SOURCES:
            src = _load_civ_json(civ_json_dir, fname)
            if src is None:
                continue
            node = next((dict(n) for n in src.get("civ_techs_buildings", [])
                         if n.get("Node ID") == camp and n.get("Use Type") == "Building"), None)
            if node is None:
                continue
            node["Node Status"] = ("ResearchedCompleted" if camp in building_ids
                                   else "NotAvailable")
            bldg_nodes.append(node)
            changed += 1
            break

    # Repoint the absorbed techs, wherever they currently live.
    for node in _camp_techs():
        home = _CAMP_TECH_HOME[node["Node ID"]]
        target = owner.get(home, home)
        if node.get("Building ID") != target:
            node["Building ID"] = target
            changed += 1

    # The Farm hangs off whichever building owns the Mill.
    mill_owner = owner.get(68)
    farm_target = _REGIONAL_CAMP_SWAPS[mill_owner]["farm"] if mill_owner else 68
    if farm_target is None:
        farm_target = 68
    for node in bldg_nodes:
        if node.get("Node ID") != _FARM_NODE_ID or node.get("Use Type") != "Building":
            continue
        if node.get("Building ID") != farm_target:
            node["Building ID"] = farm_target
            changed += 1

    # Anything else an unselected regional building owned (the Mapuche
    # Skirmisher / Spearman duplicates, for instance) has no home now.  Drop it
    # when the same unit is listed under another building, otherwise just hide
    # it — never silently lose a unit from the viewer.
    emptied = {b for b in _REGIONAL_CAMP_SWAPS if b not in active}
    elsewhere = {n.get("Node ID") for n in unit_nodes
                 if n.get("Building ID") not in emptied}
    keep = []
    for node in unit_nodes:
        if node.get("Building ID") not in emptied:
            keep.append(node)
            continue
        if node.get("Node ID") in elsewhere:
            changed += 1
            continue   # duplicate — drop this copy
        node["Node Status"] = "NotAvailable"
        keep.append(node)
        changed += 1
    data["civ_techs_units"] = keep
    for node in bldg_nodes:
        if (node.get("Node ID") in emptied and node.get("Use Type") == "Building"
                and node.get("Node Status") != "NotAvailable"):
            node["Node Status"] = "NotAvailable"
            changed += 1

    return changed


def _patch_per_civ_techtree(civ_json_path: Path, civ_def: dict,
                             dat=None, slot: int | None = None,
                             civ_result: dict | None = None) -> bytes | None:
    """
    Patch a per-civ CivTechTrees JSON file (game's native format, one file per civ).

    The game reads CivTechTrees/{CIV_NAME}.json for the in-game tech tree viewer.
    Sets each node's "Node Status" based on civ_def tree arrays.  When dat+slot
    are provided, also re-targets the UniqueUnit node to the custom civ's UU
    (updates Node ID, Picture Index, Name/Help String IDs).  When civ_result is
    provided, also re-targets the Castle/Imperial UT Research nodes to the newly
    appended UT techs so the tech tree viewer shows the correct custom UTs.
    """
    try:
        with open(civ_json_path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"  WARNING: Could not read {civ_json_path.name}: {e}")
        return None

    unit_ids, building_ids, tech_ids = _tree_sets(civ_def)

    uu_unit_info: dict | None = None
    if dat is not None and slot is not None:
        uu_unit_info = _resolve_uu_info(civ_def, dat, slot, civ_result)

    STATUS_OK  = "ResearchedCompleted"
    STATUS_OFF = "NotAvailable"

    # Pre-scan: collect all UniqueUnit Node IDs so we can distinguish castle UU
    # nodes from upgrade-chain nodes (e.g. Hindustanis' Imperial Camel Rider has
    # Link ID=330 pointing to Heavy Camel Rider — NOT another UniqueUnit — and
    # should not be patched with the custom civ's castle UU).
    def _collect_uu_node_ids(obj: object) -> set[int]:
        ids: set[int] = set()
        if isinstance(obj, dict):
            if obj.get("Node Type") == "UniqueUnit":
                nid = obj.get("Node ID")
                if nid is not None:
                    ids.add(int(nid))
            for v in obj.values():
                ids |= _collect_uu_node_ids(v)
        elif isinstance(obj, list):
            for item in obj:
                ids |= _collect_uu_node_ids(item)
        return ids

    _all_uu_node_ids: set[int] = _collect_uu_node_ids(data)

    # Index UniqueUnit nodes in encounter order so we can assign regular/elite.
    _uu_node_counter: list[int] = [0]

    def _patch_uu_node(node: dict) -> None:
        """Retarget a UniqueUnit node to the custom civ's UU (regular or elite).

        Skips nodes whose original Link ID points to a non-UniqueUnit (these are
        upgrade-chain results like Imperial Camel Rider, not castle UU nodes).
        """
        if uu_unit_info is None:
            return
        orig_link = node.get("Link ID")
        if orig_link is not None and int(orig_link) > 0 and int(orig_link) not in _all_uu_node_ids:
            node["Node Status"] = STATUS_OFF  # upgrade-chain UU from replaced civ; hide it
            return
        idx = _uu_node_counter[0]
        _uu_node_counter[0] += 1

        if idx == 0:
            # Regular unit node.
            unit_id  = uu_unit_info["unit_id"]
            icon_id  = uu_unit_info["icon_id"]
            dll_name = uu_unit_info["dll_name"]
            name     = uu_unit_info["name"]
            node["Link ID"] = -1
        else:
            # Elite unit node — use the actual elite unit ID resolved from the upgrade tech.
            elite_id = uu_unit_info.get("elite_id", uu_unit_info["unit_id"])
            try:
                eu = dat.civs[slot].units[elite_id]
                icon_id  = eu.icon_id
                dll_name = eu.language_dll_name
            except (IndexError, AttributeError):
                icon_id  = uu_unit_info["icon_id"]
                dll_name = uu_unit_info["dll_name"]
            unit_id  = elite_id
            name     = f"Elite {uu_unit_info['name']}"
            node["Link ID"] = uu_unit_info["unit_id"]
            # Update Trigger Tech ID to our new allocated elite upgrade tech so
            # the tech-tree panel tracks the correct research state.
            if _km_uu_elite_tech_id >= 0:
                node["Trigger Tech ID"] = _km_uu_elite_tech_id

        node["Node ID"]        = unit_id
        node["Picture Index"]  = icon_id
        node["Name String ID"] = dll_name + 10000
        node["Help String ID"] = dll_name + 100000
        node["Name"]           = name
        # #179: no Elite upgrade, so its node is greyed as an unticked one is.
        node["Node Status"]    = (STATUS_OFF if idx and (civ_def.get("unique_unit") or {}).get("no_elite")
                                  else STATUS_OK)

    # The KM UU elite upgrade tech ID allocated by civ_appender for this civ.
    # Used to set Trigger Tech ID on the elite UniqueUnit node so the tech-tree
    # panel correctly tracks when the elite unit is unlocked.
    _km_uu_elite_tech_id = (civ_result or {}).get("km_uu_elite_tech_id", -1)
    # Mapping of template tech ID (civ=99) → newly allocated civ-specific tech ID
    # for all bonus-catalog techs. Used to retarget CivTechTrees nodes whose
    # Trigger Tech ID points at a template that was cloned for this civ
    # (e.g. Elite Caravel node trigger=597 → newly allocated tech 1625).
    _bonus_tech_map: dict[int, int] = (civ_result or {}).get("bonus_tech_map", {})

    # Unit IDs enabled by bonus techs — used to show non-Castle UniqueUnit nodes
    # (e.g. Caravel) that are unlocked via bonus rather than listed in tree[0].
    _bonus_enabled_units: set[int] = set()
    if dat is not None:
        for new_tid in _bonus_tech_map.values():
            if 0 <= new_tid < len(dat.techs):
                tech = dat.techs[new_tid]
                if 0 <= tech.effect_id < len(dat.effects):
                    for ec in dat.effects[tech.effect_id].effect_commands:
                        if ec.type == 2 and int(ec.b) != 0:   # EC_ENABLE show (b=1 or -1)
                            _bonus_enabled_units.add(int(ec.a))
                        elif ec.type == 3:                      # EC_UPGRADE → to unit b
                            _bonus_enabled_units.add(int(ec.b))

    # Pre-compute UT retargeting info from civ_result (if available).
    # Every tech the slot's civ had on the UT button (a retired one can share
    # it with the current, which is the one the F2 tree names).
    _cr = civ_result or {}
    _orig_castle_ut_tids = set(_cr.get("orig_castle_ut_tech_ids") or ()) | (
        {_cr["orig_castle_ut_tech_id"]} if _cr.get("orig_castle_ut_tech_id") is not None else set())
    _orig_imp_ut_tids = set(_cr.get("orig_imp_ut_tech_ids") or ()) | (
        {_cr["orig_imp_ut_tech_id"]} if _cr.get("orig_imp_ut_tech_id") is not None else set())
    _new_castle_ut_tid  = (civ_result or {}).get("castle_ut_tech_id")
    _new_imp_ut_tid     = (civ_result or {}).get("imp_ut_tech_id")
    _castle_ut_sid      = (civ_result or {}).get("castle_ut_sid")
    _imp_ut_sid         = (civ_result or {}).get("imp_ut_sid")
    _castle_ut_desc_sid = (civ_result or {}).get("castle_ut_desc_sid")
    _imp_ut_desc_sid    = (civ_result or {}).get("imp_ut_desc_sid")
    _castle_ut_name     = (civ_result or {}).get("castle_ut_name", "")
    _imp_ut_name        = (civ_result or {}).get("imp_ut_name", "")

    # The units the civ really has.  Another civ's unique unit can sit in the
    # tree (the editor offers them; Ionians, #66, ticked a dozen), and the
    # build ignores it — but the node used to stay lit, so replacing Goths
    # with such a tree left the Huskarl showing in F2.
    _present = (_civ_present_units(civ_def, dat, slot)
                if dat is not None and slot is not None else None)

    def patch_nodes(nodes: list) -> int:
        changed = 0
        for node in nodes:
            use_type  = node.get("Use Type", "")
            node_type = node.get("Node Type", "")
            node_id   = node.get("Node ID", -1)

            # Only patch Castle (Building 82) UniqueUnit nodes with the custom UU.
            # Non-Castle UniqueUnits (e.g. Caravel at Dock) have their Trigger Tech
            # ID updated via bonus_tech_map below and their status set via
            # _bonus_enabled_units — they must NOT be mangled by _patch_uu_node.
            if (node_type == "UniqueUnit" and uu_unit_info is not None
                    and node.get("Building ID") == 82):
                _patch_uu_node(node)
                changed += 1
                continue  # status already set inside _patch_uu_node

            # Retarget vanilla Castle/Imperial UT Research nodes to our new UT techs.
            # Point Name/Help string IDs directly at the UT's explicit name/
            # desc sids (civ_appender.CAMPAIGN_STRING_POOL) — NOT
            # sid+100000, an arithmetic offset that lands on an unverified,
            # almost certainly brand-new id (confirmed never working
            # in-game; see CAMPAIGN_STRING_POOL's docstring).
            # Viking Sagas retyped these nodes "Research" → "UniqueTech"; the
            # bundled pre-DLC trees still say "Research" (issue #46).
            if (use_type == "Tech" and node_type in ("Research", "UniqueTech")
                    and node.get("Building ID") == 82):
                if node_id in _orig_castle_ut_tids and _new_castle_ut_tid is not None:
                    node["Node ID"] = _new_castle_ut_tid
                    if _castle_ut_sid:
                        node["Name String ID"] = _castle_ut_sid
                        node["Help String ID"] = _castle_ut_desc_sid or _castle_ut_sid
                    if _castle_ut_name:
                        node["Name"] = _castle_ut_name
                    node["Node Status"] = STATUS_OK
                    changed += 1
                    continue
                if node_id in _orig_imp_ut_tids and _new_imp_ut_tid is not None:
                    node["Node ID"] = _new_imp_ut_tid
                    if _imp_ut_sid:
                        node["Name String ID"] = _imp_ut_sid
                        node["Help String ID"] = _imp_ut_desc_sid or _imp_ut_sid
                    if _imp_ut_name:
                        node["Name"] = _imp_ut_name
                    node["Node Status"] = STATUS_OK
                    changed += 1
                    continue

            # Retarget any node whose Trigger Tech ID points at a civ=99 bonus
            # template that was cloned for this civ (e.g. Elite Caravel trigger=597
            # → newly allocated civ-specific tech). Only updates the trigger; node
            # status is still governed by tree[2] membership below.
            trigger_tid = node.get("Trigger Tech ID")
            if trigger_tid is not None:
                trigger_int = int(trigger_tid)
                if trigger_int in _bonus_tech_map:
                    node["Trigger Tech ID"] = _bonus_tech_map[trigger_int]
                    changed += 1

            if use_type == "Building":
                ok = node_id in building_ids
            elif use_type == "Tech":
                ok = node_id in tech_ids
            else:
                # bonus-enabled units (e.g. Caravel via bonus 69) may not appear
                # in tree[0] but are still available; include them here.
                ok = node_id in unit_ids or node_id in _bonus_enabled_units
                if ok and node_type == "UniqueUnit" and _present is not None:
                    ok = node_id in _present
            current = node.get("Node Status", "")
            if not ok:
                if current != STATUS_OFF:
                    node["Node Status"] = STATUS_OFF
                    changed += 1
            else:
                if current == STATUS_OFF:
                    node["Node Status"] = STATUS_OK
                    changed += 1
        return changed

    # The Pasture (#162) and its Mill upgrades, lifted from the Khitans' file
    # before the status pass judges them by the tree.
    changed_p = _inject_pasture_nodes(data, building_ids, civ_json_path.parent)
    # The Fortified Church or the Monastery (#171), likewise.
    changed_p += _swap_monastery_church(data, building_ids, civ_json_path.parent)
    # The Krepost, Donjon, Feitoria, Caravanserai and Harbor (2.8.0), likewise.
    changed_p += _inject_unique_buildings(data, building_ids, civ_json_path.parent)

    # Before the status pass, so the retargeted nodes are judged as the new units.
    retargeted = _retarget_replaced_nodes(data, unit_ids, dat, slot, civ_json_path.parent)
    changed  = changed_p + retargeted + patch_nodes(data.get("civ_techs_buildings", []))
    changed += patch_nodes(data.get("civ_techs_units",     []))

    # Inject RegionalUnit nodes for opt-in units (Elephant Archer, Slinger,
    # Steppe Lancer, etc.) that are in tree_units but absent from this civ's
    # CivTechTrees JSON.  Without this they never appear in the F2 tech tree.
    injected = _inject_regional_unit_nodes(data, unit_ids, civ_json_path.parent)
    if injected:
        changed += injected
        print(f"  CivTechTrees/{civ_json_path.name}: {injected} regional unit nodes injected")

    # Reshape the resource-camp block around the Settlement / Folwark / Mule Cart.
    swapped = _apply_regional_camp_swaps(data, building_ids, civ_json_path.parent)
    if swapped:
        changed += swapped
        picked = [s["name"] for b, s in _REGIONAL_CAMP_SWAPS.items() if b in building_ids]
        print(f"  CivTechTrees/{civ_json_path.name}: resource camps → "
              f"{' + '.join(picked) or 'standard'} ({swapped} nodes)")

    # Units renamed on the tree page (civ_overrides._apply_unit_names) own a
    # pool id; point their nodes at it, as the Chronicles retarget does.
    renamed = (civ_result or {}).get("renamed_units") or {}
    if renamed:
        from civ_appender import _help_sid
        for key in ("civ_techs_units", "civ_techs_buildings"):
            for node in data.get(key, []):
                sid = renamed.get(node.get("Node ID")) if node.get("Use Type") == "Unit" else None
                if sid is not None:
                    node["Name String ID"] = sid
                    node["Help String ID"] = _help_sid(sid)
                    changed += 1

    # "Available from" (civ_overrides._apply_age_moves): the node moves age.
    for key, age in ((civ_result or {}).get("age_moves") or {}).items():
        kind, node_id = key.split(":")
        for node in data.get("civ_techs_units", []) + data.get("civ_techs_buildings", []):
            if node.get("Use Type") == kind and node.get("Node ID") == int(node_id):
                node["Age ID"] = age
                changed += 1

    # A replacement keeps the vanilla unit's node (its upgrade still triggers
    # it), showing ours: Savar where the Paladin was.
    for line in (civ_result or {}).get("added_lines") or []:
        if line.get("replaces") is None or dat is None:
            continue
        for node in data.get("civ_techs_units", []):
            if node.get("Node ID") == line["replaces"] and node.get("Use Type") == "Unit":
                node.update({"Name": line["names"][0], "Name String ID": line["sids"][0],
                             "Help String ID": line["sids"][0] + 100000,
                             "Picture Index": dat.civs[slot].units[line["units"][0]].icon_id})
                changed += 1
    added = _added_line_nodes(dat, slot, (civ_result or {}).get("added_lines") or [])
    # The second unique unit: a Castle line of its own (civ_appender._apply_second_uu).
    second = (civ_result or {}).get("second_uu")
    if second:
        n = 1 if second["elite_id"] == second["unit_id"] or (civ_def.get("second_uu") or {}).get("no_elite") else 2
        added += _added_line_nodes(dat, slot, [{
            "units": [second["unit_id"], second["elite_id"]][:n], "sids": second["sids"][:n],
            "names": second["names"][:n], "ages": [3, 4][:n],
            "techs": [second["make_avail"], second["elite_tech"]][:n], "building": 82}])
    if added:
        # A line added at the Monastery trains in the Fortified Church that
        # stands in for it (civ_schema.TRAINS_AS), and F2 hangs it there, as
        # the Georgians' Monk: a node under a building the tree doesn't draw
        # isn't shown at all.
        from civ_schema import TRAINS_AS
        drawn = {n.get("Node ID") for n in data.get("civ_techs_buildings", [])}
        for node in added:
            for stand_in, home in TRAINS_AS.items():
                if node["Building ID"] == home and home not in drawn and stand_in in drawn:
                    node["Building ID"] = stand_in
        data.setdefault("civ_techs_units", []).extend(added)
        changed += len(added)

    # The building upgrades (#141): Fortified Palisade Wall under the Palisade
    # Wall, needing Revetments at the Town Center, and the Fort Wall under it,
    # needing Fort Walls — the shape of the game's Fortified Wall nodes (155
    # under 117, tech 194 at the University).
    # Where each goes matters (qa_34: the game's viewer drew the Fortified
    # Palisade Wall over the Stone Wall when they came last).  The game
    # stacks consecutive wall nodes in one column, one age under another,
    # and starts a new column when the age goes back — the Palisade Wall's
    # after the Bombard Tower's.  So the City Wall follows the Fortified Wall
    # in its stack; the Fortified Palisade Wall comes after that stack, a
    # Feudal node after an Imperial one, in a column of its own; and the Fort
    # Wall follows it.
    nodes = data.setdefault("civ_techs_buildings", [])

    def _place(bu) -> int:
        ids = [n.get("Node ID") for n in nodes]
        if bu["from"] not in ids:
            return len(nodes)
        at = ids.index(bu["from"])
        if bu["from"] in {d["to"] for d in civ_result["building_upgrades"]} or bu["id"] == "city_walls":
            return at + 1
        while at + 1 < len(nodes) and nodes[at + 1].get("Node Type") == "BuildingNonTech" \
                and nodes[at + 1].get("Building in new column") is False:
            at += 1
        return at + 1

    for bu in (civ_result or {}).get("building_upgrades") or []:
        if dat is None:
            break
        to, tech = dat.civs[slot].units[bu["to"]], dat.techs[bu["tech"]]
        nodes.insert(_place(bu), {
            "Name": bu.get("name", "Fortified Palisade Wall"), "Node Type": "BuildingNonTech",
            "Link Node Type": "BuildingNonTech", "Draw Node Type": "Building", "Use Type": "Building",
            "Node Status": "ResearchRequired", "Name String ID": to.language_dll_name,
            "Age ID": bu["age"], "Building ID": bu["to"], "Building in new column": False,
            # The F2 tooltip is name+100000 (the game shows its +21000 hover
            # from it), as the game's own nodes: 155 Fortified Wall = 105204.
            "Building upgraded from ID": bu["from"], "Help String ID": to.language_dll_name + 100000,
            "Link ID": bu["from"], "Node ID": bu["to"], "Picture Index": to.icon_id,
            "Prerequisite IDs": [bu["tech"], 0, 0, 0, 0],
            "Prerequisite Types": ["Tech", "None", "None", "None", "None"]})
        data.setdefault("civ_techs_units", []).append({
            "Name": tech.name, "Node Type": "Research", "Link Node Type": "BuildingTech",
            "Draw Node Type": "UnitTech", "Use Type": "Tech", "Node Status": "ResearchedCompleted",
            "Name String ID": tech.language_dll_name, "Age ID": bu["age"], "Building ID": bu["at"],
            "Help String ID": tech.language_dll_name + 100000, "Node ID": bu["tech"], "Picture Index": tech.icon_id})
        changed += 2

    print(f"  CivTechTrees/{civ_json_path.name}: {changed} nodes updated")
    return json.dumps(data, separators=(",", ":")).encode("utf-8")


def _added_line_nodes(dat, slot, lines: list[dict]) -> list[dict]:
    """F2 nodes for the "+ Add Unit" lines (added_lines): tier 1 hangs off its
    building, each later tier off the one before, triggered by its upgrade —
    the shape of the Vietnamese Imperial Skirmisher's node.  The game lays the
    tree out from Age/Building/Link ID; there are no coordinates to find."""
    out: list[dict] = []
    if dat is None or slot is None:
        return out
    units = dat.civs[slot].units
    for line in lines:
        rep = line.get("replaces")
        # An extension's first tier hangs off the vanilla unit it upgrades from.
        frm = line.get("from")
        # A replacement's first tier is shown on the vanilla unit's node, and
        # its techs start with the hidden one and the renamed upgrade, so a
        # later tier's upgrade is techs[n + 1].
        techs = [None, *line["techs"][2:]] if rep is not None else line["techs"]
        for n, (uid, sid, age, tech) in enumerate(zip(line["units"], line["sids"], line["ages"], techs)):
            if rep is not None and n == 0:
                continue
            if rep is not None:
                kind, link = "UnitUpgrade", "UnitUpgrade"
            elif frm is not None:
                kind, link = "UnitUpgrade", ("UnitUpgrade" if n or line.get("from_is_upgrade") else "Unit")
            else:
                kind = "Unit" if n == 0 else "UnitUpgrade"
                link = "BuildingTech" if n == 0 else ("Unit" if n == 1 else "UnitUpgrade")
            node = {"Name": line["names"][n],
                    "Node Type": kind,
                    "Link Node Type": link,
                    "Draw Node Type": "UnitTech", "Use Type": "Unit",
                    "Node Status": "ResearchedCompleted", "Name String ID": sid,
                    "Age ID": age, "Building ID": line["building"], "Help String ID": sid + 100000,
                    "Node ID": uid, "Picture Index": units[uid].icon_id, "Trigger Tech ID": tech}
            if n == 1 and rep is not None:
                node["Link ID"] = rep              # the vanilla node showing tier 1
            elif n:
                node["Link ID"] = line["units"][n - 1]
            elif frm is not None:
                node["Link ID"] = frm
            out.append(node)
    return out


def _generate_civilizations_json(dat, replaced_index: int | None,
                                  civ_def: dict, ui_civ_name: str,
                                  name_string_id: int,
                                  base_civs_json_path: Path | None) -> bytes:
    """
    Generate a civilizations.json whose entry count exactly matches dat's civ count.

    AoE2 DE requires the mod to supply a civilizations.json when the DAT has a
    different civ count than the vanilla installation.  The entries are positional
    (index 0 = Gaia, index 1 = Britons, …) so we build from a base file and patch
    the replaced slot, then append stubs for any extra civs (KM custom civs).
    """
    base_entries: list[dict] = []
    if base_civs_json_path and base_civs_json_path.exists():
        with open(base_civs_json_path, encoding="utf-8") as f:
            base_entries = json.load(f).get("civilization_list", [])

    fn    = _civ_file_name(ui_civ_name)
    alias = civ_def.get("alias", "Custom Civ")

    # Only emit entries for civs that have a base entry (vanilla civs 0-45).
    # KM custom civs (46+) are omitted — the game accepts a shorter civs.json
    # as long as it's present and the described civs are valid.  (The Wololo
    # mod ships the same 46-entry file with its 57-civ DAT without DLC errors.)
    civ_list = []
    for i, civ in enumerate(dat.civs):
        if i >= len(base_entries):
            break  # stop at the last vanilla entry; omit KM-custom civs

        entry = dict(base_entries[i])  # copy vanilla entry

        if i == replaced_index:
            # Only patch the fields needed to display the custom name.
            # data_name, tech_tree_name, unique_unit_image_paths, and image
            # paths are left at their vanilla values intentionally:
            #   - data_name: game looks up resource files (AI, sound) by this key
            #   - unique_unit_image_paths: game crashes on null dereference if absent
            #   - tech_tree_name: must stay "SARACENS" so game loads SARACENS.json
            entry["internal_name"]  = alias
            entry["name_string_id"] = name_string_id

        civ_list.append(entry)

    return json.dumps({"civilization_list": civ_list},
                      separators=(",", ":")).encode("utf-8")


def _build_data_zip(dat, techtree_bytes: bytes | None = None,
                    civ_file_name: str = "", flag_png: bytes | None = None,
                    civs_json_bytes: bytes | None = None,
                    per_civ_techtree: tuple[str, bytes] | None = None) -> bytes:
    """Write the modified DAT (and optionally civTechTrees.json) into the data zip.

    Also mirrors the civ_techtree button PNGs into the data zip.  AoE2 DE loads
    the in-game civ icon from the data mod side (resources/_common/wpfg/...) in
    addition to the UI mod side, so both zips need the same images.

    per_civ_techtree — (filename, bytes) tuple for the per-civ CivTechTrees JSON,
                       e.g. ("SARACENS.json", b"...").  Goes into
                       resources/_common/dat/CivTechTrees/.
    """
    import dat_lazy
    dat_bytes = dat_lazy.save_bytes(dat)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # The DAT is already raw-deflated (dat_lazy.save_bytes), so deflating it
        # again costs ~1s for no size gain: store it as is.
        zf.writestr("resources/_common/dat/empires2_x2_p1.dat", dat_bytes,
                    compress_type=zipfile.ZIP_STORED)
        if techtree_bytes is not None:
            zf.writestr("resources/_common/dat/civTechTrees.json", techtree_bytes)
        if civs_json_bytes is not None:
            zf.writestr("resources/_common/dat/civilizations.json", civs_json_bytes)
        if per_civ_techtree is not None:
            pct_name, pct_bytes = per_civ_techtree
            zf.writestr(f"resources/_common/dat/CivTechTrees/{pct_name}", pct_bytes)
        if flag_png and civ_file_name:
            fn = civ_file_name
            for variant in ("", "_hover", "_pressed"):
                fname = f"menu_techtree_{fn}{variant}.png"
                zf.writestr(
                    f"resources/_common/wpfg/resources/civ_techtree/{fname}",
                    flag_png,
                )
    return buf.getvalue()


# DAT internal names that don't match civTechTrees.json civ_id by simple uppercasing.
# Maps lowercase DAT name → canonical civTechTrees civ_id (uppercase).
_DAT_TO_TECHTREE_ID: dict[str, str] = {
    "british":     "BRITONS",
    "french":      "FRANKS",
    "byzantine":   "BYZANTINES",
    "mayan":       "MAYA",
    "magyars":     "MAGYAR",      # KM_TECHTREE_ORDER uses plural; lookup key is singular
    "hindustanis": "INDIANS",     # DAT renamed civ; file is still INDIANS.json + indians.png
}


# ── The live civ roster ──────────────────────────────────────────────────────
# KM_TECHTREE_ORDER and _DAT_TO_TECHTREE_ID above are a frozen snapshot of the
# roster, and every DLC makes them a little more wrong.  Viking Sagas took the
# game from 60 civs to 63; the list still had 59, so Saxons, Varangians and
# Danes resolved to index None and a civ replacing one of them wrote its name
# over **Britons** (sid 10271, the fallback).
#
# The user's own `civilizations.json` already carries everything we hardcode —
# `internal_name`, `tech_tree_name` (the CivTechTrees filename), and
# `name_string_id` outright, so even the `10271 + index` arithmetic becomes a
# lookup.  Reading it means the app tracks a DLC the day it lands, which is the
# whole premise of reading the player's live files rather than shipping a copy.
#
# It also fixes a bug the snapshot had already drifted into: `_DAT_TO_TECHTREE_ID`
# maps Mayan → `MAYA`, but the shipped file is **MAYANS.json**.  The per-civ
# tech-tree patch is guarded by `if per_civ_path.exists()`, so replacing the
# Mayans silently shipped an unpatched tech tree.  `tech_tree_name` says MAYANS.
_ROSTER_CACHE: dict[str, list[dict]] = {}


def civ_roster(dat_path: str | Path | None = None) -> list[dict]:
    """One entry per DAT civ slot: {name, techtree_id, name_sid}.

    Reads the `civilizations.json` beside the player's DAT; without one it
    synthesises from KM_TECHTREE_ORDER, so a missing or unreadable file degrades
    instead of breaking the build (the wizard then says the list is not the
    game's).  No bundled copy since 2026-10-21, so with no path given it looks
    for the player's game, as the bundled copy used to stand in for.
    """
    if not dat_path:
        import dat_reader
        dat_path = dat_reader.last_loaded or dat_reader.find_game_dat()
    key = str(dat_path or "")
    if key in _ROSTER_CACHE:
        return _ROSTER_CACHE[key]

    candidates: list[Path] = []
    if dat_path:
        found = _find_adjacent_json(Path(dat_path), "civilizations.json")
        if found:
            candidates.append(found)

    roster: list[dict] = []
    for path in candidates:
        try:
            entries = json.loads(path.read_text(encoding="utf-8"))["civilization_list"]
        except (OSError, json.JSONDecodeError, KeyError, TypeError):
            continue
        roster = [
            {"name":        e.get("internal_name", ""),
             "techtree_id": (e.get("tech_tree_name") or
                             e.get("internal_name", "").upper().replace(" ", "_")),
             "name_sid":    e.get("name_string_id"),
             # Carried so the wizard can filter Chronicles civs (era
             # "antiquity") without opening civilizations.json a second time.
             "era":         e.get("era", "base")}
            for e in entries
        ]
        break

    if not roster:
        # Last resort: the frozen list.  Slot 0 is Gaia, which the list omits.
        roster = [{"name": "Gaia", "techtree_id": "GAIA", "name_sid": 10102,
                   "era": "base"}]
        roster += [{"name": n, "techtree_id": _DAT_TO_TECHTREE_ID.get(
                        n.lower().replace(" ", "_"), n.upper().replace(" ", "_")),
                    "name_sid": 10271 + i, "era": "base"}
                   for i, n in enumerate(KM_TECHTREE_ORDER)]

    _ROSTER_CACHE[key] = roster
    return roster


def civ_slot_info(slot: int, dat_path: str | Path | None = None) -> dict | None:
    """Roster entry for a DAT civ slot, or None if the slot is off the end."""
    roster = civ_roster(dat_path)
    return roster[slot] if 0 <= slot < len(roster) else None


def _canonical_techtree_id(civ_name: str, dat_path: str | Path | None = None,
                           slot: int | None = None) -> str:
    """Map a raw DAT civ name to the civTechTrees.json civ_id (uppercase).

    Pass `slot` whenever the caller has it — it is the only reliable key.  The
    DAT and civilizations.json disagree on several names (DAT "Mayan" vs
    "Mayans", "British" vs "Britons", "French" vs "Franks"), but **entry N of
    civilizations.json is DAT slot N**, so indexing sidesteps the whole problem.
    Name matching stays as the fallback for callers that only have a name.
    """
    if slot is not None:
        entry = civ_slot_info(slot, dat_path)
        if entry and entry["techtree_id"]:
            return entry["techtree_id"]
    key = civ_name.lower().replace(" ", "_")
    for entry in civ_roster(dat_path):
        if entry["name"].lower().replace(" ", "_") == key and entry["techtree_id"]:
            return entry["techtree_id"]
    return _DAT_TO_TECHTREE_ID.get(key, civ_name.upper().replace(" ", "_"))


def civ_name_sid(civ_name: str, dat_path: str | Path | None = None,
                 slot: int | None = None) -> int | None:
    """The civ-picker name string id for a vanilla civ, or None if unknown.

    Replaces the `10271 + _civ_techtree_index(name)` arithmetic: the roster
    carries `name_string_id` outright, so a DLC that appends civs works with no
    code change (Saxons 10330, Varangians 10331, Danes 10332).
    """
    if slot is not None:
        entry = civ_slot_info(slot, dat_path)
        if entry and entry["name_sid"] is not None:
            return entry["name_sid"]
    key = civ_name.lower().replace(" ", "_")
    canon = _canonical_techtree_id(civ_name, dat_path)
    for entry in civ_roster(dat_path):
        if entry["name_sid"] is None:
            continue
        if (entry["name"].lower().replace(" ", "_") == key
                or entry["techtree_id"] == canon):
            return entry["name_sid"]
    idx = _civ_techtree_index(civ_name)
    return 10271 + idx if idx is not None else None


def _civ_techtree_index(civ_name: str) -> int | None:
    """
    Return the 0-based index of this civ in civTechTrees.json, or None.
    The KM name-string formula is: 10271 + civTechTrees_index.
    civ_name should be the vanilla civ name (e.g. 'Saracens').

    Superseded by civ_name_sid(), which reads the roster instead of this frozen
    list; kept as its fallback and for callers that genuinely want an index.
    """
    # Build lookup by canonical civTechTrees ID → index.
    lookup: dict[str, int] = {name.upper(): i for i, name in enumerate(KM_TECHTREE_ORDER)}
    # Extra aliases for names that differ between dat, user input, and KM_TECHTREE_ORDER.
    lookup["INCAS"]    = lookup["INCA"]    # dat uses "Incas"; list uses "Inca"
    lookup["MAGYAR"]   = lookup["MAGYARS"] # dat uses "Magyars"; civTechTrees uses "Magyar"
    lookup["MAYANS"]   = lookup["MAYA"]    # historical alias; also matches old KM naming
    lookup["INDIANS"]  = lookup["HINDUSTANIS"]  # historical alias pre-rename
    return lookup.get(_canonical_techtree_id(civ_name))


def write_mod_zip(dat, civ_def: dict, ui_civ_name: str,
                  name_string_id: int, out_path: Path, prefix: str,
                  techtree_bytes: bytes | None = None,
                  replaced_index: int | None = None,
                  base_civs_json_path: Path | None = None,
                  per_civ_techtree: tuple[str, bytes] | None = None) -> None:
    """
    Package the modified DAT + UI assets into the ageofempires.com mod zip:
        {prefix}.zip
        ├── {prefix}-data.zip   (DAT + civTechTrees.json + civilizations.json + PNGs)
        └── {prefix}-ui.zip     (emblems, buttons, AI stubs, strings)
    """
    fn       = _civ_file_name(ui_civ_name)
    flag_png = _decode_flag(civ_def)
    # civilizations.json: only needed when the DAT civ count differs from vanilla
    # (i.e. append mode).  In replace mode the count stays at 60 so the game uses
    # whichever civs.json the higher-priority mod provides — including the /aoe2
    # Wololo Warlords mod's version.  Emitting our own civs.json in replace mode
    # would override all other mods' UU icon paths, breaking every civ's portrait.
    civs_json_bytes = None
    if replaced_index is None:   # append mode only
        civs_json_bytes = _generate_civilizations_json(
            dat, replaced_index, civ_def, ui_civ_name, name_string_id, base_civs_json_path
        )
    data_zip = _build_data_zip(dat, techtree_bytes,
                               civ_file_name=fn, flag_png=flag_png,
                               civs_json_bytes=civs_json_bytes,
                               per_civ_techtree=per_civ_techtree)
    ui_zip   = _build_ui_zip(civ_def, ui_civ_name, name_string_id)

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as outer:
        outer.writestr(f"{prefix}-data.zip", data_zip)
        outer.writestr(f"{prefix}-ui.zip",   ui_zip)

    size_mb = out_path.stat().st_size / 1024 / 1024
    print(f"  → {out_path}  ({size_mb:.1f} MB)")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build an AoE2 DE custom civ mod from a JSON definition."
    )
    parser.add_argument("civ_json",
                        help="Path to civ definition JSON (KM format or native)")
    parser.add_argument("--dat",
                        help="Path to game empires2_x2_p1.dat (auto-detected if omitted)")
    parser.add_argument("--replace",
                        metavar="VANILLA_CIV",
                        help="Overwrite this vanilla civ's slot (e.g. 'saracens')")
    parser.add_argument("--techtree",
                        metavar="PATH",
                        help="Path to civTechTrees.json (auto-detected if omitted)")
    parser.add_argument("--out",
                        help="Output zip filename (defaults to <alias>.zip)")
    args = parser.parse_args()

    # ── Load DAT ──────────────────────────────────────────────────────────────
    dat_path = Path(args.dat) if args.dat else find_game_dat()
    if not dat_path:
        print("ERROR: Could not auto-detect game DAT. Use --dat /path/to/empires2_x2_p1.dat")
        sys.exit(1)
    print(f"Loading DAT: {dat_path}")
    dat  = load_dat(dat_path)
    info = dat_info(dat)
    print(f"  {info['num_civs']} civs, {info['num_units_per_civ']} units/civ, "
          f"{info['num_techs']} techs, {info['num_effects']} effects")

    # ── Load civ definition ────────────────────────────────────────────────────
    civ_path = Path(args.civ_json)
    if not civ_path.exists():
        print(f"ERROR: Civ JSON not found: {civ_path}")
        sys.exit(1)
    with open(civ_path, encoding="utf-8") as f:
        civ_def = json.load(f)
    alias = civ_def.get("alias", "Custom Civ")
    print(f"Civ definition: {alias!r}")

    # ── Resolve replace slot ───────────────────────────────────────────────────
    target_slot     = None
    ui_civ_name     = alias   # default: custom name for UI files (append mode)
    name_string_id  = 10271   # fallback; overridden below for replace mode

    if args.replace:
        target_slot = _find_civ_slot(dat, args.replace)
        if target_slot is None:
            names = [c.name for c in dat.civs]
            print(f"ERROR: No civ named {args.replace!r} found in DAT.")
            print(f"  Available civs: {', '.join(names)}")
            sys.exit(1)
        ui_civ_name = dat.civs[target_slot].name  # vanilla civ name for UI filenames
        print(f"  Replacing slot {target_slot}: {ui_civ_name!r}")

        tt_idx = _civ_techtree_index(ui_civ_name)
        if tt_idx is not None:
            name_string_id = 10271 + tt_idx
            print(f"  civTechTrees index {tt_idx} → name string ID {name_string_id}")
        else:
            print(f"  WARNING: {ui_civ_name!r} not in known techtree order; "
                  f"name string ID defaulting to {name_string_id}")

    # ── Apply civ ─────────────────────────────────────────────────────────────
    civ_result = apply_civ(dat, civ_def, target_slot=target_slot)
    civ_index  = civ_result["civ_index"]
    total      = len(dat.civs)
    print(f"  Output: {total} civs total (custom civ at index {civ_index})")

    # ── Patch civTechTrees.json display (replace mode only) ───────────────────
    techtree_bytes = None
    if args.replace and ui_civ_name:
        tt_path = (Path(args.techtree) if args.techtree
                   else _find_techtree_json(dat_path))
        if tt_path and tt_path.exists():
            print(f"Patching civTechTrees.json: {tt_path}")
            techtree_bytes = _patch_techtree_json(tt_path, ui_civ_name, civ_def)
        else:
            print("  WARNING: civTechTrees.json not found — tech tree display will use vanilla layout")

    # ── Locate base civilizations.json for generating the required file ──────
    base_civs_json = _find_adjacent_json(dat_path, "civilizations.json")

    # ── Patch per-civ CivTechTrees JSON (replace mode only) ──────────────────
    per_civ_techtree: tuple[str, bytes] | None = None
    if args.replace and target_slot is not None:
        ct_folder = _find_civ_techtrees_folder(dat_path)
        if ct_folder:
            # Get the vanilla tech_tree_name from base civs.json (e.g. "SARACENS").
            # Fall back to uppercased civ name if unavailable.
            vanilla_tt_name = _canonical_techtree_id(ui_civ_name)
            if base_civs_json and base_civs_json.exists():
                try:
                    with open(base_civs_json, encoding="utf-8") as f:
                        base_entries = json.load(f).get("civilization_list", [])
                    if target_slot < len(base_entries):
                        vanilla_tt_name = base_entries[target_slot].get(
                            "tech_tree_name", vanilla_tt_name
                        )
                except Exception:
                    pass
            per_civ_path = ct_folder / f"{vanilla_tt_name}.json"
            if per_civ_path.exists():
                print(f"Patching CivTechTrees/{vanilla_tt_name}.json")
                patched = _patch_per_civ_techtree(
                    per_civ_path, civ_def, dat, target_slot, civ_result=civ_result
                )
                if patched is not None:
                    per_civ_techtree = (f"{vanilla_tt_name}.json", patched)
            else:
                print(f"  WARNING: CivTechTrees/{vanilla_tt_name}.json not found "
                      f"in {ct_folder}")
        else:
            print("  WARNING: CivTechTrees/ folder not found — "
                  "per-civ tech tree not patched")

    # ── Package mod zip ───────────────────────────────────────────────────────
    safe_alias = alias.replace(" ", "_").lower()
    out_path   = Path(args.out) if args.out else Path(f"{safe_alias}.zip")
    print(f"Packaging → {out_path}")
    write_mod_zip(dat, civ_def, ui_civ_name, name_string_id, out_path,
                  prefix=safe_alias, techtree_bytes=techtree_bytes,
                  replaced_index=target_slot, base_civs_json_path=base_civs_json,
                  per_civ_techtree=per_civ_techtree)
    print("Done.")


if __name__ == "__main__":
    main()
