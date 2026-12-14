"""Close the GitHub issues shipped in a v2.8.0 preview, with a comment; answer others.

    GH_TOKEN=<token with Issues: write> python3 scripts/close_shipped_issues.py [--dry-run]

One-off (2026-12-11 triage).  Stdlib only.
"""
import json
import os
import sys
import urllib.request

REPO = "napkingcole/aoe2-empire-forge"
P6 = "v2.8.0-preview.6"
# The 2026-12-13 batch (the preview.3/4 one is in git history: all closed).
SHIPPED = {
    136: (P6, "The Scout Cavalry can wear any cavalry look, not only its own civ versions."),
    168: (P6, "High ground on the Civilization tab: more damage from higher ground, less damage taken on it or from it, "
              "as the Tatars, Georgians and Macedonians have it. The game only has these as player-wide values "
              "(no per-unit field), and nothing in the engine changes speed with elevation, so that part can't be done."),
    176: (P6, "Unticking Stone Walls now removes them even when Gates stay (the two share one tech in the game)."),
    177: (P6, "Heroes: range, rate of fire, accuracy and line of sight are editable, with HP, speed, attack and armour."),
    179: (P6, "\"No Elite upgrade\" for either unique unit (or Shift-click the Elite in the tree). Non-unique lines at "
              "the Castle were already possible: the Castle's \"+ Add Unit\" takes any unit beside the unique unit."),
    180: (P6, "The Legionary upgrade works in the Romans' own slot (and 14 other regional upgrades with it)."),
    181: (P6, "Projectile speed is a unit value in the tech tree editor."),
    182: (P6, "A Town Center aura no longer counts four times (the TC's building parts carried it too)."),
    183: (P6, "The Turtle Ship, Caravel and Thirisadai are Dock nodes in the tech tree, and the Catapult Galleon, "
              "Dromon and Lou Chuan stand beside the Cannon Galleon. A Dock unique-unit slot is on the 2.9 list."),
    186: (P6, "The Fortified Church keeps the Monastery's added units, \"+\" slots and \"Also train at\"."),
    187: (P6, "Lautaro is sized as a Knight-sized horse for looks."),
    188: (P6, "The carry capacity card takes a percentage."),
    189: (P6, "Accuracy is a unit value in the tech tree editor."),
    190: (P6, "Duplicate and Save as copy in the custom bonus library."),
    191: (P6, "A farm food card: more food per Farm, as a percentage or a flat amount."),
    192: (P6, "A card: Incendiaries make Trade Cogs explode like Fire Ships."),
    193: (P6, "\"Vs injured %\" is a unit value (the Kona's and War Dog's bonus against wounded units); 0 removes it."),
    194: (P6, "Any land soldier can be given a building to build and repair (\"Builds\"), the Serjeant included: "
              "from the tree panel or the unique unit's."),
    196: (P6, "Cards for double Blacksmith armour on cavalry or archers."),
    198: (P6, "The Pagan Shrine and Shrine are Monastery looks."),
    200: (P6, "\"Keep its own projectile\" under a look of the other ranged kind."),
    201: (P6, "A unique tech's aura now takes the place of the unit's own of the same kind, stronger or weaker. "
              "Before, the two broke each other and the aura only affected the unit itself."),
}
# Answers: (comment, close as) — None leaves the issue open for a reply.
ANSWERS = {
    184: ("This is already possible: a custom bonus on a building (or \"Military buildings\") with the effect "
          "*work rate* makes it train and research faster, like the Goths' team bonus. Closing — reopen if it "
          "doesn't do what you need.", "completed"),
    169: ("Thanks! The game's AI has no Hand Cannoneer *line* to join: it trains the Hand Cannoneer on its own, "
         "so tiers added after it are for human players only. Adding a line to the AI's scripts is possible but "
         "risky (if the game doesn't accept the new line, the AI script stops loading), so we're leaving it as is.",
          "not_planned"),
    178: ("I can't reproduce this one: the Royal Lancer is an added tier, and it gets every effect that names the "
         "Steppe Lancer (I tried the Mongols' card, a custom card and Chemistry). Could you attach your civ file "
         "and say which buff doesn't reach it?", None),
    199: ("Which market or trade effects would you like? For example: Trade Cart/Cog speed or gold, market "
         "exchange rates, tribute fees. Specific ones help me check what the game supports.", None),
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
    for n, (msg, close) in sorted(ANSWERS.items()):
        if dry:
            print(f"#{n} ({close or 'stays open'}): {msg[:70]}")
            continue
        call("POST", f"/issues/{n}/comments", token, {"body": msg})
        if close:
            call("PATCH", f"/issues/{n}", token, {"state": "closed", "state_reason": close})
        print(f"answered #{n}" + (f", closed ({close})" if close else ""))


if __name__ == "__main__":
    main()
