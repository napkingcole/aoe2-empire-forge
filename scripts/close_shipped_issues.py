"""Close the GitHub issues already shipped in a v2.8.0 preview, with a comment.

    GH_TOKEN=<token with Issues: write> python3 scripts/close_shipped_issues.py [--dry-run]

One-off (2026-12-11 triage).  Stdlib only.
"""
import json
import os
import sys
import urllib.request

REPO = "napkingcole/aoe2-empire-forge"
P3, P4 = "v2.8.0-preview.3", "v2.8.0-preview.4"
SHIPPED = {
    133: (P3, "Damage over time (poison/bleed/burn) and slow-on-hit, as custom cards and unique unit traits."),
    134: (P3, "Any land unit can be the starting scout (scene picker → \"Any unit…\")."),
    135: (P3, "Minimum range is a unit value in the tech tree editor."),
    137: (P3, "Charge attacks and defensive charges (dodge) on any unit, not just the unique unit."),
    138: (P3, "Damage reflection as a unit value and a custom card (melee only — the engine has no pierce variant)."),
    139: (P3, "Monk line: range, conversion resistance / immunity, and a Monk look per tier."),
    140: (P3, "Blast cards no longer damage trees, resources or allies."),
    141: (P4, "Revetments (Fortified Palisade Wall) and Fort Walls in the tree."),
    142: (P3, "Cuman Mercenaries train the finished unique unit, look and stats included."),
    143: (P3, "War Chariot (and other two-mode units) keep their tier's form after switching."),
    144: (P3, "Custom cards and tree nodes can wait on a researched technology (\"Also needs\")."),
    145: (P3, "Chronicles versions (Bowman etc.) can be picked as their own unit lines."),
    146: (P3, "Building Age Art: keep a building set's look from a chosen age."),
    147: (P3, "Custom unique unit strings moved off the lobby's string ids."),
    148: (P4, "Attack delay is a unit stat in the tree, and a civ bonus / team bonus / unique tech effect."),
    149: (P3, "Tree \"Available from\" moves are listed as one civ bonus line in game (per-move opt-out)."),
    150: (P3, "Your Units page: save, export and import lines, line changes and unique units."),
    151: (P3, "Chronicles units (Hippeus etc.) are in the appearance pickers."),
    153: (P3, "The civ view shows customised and renamed units."),
    154: (P3, "Lines added to the Monastery count as Monks for Monk upgrades and bonuses."),
    155: (P3, "Second-form stats (Ratha, Immortal…) are editable."),
    156: (P3, "Gastraphetoros fires its crossbow bolt, not a bullet."),
    157: (P4, "Trade Cart, Trade Cog, Transport and Fishing Ship looks follow the architecture set or can be picked."),
    158: (P4, "Stored dodges on a defensive charge are editable."),
    159: (P4, "A look can be one civ's version of a unit, and ranged units share looks (Gastraphetoros included)."),
    160: (P4, "+X per age reached on tree units, added-line tiers and the unique unit."),
    161: (P4, "Added lines can wait for a technology."),
    163: (P4, "Gunpowder technologies cheaper is available as a card."),
    164: (P4, "No drop-off needed, for any villager job, as a card effect."),
    165: (P4, "Any building can be made a drop-off site from its tree panel."),
    167: (P4, "Aura trait for the unique unit under Advanced Traits."),
    170: (P4, "Auras can target enemy units (debuffs), on cards and the unique unit."),
}


def call(method, path, token, body=None):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}{path}", method=method,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return r.status


def main():
    dry = "--dry-run" in sys.argv
    token = os.environ.get("GH_TOKEN", "")
    if not token and not dry:
        sys.exit("Set GH_TOKEN (a token with Issues: write on the repo).")
    for n, (tag, what) in sorted(SHIPPED.items()):
        msg = f"Shipped in **{tag}**: {what}\n\nClosing — please reopen or comment if it doesn't work for you."
        if dry:
            print(f"#{n}: {msg.splitlines()[0]}")
            continue
        call("POST", f"/issues/{n}/comments", token, {"body": msg})
        call("PATCH", f"/issues/{n}", token, {"state": "closed", "state_reason": "completed"})
        print(f"closed #{n}")


if __name__ == "__main__":
    main()
