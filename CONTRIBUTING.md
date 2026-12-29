# Contributing to Empire Forge

How to run Empire Forge from source, test a change and make a release. Players don't need any of this: see the [README](README.md) for the download.

Found a bug instead? [Open an issue](https://github.com/napkingcole/aoe2-empire-forge/issues) and attach your `.civbuilder.json` with the build report (**Copy report** on the results page, or `-build-report.txt` in the mod zip). Most bugs are found by building the reporter's own civ.

## Set up

You need:

- **Python 3.13**, the version releases are built with (`genieutils-py` needs at least 3.11).
- **Node**, any recent version, for three of the tests. There is nothing to install with npm.
- **Age of Empires II: DE**, installed or copied to your computer. The app starts without it, but can't build a mod, and most tests skip.

```
git clone https://github.com/napkingcole/aoe2-empire-forge.git
cd aoe2-empire-forge
python3.13 -m venv venv
./venv/bin/pip install -r requirements.txt        # Windows: venv\Scripts\pip
./venv/bin/python app.py                          # Windows: venv\Scripts\python app.py
```

That opens the app in your browser on port 8080, or on another free port if 8080 is taken. If an old copy is still running on 8080 you may be looking at old code, so check the address. The server doesn't reload by itself: restart it after changing a `.py` file.

### Finding the game

Steam and Xbox / Microsoft Store installs are found automatically (`dat_reader.find_game_dat`). On a Mac, copy the whole game folder to `~/Age of Empires 2`. The `.dat` file alone isn't enough, because strings, tech trees, icons and voices are all read from the folders around it.

Never commit the game's files. They belong to Microsoft, and the app is designed to read the player's own copy.

### Environment variables

All optional, for development only.

| Variable | What it does |
|---|---|
| `EMPIREFORGE_DAT` | Use this `empires2_x2_p1.dat` instead of the one found. A path that doesn't exist means "no game". |
| `EMPIREFORGE_WWISE` | Use this `wwise/` folder for voices |
| `EMPIREFORGE_DATA_DIR` | Keep saved bonuses, units and settings here instead of your user folder |
| `EMPIREFORGE_EAGER_DAT` | Set to `1` to load the DAT the slow, original way, to rule out the lazy loader (`dat_lazy.py`) |
| `EF_ART_DELAY` | Seconds to hold back each picture, to see the loading states |
| `EF_STORE` | Set to `1` when running PyInstaller to make the Microsoft Store bundle |

## Find your way around

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how a civ becomes a mod, and which file to open for which change.
- [llm/](llm/README.md): how the game's data and engine behave. Written for AI assistants, just as useful to people.
- [CLAUDE.md](CLAUDE.md): the project's principles and the engine quirks that bite most often.
- [BUGFIXES.md](BUGFIXES.md): past bugs, with their causes.

Two habits matter more than the rest:

1. **Find a precedent.** Before writing a new kind of effect, find something in the game's DAT that already does it, and copy its shape.
2. **Say how you know.** "Confirmed in game", "read from the DAT" and "assumed" are different claims. A build that finishes says nothing about what the engine does with it.

## Test

```
./tests/run_all.sh --quick                     # the everyday run
./tests/run_all.sh test_added_lines.py         # just these files
./tests/run_all.sh -j 2                        # everything, two at a time
```

`SKIP` means a test left something unchecked, usually because no game was found. It is not a pass. [tests/README.md](tests/README.md) covers adding a test, and the extra passes to run before a release.

Tests can't see the game itself. For anything the engine decides, build a mod and play it.

## Release

Maintainers only. Pushing to `main` never releases anything; pushing a `v*` tag does.

1. Run the full suite, and the two pre-release passes in [tests/README.md](tests/README.md).
2. Set `__version__` in `version.py`, and add the version to the top of `CHANGELOG` in `app.py`.
3. `git fetch` and merge, so `main` isn't behind GitHub. Push `main` **first**, then tag that commit `vX.Y.Z` and push the tag.
4. GitHub Actions ([build-windows-exe.yml](.github/workflows/build-windows-exe.yml)) builds the `.exe` and attaches it to a GitHub release. Check that it's there. If the job failed, re-run it; a new version number isn't needed.
5. For the Microsoft Store, download the `AOE2EmpireForge-msix` artifact from the same run and submit it in Partner Center. It is unsigned on purpose, because the Store signs it. Each submission needs a higher version number.

A tag containing `-` (`v2.9.0-preview.1`) becomes a pre-release, which the app's update check doesn't offer to players. To get a test `.exe` with no release at all, run the workflow by hand from the Actions tab.

## License

Empire Forge is [GPL v3](LICENSE), and contributions are accepted under the same license.
