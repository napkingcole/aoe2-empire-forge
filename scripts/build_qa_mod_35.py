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

    venv/bin/python scripts/build_qa_mod_35.py   # writes ignore/qa_35/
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
    print(f"\nWrote {OUT / 'qa_35.zip'}.")


if __name__ == "__main__":
    main()
