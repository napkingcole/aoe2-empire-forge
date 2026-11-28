"""The player's own units, kept outside any civ (#150) — the custom bonus
library's twin (custom_bonus.py "Library"), in the same folder.

An entry is one of two kinds:

  line   an added line from the tech tree editor — a new unit with its tiers,
         an upgrade after a game unit (`from`), or a unit in a game upgrade's
         place (`replaces`).  {"kind": "line", "name", "line": {...}}, the line
         as civ_schema.norm_added_lines keeps it, minus its civ-local id.
  edits  the changes made to one of the game's lines (the Knight line's stats,
         names, looks, upgrade prices).  {"kind": "edits", "name", "unit": the
         line's first unit, "unit_edits": {...}, "tech_edits": {...}}.
  uu     a unique unit from the wizard: the pool unit it starts from and the
         changes made to it, as the civ file keeps them (civ_schema.
         norm_second_uu).  {"kind": "uu", "name", "uu": {"km_idx", ...}}.  It
         goes back into either unique-unit slot, never into the tree: a UU is
         built by the unique-unit path (Castle button, elite tech, AI line),
         a line by the added-line path, and neither turns into the other.

A civ takes a COPY, as with cards: a shared civ file has to build on a machine
that has never seen the author's library.  The share format is the file shape,
so a download and the library file are interchangeable.
"""
from __future__ import annotations

import json

from civ_schema import norm_added_lines, norm_second_uu, norm_tech_edits, norm_unit_edits, norm_unit_name
from custom_bonus import data_dir, new_id

PACK_FORMAT = "empireforge_units_v1"
LIBRARY_FILE = "custom_units.json"
NAME_MAX = 40


def library_path():
    return data_dir() / LIBRARY_FILE


def _name(raw) -> str:
    return norm_unit_name(raw)[:NAME_MAX] if isinstance(raw, str) else ""


def normalize_entry(raw) -> dict | None:
    """One clean entry, or None when there's nothing usable in it."""
    if not isinstance(raw, dict):
        return None
    out: dict = {}
    if isinstance(raw.get("id"), str) and raw["id"].isalnum() and len(raw["id"]) <= 32:
        out["id"] = raw["id"]
    if raw.get("kind") == "line":
        lines = norm_added_lines([dict(raw.get("line") or {}, id=1)])
        if not lines:
            return None
        line = lines[0]
        del line["id"]
        name = _name(raw.get("name")) or line["tiers"][0].get("name") or ""
        out.update(kind="line", name=name, line=line)
        return out
    if raw.get("kind") == "edits":
        unit = raw.get("unit")
        if not isinstance(unit, int) or isinstance(unit, bool) or not 0 <= unit < 32768:
            return None
        ue = norm_unit_edits(raw.get("unit_edits"))
        te = norm_tech_edits(raw.get("tech_edits"))
        if not ue and not te:
            return None
        out.update(kind="edits", name=_name(raw.get("name")), unit=unit, unit_edits=ue, tech_edits=te)
        return out
    if raw.get("kind") == "uu":
        uu = norm_second_uu(raw.get("uu"))
        if uu is None or isinstance(raw["uu"].get("km_idx"), bool):
            return None
        if not uu["description"]:
            del uu["description"]
        out.update(kind="uu", name=_name(raw.get("name")) or uu["name"], uu=uu)
        return out
    return None


def normalize(raw_list) -> list[dict]:
    return [e for e in (normalize_entry(r) for r in (raw_list or [])) if e]


def pack(entries: list[dict]) -> dict:
    return {"format": PACK_FORMAT, "units": entries}


def unpack(data) -> list:
    """Raw entries from a pack, a bare list, or a single entry."""
    if isinstance(data, dict) and isinstance(data.get("units"), list):
        return data["units"]
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and data.get("kind") in ("line", "edits", "uu"):
        return [data]
    return []


def load_library() -> list[dict]:
    try:
        raw = json.loads(library_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = normalize(unpack(raw))
    for e in entries:
        e.setdefault("id", new_id())
    return entries


def save_library(entries: list[dict]) -> None:
    path = library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(pack(entries), indent=2), encoding="utf-8")
    tmp.replace(path)            # atomic: a crash mid-write never eats the library


def _same(a: dict, b: dict) -> bool:
    strip = lambda e: {k: v for k, v in e.items() if k != "id"}   # noqa: E731
    return strip(a) == strip(b)


def upsert(raw) -> dict | None:
    """Add or replace one entry by id.  Saving what's already there (same
    content under any id) returns that entry instead of a duplicate."""
    entry = normalize_entry(raw)
    if entry is None:
        return None
    lib = load_library()
    if "id" not in entry:
        twin = next((e for e in lib if _same(e, entry)), None)
        if twin:
            return twin
        entry["id"] = new_id()
    for i, e in enumerate(lib):
        if e["id"] == entry["id"]:
            lib[i] = entry
            break
    else:
        lib.append(entry)
    save_library(lib)
    return entry


def delete(entry_id: str) -> bool:
    lib = load_library()
    kept = [e for e in lib if e["id"] != entry_id]
    if len(kept) == len(lib):
        return False
    save_library(kept)
    return True


def import_entries(data) -> dict:
    """Merge a shared file into the library, as custom_bonus.import_cards: an
    entry already there is skipped, and an id that collides with a different
    entry gets a fresh one rather than overwriting the player's own."""
    raw = unpack(data)
    incoming = normalize(raw)
    lib = load_library()
    ids = {e["id"] for e in lib}
    added = skipped = 0
    for entry in incoming:
        if any(_same(entry, e) for e in lib):
            skipped += 1
            continue
        if entry.get("id") in ids or "id" not in entry:
            entry["id"] = new_id()
        lib.append(entry)
        ids.add(entry["id"])
        added += 1
    if added:
        save_library(lib)
    return {"added": added, "skipped": skipped, "invalid": len(raw) - len(incoming)}
