<img src="docs/screenshots/logo_horizontal.png" width="435" alt="Empire Forge logo">

# A Civilization Builder for Age of Empires II: Definitive Edition

**Design custom civilizations for Age of Empires II: Definitive Edition and generate playable mods — no modding experience required!**

**Website:** [empireforge.app](https://empireforge.app) — download, guides, FAQ and changelog.

Empire Forge is a standalone civ builder. Name a civilization, pick its architecture and spoken language, shape its tech tree, choose bonuses or write your own, design two unique units and unique technologies — then combine it with other civs into a ready-to-install AoE2:DE mod.

It runs entirely on your own computer: launching it starts a small local server and opens your browser, and every build reads your actual installed game files fresh, rather than making assumptions about the game's data file that break the moment a new DLC is released.

> **Heads up:** Most bonuses and tech tree configurations are fully supported; a small number of exotic effects aren't implemented yet and are skipped rather than failing the build — see the in-app Known Limitations page for the current list. Found a bug? Report it on [Discord](https://discord.com/invite/cQ5x7bfxDB) or [GitHub Issues](https://github.com/napkingcole/aoe2-empire-forge/issues).

## Screenshots

**Identity & Appearance** — name your civ, set its tagline, and pick architecture, castle, wonder, Monastery, monk, villager, king, trade cart, waypoint flag, starting scout and spoken language, by clicking straight on the preview or with the menus.

<img src="docs/screenshots/identity.png" width="800" alt="Civilization identity and appearance step">

**Tech Tree Editor** — just like the in-game tech tree (credit to [Siege Engineers](https://siegeengineers.org/) for the tech tree). Click any unit, building or technology to edit it: stats, name, look, the age it arrives in, and where it trains. Shift-click to switch it on or off.

<img src="docs/screenshots/tech-tree.png" width="800" alt="Tech tree editor with a unit's stat panel open">

**Unique Units and the Game's Special Buildings** — two unique units at the Castle, edited tier by tier in the tree, with traits like Attack Ignores Armor, auras and charge attacks. The Krepost, Donjon, Harbor, Fortified Church, Feitoria, Caravanserai and Pastures go in the tree too.

<img src="docs/screenshots/unique-unit.png" width="800" alt="The Castle and Krepost with both unique units and an added unit line">

**Civilization Bonuses** — browse and filter the full bonus catalog by category, and click a card to select it.

<img src="docs/screenshots/bonuses.png" width="800" alt="Civilization bonus catalog">

**Custom Bonuses** — make your own cards when the catalog doesn't have one: pick targets, stack effects, and have them start at an age, grow each age, or wait for a building or tech. Auras, extra arrows, bonus damage, damage over time and more.

<img src="docs/screenshots/custom-bonus.png" width="800" alt="Custom bonus editor">

**Add a Unit** — give any building a new unit line: the game's regional units, Chronicles units, scenario units, heroes, or lines you saved in Your Units.

<img src="docs/screenshots/add-unit.png" width="800" alt="Add a unit picker">

**Use as many units as you'd like!** — when units share a training button, choose which one stays on page 1 and see both pages of each building before you build.

<img src="docs/screenshots/button-layout.png" width="800" alt="Button layout picker">

https://github.com/user-attachments/assets/c9f556fe-f30e-4c99-94f3-272ad41fb272

**Fully-Upgraded Stats** — see every unit as it would be in a Post-Imperial game, with each number broken down into the techs and bonuses that produce it.

<img src="docs/screenshots/stats.png" width="800" alt="Fully-upgraded stats">

**View Civ** — show off your civ on one page, laid out like the in-game civ card, and copy it as text or save it as an image.

<img src="docs/screenshots/view-civ.png" width="800" alt="View Civ card">

## Download

Get it from the [Microsoft Store](https://apps.microsoft.com/detail/9p1wpddqc203) (signed, updates automatically), or grab the latest `.exe` from the [Releases page](https://github.com/napkingcole/aoe2-empire-forge/releases) — no coding libraries or tools required.

**First launch (GitHub download):** since the `.exe` isn't code-signed, Windows SmartScreen will show a warning ([screenshot](docs/screenshots/smartscreen-warning.png)) the first time you run it. This is normal for small independent tools without a paid certificate — it doesn't mean anything is wrong. Click **More info**, then **Run anyway** ([screenshot](docs/screenshots/smartscreen-run-anyway.png)) to continue.

## How it works

1. **Build a Civ.** Step through the wizard — Identity, Tech Tree (where your unique units live), Civ Bonuses, Team Bonus, Castle UT, Imperial UT, Hero Unit, Review — or use **Convert KM Civ** to bring in an existing [KrakenMeister](https://krakenmeister.com/civbuilder) civ JSON and keep editing it from there. Save your civ as a `.civbuilder.json` file.
2. **Build a Mod.** Upload one or more saved civ files, point at your `empires2_x2_p1.dat` (auto-detected), assign each civ to the vanilla civ slot it should replace, and build. You get a `.zip` with two mod folders (`-data` and `-ui`) in a few seconds.
3. **Install.** Unzip both into your AoE2:DE `mods/local/` folder, make sure the UI mod is enabled in the in-game mod manager, and select your mod as the data mod when starting a skirmish. Both mods must be active together, or your civs will play correctly but show vanilla names and icons. The reverse also happens: if the civ selection screen shows your bonuses but the game plays the original civ (its buildings, voices, tech tree and unique unit), the data mod isn't selected for that game. Choose it in the lobby's Data Mod dropdown; in multiplayer the host picks it.

The in-app **How It Works** and **Known Limitations** pages have the full walkthrough and the current list of unsupported bonus effects.

## Going further: your own changes on top

Want something Empire Forge deliberately doesn't offer — villagers building rams, Outposts that explode? [docs/EXTENDING.md](docs/EXTENDING.md) shows how to add your own changes to a mod Empire Forge built, with a ready-to-run [template script](extend/post_build_template.py) and a brief for your AI code editor. It needs Python; Empire Forge itself never does.

## Working on Empire Forge

Want to run it from source, fix a bug or add a feature? [CONTRIBUTING.md](CONTRIBUTING.md) covers setup, tests and releases, and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) is a map of the code.

## Requirements

- Age of Empires II: Definitive Edition installed, from either Steam or the Microsoft Store / PC Game Pass — Empire Forge finds your game data automatically.
- That's it. No Python, no manual file editing, no third-party service.

## Why build this instead of using KrakenMeister's?

Short version: KrakenMeister's builder became stale once more and more DLCs were added, and stopped working altogether. Hardcoded assumptions about which slots in the game's data file were free, based on a snapshot of the game from when it was written, slowly became untrue. New DLCs keep adding units into those same "free" slots, corrupting existing mods. Empire Forge reads your actual installed dat file every time it builds and verifies slots and string IDs are really free before using them — so it keeps working as the game updates. The in-app **Why** page has the full story.

## Contribute

Empire Forge is free, and always will be. Using it, reporting bugs (with your `.civbuilder.json`) and sharing it with friends all help. To go further, you can support it on [Patreon](https://www.patreon.com/cw/NapKingCole), where patrons help shape future releases, or [buy me a coffee](https://ko-fi.com/napkingcole). More on the [Contribute page](https://empireforge.app/contribute/).

## Questions / feedback

- Website: [empireforge.app](https://empireforge.app) (FAQ and support)
- Email: [aoenapkingcole@gmail.com](mailto:aoenapkingcole@gmail.com)
- Discord Server: [server](https://discord.com/invite/cQ5x7bfxDB)
- Discord: `napkingcole84` ([profile](https://discord.com/users/napkingcole84))

## License

Empire Forge is licensed under the [GNU General Public License v3.0](LICENSE). You're free to use, study, modify, and share it — but any distributed copy or modified version must stay open source under the same license and keep the original attribution intact.
