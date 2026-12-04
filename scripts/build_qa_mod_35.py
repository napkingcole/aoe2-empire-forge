#!/usr/bin/env python3
"""The AI's Pastures (a Discord report): the game's AI script farms with
Pastures only in the Khitans' slot.  civ_overrides.patch_ai_pastures ships
AI (HD version).per with a block per slot.

  QA Herders (over Britons, Western European)
    Pastures in the Farm's place, from the tree.  An AI playing it must
    build Pastures and research its Mill upgrades.
  QA Farmers (over Khitans)
    The Khitans' slot with Farms.  An AI playing it must build Farms and
    research Horse Collar, Heavy Plow and Crop Rotation.

    venv/bin/python scripts/build_qa_mod_35.py [--chat]   # writes ignore/qa_35/
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_all                                            # noqa: E402
from build_qa_mod_branch import B, civ, preset, tree_from   # noqa: E402
from dat_reader import find_game_dat                        # noqa: E402
from retired_cards import TREE_VERSION                       # noqa: E402

OUT = ROOT / "ignore" / "qa_35"
HUSKARL = 2                                                  # km index
PASTURE, FARM = 1889, 50
FARM_TECHS, PASTURE_TECHS = (14, 13, 12), (1014, 1013, 1012)


def main() -> None:
    dat_path = find_game_dat()
    if dat_path is None:
        sys.exit("No game DAT found.")

    herders = tree_from("SPANISH.json")
    herders["buildings"] = [b for b in herders["buildings"] if b != FARM] + [PASTURE]
    herders["techs"] = [dict(zip(FARM_TECHS, PASTURE_TECHS)).get(t, t) for t in herders["techs"]]

    common = dict(tree_version=TREE_VERSION, bonuses=B(), castle_ut=preset(2, "castle"),
                  imperial_ut=preset(0, "imperial"), unique_unit={"km_idx": HUSKARL, "name": "", "description": ""})
    qa = [
        ("britons", civ("QA Herders", "Herders", architecture=2, tree=herders,
                        share_description="Test: an AI with Pastures in the Britons' slot farms with them.",
                        **common)),
        ("khitans", civ("QA Farmers", "Farmers", architecture=2, tree=tree_from("SPANISH.json"),
                        share_description="Test: an AI with Farms in the Khitans' slot farms with them.",
                        **common)),
    ]

    OUT.mkdir(parents=True, exist_ok=True)
    entries = []
    for replace, c in qa:
        f = OUT / f"{c['alias'].replace(' ', '_')}.civbuilder.json"
        f.write_text(json.dumps(c, indent=2) + "\n", encoding="utf-8")
        entries.append({"json": str(f), "replace": replace})
    cfg = OUT / "qa_mod_config.json"
    cfg.write_text(json.dumps({"mod_name": "QA 3.5", "prefix": "qa_35", "civs": entries}, indent=2),
                   encoding="utf-8")
    build_all.build_mod(cfg, Path(dat_path), OUT / "qa_35.zip")
    if "--chat" in sys.argv:                     # the diagnostics that found the UI mod (qa_35 round 3)
        add_ai_chat(OUT / "qa_35.zip")
    print(f"\nWrote {OUT / 'qa_35.zip'}.")


# QA only: the AIs say what they see, once each, ~20 s in (qa_35 round 2:
# still no Pastures, so which part fails?).  Appended to both patched scripts.
_CHAT = """
; ---- Empire Forge QA 3.5 diagnostics ----
(defrule (game-time > 20) => (chat-to-all "EF1 patched script loaded: SCRIPT") (disable-self))
#load-if-defined BRITON-CIV
(defrule (game-time > 22) => (chat-to-all "EF2 BRITON-CIV") (disable-self))
#end-if
#load-if-defined KHITANS-CIV
(defrule (game-time > 22) => (chat-to-all "EF2 KHITANS-CIV") (disable-self))
#end-if
(defrule (game-time > 24) => (up-chat-data-to-all "EF3 farm const = %d (1889 = Pasture, 50 = Farm)" c: farm) (disable-self))
(defrule (game-time > 26) (can-build 1889) => (chat-to-all "EF4 can build Pasture") (disable-self))
(defrule (game-time > 26) (can-build 50) => (chat-to-all "EF4 can build Farm") (disable-self))
(defrule (game-time > 28) => (up-chat-data-to-all "EF5 ri-horse-collar = %d" c: ri-horse-collar) (disable-self))
"""


_DIAG = {"customConstants.per": "Promi", "elite petersen constants.per2": "elite", "AI (HD version).per": "HD"}


def add_ai_chat(mod_zip: Path) -> None:
    """The patched AI scripts with the chat lines, in the data mod and (a
    copy) in the UI mod, each saying which: does the game read either?"""
    import io
    import zipfile
    outer = zipfile.ZipFile(mod_zip)
    files = {n: outer.read(n) for n in outer.namelist()}
    outer.close()

    def read(name):
        z = zipfile.ZipFile(io.BytesIO(files[name]))
        out = {n: z.read(n) for n in z.namelist()}
        z.close()
        return out

    def write(name, entries):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for n, data in entries.items():
                z.writestr(n, data)
        files[name] = buf.getvalue()

    data_name = next(n for n in files if n.endswith("-data.zip"))
    ui_name = next(n for n in files if n.endswith("-ui.zip"))
    data, ui = read(data_name), read(ui_name)
    scripts = {n: d for src in (data, ui) for n, d in src.items()
               if n.startswith("resources/_common/") and n.endswith((".per", ".per2")) and d}
    n = 0
    for name, body in scripts.items():
        tag = _DIAG.get(Path(name).name)
        data[name] = body + (_CHAT.replace("SCRIPT", f"{tag} via the data mod").encode("latin-1") if tag else b"")
        ui[name] = body + (_CHAT.replace("SCRIPT", f"{tag} via the UI mod").encode("latin-1") if tag else b"")
        n += bool(tag)
    write(data_name, data)
    write(ui_name, ui)
    with zipfile.ZipFile(mod_zip, "w", zipfile.ZIP_STORED) as z:
        for name, d in files.items():
            z.writestr(name, d)
    print(f"  QA: AI chat diagnostics in {n} script(s), {len(scripts)} file(s) in both mods")


if __name__ == "__main__":
    main()
