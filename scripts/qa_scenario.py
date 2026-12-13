"""Test scenarios for a QA round, written with AoE2ScenarioParser.

A dev-only tool (the app and the exe never import it).  Play a scenario from
Single Player → Skirmish, game type "Custom Scenario", with the QA mod picked
as the Data Mod there — the Scenario menu loads only the UI mod, so the civ
shows its new name over the slot's vanilla data.

Player 1 is the slot the test civ replaced.  "Plates" are flags: walk any unit
onto one and its trigger fires once — research techs, advance an age, start a
duel — so a round needs no cheats and no building up.
"""
import contextlib
import io
from pathlib import Path

from AoE2ScenarioParser.datasets.object_support import StartingAge
from AoE2ScenarioParser.datasets.terrains import TerrainId
from AoE2ScenarioParser.datasets.trigger_lists import AttackStance, DiplomacyState, VictoryCondition
from AoE2ScenarioParser.scenarios.aoe2_de_scenario import AoE2DEScenario

KEEP_ALIVE = 1291
# Flags A-E, then G-J: each letter a different flag, so a plate can be told by
# its letter.  The scenario lays them out left to right in the order to take them.
FLAGS = {"A": 600, "B": 601, "C": 602, "D": 603, "E": 604, "G": 1150, "H": 1151, "I": 1152, "J": 1153}
AGES = {"dark": StartingAge.DARK_AGE, "feudal": StartingAge.FEUDAL_AGE,
        "castle": StartingAge.CASTLE_AGE, "imperial": StartingAge.IMPERIAL_AGE}
FEUDAL, CASTLE, IMPERIAL = 101, 102, 103        # age techs (102's codename says "Feudal Age")


class QAScenario:
    def __init__(self, size: int = 100):
        with contextlib.redirect_stdout(io.StringIO()):
            self.s = AoE2DEScenario.from_default()
        self.s.map_manager.map_size = size
        self.pm, self.um, self.tm = self.s.player_manager, self.s.unit_manager, self.s.trigger_manager
        self.s.option_manager.victory_condition = VictoryCondition.CUSTOM   # nobody wins by killing a target
        self.plates: list[str] = []

    def players(self, *specs):
        """specs: (civ, age, view_xy) per player from 1; player 1 allied with 2,
        both enemies of 3.  Players after 1 get no AI, so their units only
        react to what reaches them."""
        self.pm.active_players = len(specs)
        for pid, (civ, age, (vx, vy)) in enumerate(specs, start=1):
            p = self.pm.players[pid]
            p.civilization = p.architecture_set = civ
            p.lock_civ = 1
            p.starting_age = AGES[age]
            p.food = p.wood = p.gold = p.stone = 20000
            p.population_cap = 500
            p.initial_player_view_x, p.initial_player_view_y = vx, vy
            if pid > 1:
                p.human = False
                p.set_none_ai()
                self.um.add_unit(pid, KEEP_ALIVE, x=1.5, y=1.5)
        self.s.option_manager.lock_teams = 1        # the lobby keeps these teams
        teams = [[1, 2]] if len(specs) >= 2 else [[1]]
        self.pm.set_diplomacy_teams(*teams, diplomacy=DiplomacyState.ALLY)
        if len(specs) >= 3:
            for a in (1, 2):
                self.pm.players[a].set_player_diplomacy([3], DiplomacyState.ENEMY)
                self.pm.players[3].set_player_diplomacy([a], DiplomacyState.ENEMY)

    def unit(self, pid, uid, x, y, caption=""):
        return self.um.add_unit(pid, uid, x=x + 0.5, y=y + 0.5, caption_string=caption)

    def row(self, pid, uid, x, y, n, dx=1, dy=0):
        return [self.unit(pid, uid, x + i * dx, y + i * dy) for i in range(n)]

    def water(self, x1, y1, x2, y2, terrain=TerrainId.WATER_SHALLOW):
        for t in self.s.map_manager.get_square_1d(x1, y1, x2, y2):
            t.terrain_id = terrain

    def hill(self, height, x1, y1, x2, y2):
        self.s.map_manager.set_elevation(height, x1, y1, x2, y2)

    def _ids(self, units):
        return [u.reference_id for u in units]

    def at_start(self, name, fn):
        fn(self.tm.add_trigger(name).new_effect)

    def injure(self, units, damage, player):
        """Damage Object lowers current HP and leaves the maximum alone (Modify
        Attribute HP would change the maximum)."""
        self.at_start(f"Injure {len(units)}", lambda e: e.damage_object(
            quantity=int(damage), source_player=player, selected_object_ids=self._ids(units)))

    def freeze(self, units, player):
        self.at_start(f"Freeze {len(units)}", lambda e: e.freeze_object(
            source_player=player, selected_object_ids=self._ids(units)))

    def stance(self, units, player, stance=AttackStance.NO_ATTACK_STANCE, trigger=None):
        (trigger.new_effect if trigger else self.tm.add_trigger("Hold fire").new_effect).change_object_stance(
            source_player=player, selected_object_ids=self._ids(units), attack_stance=stance)

    def plate(self, x, y, label, techs=None, then=None):
        """A flag at (x, y): any player-1 unit beside it fires the trigger once.
        techs: {player: [tech ids]} researched at once (prerequisites
        skipped); then(trigger) adds anything else."""
        letter = list(FLAGS)[len(self.plates)]
        label = f"Flag {letter}: {label}"
        self.unit(0, FLAGS[letter], x, y, caption=label)  # Gaia: a player-1 flag would stand on its own plate
        t = self.tm.add_trigger(label)
        t.new_condition.objects_in_area(quantity=1, source_player=1, area_x1=x - 1, area_y1=y - 1,
                                        area_x2=x + 1, area_y2=y + 1)
        for pid, ids in (techs or {}).items():
            for tid in ids:
                t.new_effect.research_technology(source_player=pid, technology=tid, force_research_technology=1)
        if then:
            then(t)
        t.new_effect.send_chat(source_player=1, message=f"Done: {label}")
        self.plates.append(label)
        return t

    def intro(self, title, lines, teams=""):
        """Chat at the start, and the same in the scenario's instructions (the
        Objectives panel in game), so the flags can be looked up any time."""
        flags = ["Walk any unit next to a flag to use it, left to right (each works once):",
                 *self.plates]
        e = self.tm.add_trigger("Intro").new_effect
        for line in [title, *lines, *flags]:
            e.send_chat(source_player=1, message=line)
        self.s.message_manager.instructions = "\n".join(
            [title, teams, "", *lines, "", *flags]).replace("\n\n\n", "\n\n")

    def write(self, path: Path):
        with contextlib.redirect_stdout(io.StringIO()):
            self.s.write_to_file(str(path))
        print(f"Wrote {path}")
