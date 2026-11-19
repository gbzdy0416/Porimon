import asyncio
import json
import os
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List
from src.environment.abstract_battle import AbstractBattle
from src.environment.double_battle import DoubleBattle
from src.environment.move_category import MoveCategory
from src.environment.pokemon import Pokemon
from src.environment.side_condition import SideCondition
from src.player.player import Player, BattleOrder
from typing import Dict, List, Optional, Set, Union
from src.environment.move import Move
import time
import json
from src.data.gen_data import GenData
from src.data.normalize import to_id_str

# 每回合 LLM 调用的 API 层重试退避（秒，未加抖动）：
# 只对瞬时错误（429/5xx/连接/超时）重试；内容解析失败与 4xx 永久错误直接 fallback。
_API_RETRY_DELAYS = (5.0, 15.0, 30.0)


def _is_api_level_error(exc: Exception) -> bool:
    """区分 API 层错误（可重试）与内容/解析层错误（应 fallback）。

    分类规则与 scripts/agent_player.py 的 _is_transient_llm_error 保持一致：
    状态码 408/409/425/429/5xx 或连接/超时类异常视为瞬时；其余 4xx 与
    JSON 解析、属性错误等内容层问题视为不可重试。
    """
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        if status in (408, 409, 425, 429) or status >= 500:
            return True
        if 400 <= status < 500:
            return False
    name = type(exc).__name__
    return any(
        k in name
        for k in ("APIConnection", "APITimeout", "Timeout", "RateLimit", "InternalServer", "ServiceUnavailable")
    )

# ``choose_move`` (and the LLM call it makes) used to run synchronously inside
# poke-env's single shared event loop thread (``POKE_LOOP``). A blocking HTTP
# call there stalls *every* concurrent battle/matchup, not just this one, so
# real parallelism collapsed to ~1 in-flight LLM call regardless of
# ``--max-concurrent``. Offloading the blocking body to a worker thread lets
# the event loop keep servicing other battles while this call is in flight.
_CHOOSE_MOVE_THREAD_POOL: Optional[ThreadPoolExecutor] = None


def _get_choose_move_thread_pool() -> ThreadPoolExecutor:
    global _CHOOSE_MOVE_THREAD_POOL
    if _CHOOSE_MOVE_THREAD_POOL is None:
        max_workers = max(
            1, int(os.environ.get("POKELLMON_CHOOSE_MOVE_MAX_WORKERS", "64"))
        )
        _CHOOSE_MOVE_THREAD_POOL = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="choose-move"
        )
    return _CHOOSE_MOVE_THREAD_POOL
DEFAULT_BATTLE_SYSTEM_PROMPT = (
    "You are playing a Pokemon battle and the goal is to win.\n"
    "You choose turns by outputting a SINGLE JSON object with an integer field \"action\". "
    "Codes 0–3 refer to the active Pokemon's moves in listed order; codes 4–8 refer to bench "
    "switches in listed order. Do not write move names or species names in the JSON.\n"
    "When not forced to switch, prefer a move code unless switching is clearly better; "
    "avoid aimless pivoting.\n"
)
SYSTEM_PROMPT = DEFAULT_BATTLE_SYSTEM_PROMPT

PAPER_LEGACY_SYSTEM_PROMPT = "You are playing a Pokemon battle and the goal is to win\n"


_PROMPT_FILE_CACHE: Dict[str, str] = {}


def _cached_read_prompt(path: str) -> str:
    """Module-level prompt file cache (shared across all GPTPlayer instances)."""
    cached = _PROMPT_FILE_CACHE.get(path)
    if cached is not None:
        return cached
    with open(path, "r") as f:
        template = f.read()
    _PROMPT_FILE_CACHE[path] = template
    return template


def prompt_template(reason_algo, n_shot=0, forced_switch=False):
    if forced_switch:
        if reason_algo == "io":
            if n_shot == 1:
                return _cached_read_prompt("src/prompt/normal_forced_switch_1shot")
            elif n_shot == 3:
                return _cached_read_prompt("src/prompt/normal_forced_switch_3shot")
        elif reason_algo == "cot":
            if n_shot == 1:
                return _cached_read_prompt("src/prompt/cot_forced_switch_1shot")
            elif n_shot == 3:
                return _cached_read_prompt("src/prompt/cot_forced_switch_3shot")
        else:
            raise ValueError("algorithm error.")
    else:
        if reason_algo == "io":
            if n_shot == 1:
                return _cached_read_prompt("src/prompt/normal_act_1shot")
            elif n_shot == 3:
                return _cached_read_prompt("src/prompt/normal_act_3shot")

        elif reason_algo == "cot":
            if n_shot == 1:
                return _cached_read_prompt("src/prompt/cot_act_1shot")
            elif n_shot == 3:
                return _cached_read_prompt("src/prompt/cot_act_3shot")
        else:
            raise ValueError("algorithm error.")

    return "[INPUT]"

def calculate_move_type_damage_multipier(type_1, type_2, type_chart, constraint_type_list):
    TYPE_list = 'BUG,DARK,DRAGON,ELECTRIC,FAIRY,FIGHTING,FIRE,FLYING,GHOST,GRASS,GROUND,ICE,NORMAL,POISON,PSYCHIC,ROCK,STEEL,WATER'.split(",")

    move_type_damage_multiplier_list = []

    if type_2: # being attack
        for type in TYPE_list:
            move_type_damage_multiplier_list.append(type_chart[type_1][type] * type_chart[type_2][type])
        move_type_damage_multiplier_dict = dict(zip(TYPE_list, move_type_damage_multiplier_list))
    else:
        move_type_damage_multiplier_dict = type_chart[type_1]

    effective_type_list = []
    extreme_type_list = []
    resistant_type_list = []
    extreme_resistant_type_list = []
    immune_type_list = []
    for type, value in move_type_damage_multiplier_dict.items():
        if value == 2:
            effective_type_list.append(type)
        elif value == 4:
            extreme_type_list.append(type)
        elif value == 1 / 2:
            resistant_type_list.append(type)
        elif value == 1 / 4:
            extreme_resistant_type_list.append(type)
        elif value == 0:
            immune_type_list.append(type)
        else:  # value == 1
            continue

    if constraint_type_list:
        extreme_type_list = list(set(extreme_type_list).intersection(set(constraint_type_list)))
        effective_type_list = list(set(effective_type_list).intersection(set(constraint_type_list)))
        resistant_type_list = list(set(resistant_type_list).intersection(set(constraint_type_list)))
        extreme_resistant_type_list = list(set(extreme_resistant_type_list).intersection(set(constraint_type_list)))
        immune_type_list = list(set(immune_type_list).intersection(set(constraint_type_list)))

    return extreme_type_list, effective_type_list, resistant_type_list, extreme_resistant_type_list, immune_type_list

    # return (list(map(lambda x: x.capitalize(), extreme_type_list)),
    #        list(map(lambda x: x.capitalize(), effective_type_list)),
    #        list(map(lambda x: x.capitalize(), resistant_type_list)),
    #        list(map(lambda x: x.capitalize(), extreme_resistant_type_list)),
    #        list(map(lambda x: x.capitalize(), immune_type_list)))

def move_type_damage_wraper(pokemon, defense_chart, attack_chart, constraint_type_list=None):

    type_1 = None
    type_2 = None
    if pokemon.type_1:
        type_1 = pokemon.type_1.name
        if pokemon.type_2:
            type_2 = pokemon.type_2.name

    # defense
    x4_types, x2_types, x1_2_types, x1_4_types, x0_types = calculate_move_type_damage_multipier(type_1,
                                                                                                type_2,
                                                                                                defense_chart,
                                                                                                constraint_type_list)

    move_type_damage_prompt = ""
    # defense
    descriptions = []
    if x4_types:
        descriptions.append(",".join(x4_types) + f" deal 4x damage")

    if x2_types:
        descriptions.append(",".join(x2_types) + f" deal 2x damage")

    if x1_2_types:
        descriptions.append(",".join(x1_2_types) + f" only deal 0.5x damage")

    if x1_4_types:
        descriptions.append(",".join(x1_4_types) + f" only deal 0.25x damage")

    if x0_types:
        descriptions.append(",".join(x0_types) + f" have no effect")

    if descriptions:
        move_type_damage_prompt += (f"{pokemon.species} as defender, " + "; ".join(descriptions) + f" to {pokemon.species}\n")

    # attack
    descriptions = []
    for attack_type in [type_1, type_2]:
        if attack_type is None:
            continue
        _, x2_types, x1_2_types, _, x0_types = calculate_move_type_damage_multipier(attack_type,
                                                                                    None,
                                                                                    attack_chart,
                                                                                    constraint_type_list)
        if x2_types:
            descriptions.append(f"{attack_type} deal 2x damage to " + ",".join(x2_types) + f" pokemon")

        if x1_2_types:
            descriptions.append(f"{attack_type} deal 0.5x damage to " + ",".join(x1_2_types) + f" pokemon")

        if x0_types:
            descriptions.append(f"{attack_type} have no effect to " + ",".join(x0_types) + f" pokemon")

    if descriptions:
        move_type_damage_prompt += (f"{pokemon.species} as attacker, " + "; ".join(descriptions) + "\n")

    return move_type_damage_prompt


def _ensure_llm_api():
    """Import thesis ``llm_api`` (scripts/ on sys.path when run from pool or smoke tests)."""
    try:
        from llm_api import chat_completion
        return chat_completion
    except ImportError:
        scripts = Path(__file__).resolve().parents[4] / "scripts"
        scripts_str = str(scripts)
        if scripts.is_dir() and scripts_str not in sys.path:
            sys.path.insert(0, scripts_str)
        from llm_api import chat_completion
        return chat_completion


class GPTPlayer(Player):
    def __init__(self,
                 config,
                 api_key="",
                 backend="",
                 reason_algo="",
                 save_replay_dir="",
                 account_configuration=None,
                 server_configuration=None,
                 ping_interval: Optional[float] = 20.0,
                 ping_timeout: Optional[float] = 20.0):

        super().__init__(battle_format=config.battle_format,
                         team=None,
                         save_replays=save_replay_dir,
                         account_configuration=account_configuration,
                         server_configuration=server_configuration,
                         ping_interval=ping_interval,
                         ping_timeout=ping_timeout)

        self._reward_buffer: Dict[AbstractBattle, float] = {}
        self._battle_last_action : Dict[AbstractBattle, Dict] = {}
        self.completion_tokens = 0
        self.prompt_tokens = 0
        self.backend = backend
        self.temperature = config.temperature
        self.save_replay_dir = save_replay_dir
        self.api_key = api_key
        self.reason_algo = reason_algo
        self.config = config
        self.gen = GenData.from_format(config.battle_format)
        self.defense_chart = self.gen.type_chart
        self.attack_chart = {}
        for defense_type, defense_dict in self.defense_chart.items():
            for attack_type, multiplier in defense_dict.items():
                try:
                    self.attack_chart[attack_type][defense_type] = multiplier
                except KeyError:
                    self.attack_chart[attack_type] = {defense_type: multiplier}

        self.except_cnt = 0
        self.total_cnt = 0
        self.last_thought = ""
        self.last_state = ""
        self.last_step = "" # force switch, active switch, active action
        self.last_state_prompt = ""
        self.last_action = ""
        # Per-instance prompt template cache: avoids re-reading template files
        # from disk on every turn (gen_with_io / gen_with_cot etc. read them
        # once per battle turn otherwise).
        self._prompt_template_cache: Dict[str, str] = {}

        with open("src/data/static/moves/moves_effect.json", "r") as f:
            self.move_effect = json.load(f)
        with open("src/data/static/moves/gen8pokemon_move_dict.json", "r") as f:
            self.pokemon_move_dict = json.load(f)
        with open("src/data/static/abilities/ability_effect.json", "r") as f:
            self.ability_effect = json.load(f)
        with open("src/data/static/abilities/gen8pokemon_ability_dict.json", "r") as f:
            self.pokemon_ability_dict = json.load(f)
        with open("src/data/static/items/item_effect.json", "r") as f:
            self.item_effect = json.load(f)
        with open("src/data/static/items/gen8pokemon_item_dict.json", "r") as f:
            self.pokemon_item_dict = json.load(f)

        self.SPEED_TIER_COEFICIENT = 0.1
        self.HP_FRACTION_COEFICIENT = 0.4

        self.action_format = getattr(config, "action_format", "numeric")
        if self.action_format == "paper_legacy":
            self.system_prompt_text = PAPER_LEGACY_SYSTEM_PROMPT
        else:
            self.system_prompt_text = DEFAULT_BATTLE_SYSTEM_PROMPT

    def _llm_failed_fallback(self, battle: AbstractBattle) -> Optional[BattleOrder]:
        """When LLM parse/API fails; subclasses may return None to use another fallback."""
        return self.choose_max_damage_move(battle)

    def _prompt_file(self, name: str) -> str:
        """Thesis numeric prompts: src/prompt/. Paper replication: src/prompt/paper_legacy/."""
        if getattr(self.config, "action_format", "numeric") == "paper_legacy":
            return os.path.join("src", "prompt", "paper_legacy", name)
        return os.path.join("src", "prompt", name)

    def _read_prompt_template(self, name: str) -> str:
        """Read a prompt template file once and cache it for the player's lifetime."""
        cached = self._prompt_template_cache.get(name)
        if cached is not None:
            return cached
        path = self._prompt_file(name)
        template = _cached_read_prompt(path)
        self._prompt_template_cache[name] = template
        return template

    def _constraint_legacy_action(self, battle: AbstractBattle, *, cot: bool) -> str:
        if cot:
            if battle.force_switch:
                return (
                    "Choose the most suitable pokemon to switch. Your output MUST be a JSON like: "
                    '{"thought":"<step-by-step-thinking>", "switch":"<switch_pokemon_name>"}\n'
                )
            return (
                "Choose the best action. Your output MUST be a JSON like: "
                '{"thought":"<step-by-step-thinking>", "move":"<move_name>"} '
                'or {"thought":"<step-by-step-thinking>", "switch":"<switch_pokemon_name>"}\n'
            )
        if battle.force_switch:
            return (
                "Choose the most suitable pokemon to switch. Your output MUST be a JSON like: "
                '{"switch":"<switch_pokemon_name>"}\n'
            )
        return (
            "Choose the best action. Your output MUST be a JSON like: "
            '{"move":"<move_name>"} or {"switch":"<switch_pokemon_name>"}\n'
        )

    def _llm_max_tokens(self) -> Optional[int]:
        """Optional output cap from config/env; None means no max_tokens sent to the API."""
        raw = getattr(self.config, "max_output_length", None)
        if raw is None:
            env = os.environ.get("POKELLMON_MAX_OUTPUT_LENGTH", "").strip()
            if not env:
                return None
            raw = env
        try:
            n = int(raw)
            return n if n > 0 else None
        except (TypeError, ValueError):
            return None

    def _llm_max_attempts(self) -> int:
        """Per-turn LLM parse/API tries (1 = no retry). Config or POKELLMON_LLM_MAX_ATTEMPTS."""
        raw = getattr(self.config, "llm_max_attempts", None)
        if raw is None:
            env = os.environ.get("POKELLMON_LLM_MAX_ATTEMPTS", "").strip()
            if not env:
                return 1
            raw = env
        try:
            return max(1, int(raw))
        except (TypeError, ValueError):
            return 1

    def chatgpt(
        self,
        user_prompt,
        model,
        temperature=0.7,
        json_format=False,
        seed=None,
        stop=None,
        max_tokens=None,
    ) -> str:
        if stop is None:
            stop = []
        chat_completion = _ensure_llm_api()
        sys_prompt = getattr(self, "system_prompt_text", SYSTEM_PROMPT)
        limit = max_tokens if max_tokens is not None else self._llm_max_tokens()
        outputs, usage = chat_completion(
            model=model,
            user_prompt=user_prompt,
            system_prompt=sys_prompt,
            api_key=self.api_key,
            temperature=temperature,
            json_format=json_format,
            stop=stop or None,
            max_tokens=limit,
            cap_battle_output=(limit is not None),
        )
        if usage:
            self.completion_tokens += usage.completion_tokens
            self.prompt_tokens += usage.prompt_tokens
        return outputs

    def _estimate_matchup(self, mon: Pokemon, opponent: Pokemon):
        score = max([opponent.damage_multiplier(t) for t in mon.types if t is not None])
        score -= max(
            [mon.damage_multiplier(t) for t in opponent.types if t is not None]
        )
        if mon.base_stats["spe"] > opponent.base_stats["spe"]:
            score += self.SPEED_TIER_COEFICIENT
        elif opponent.base_stats["spe"] > mon.base_stats["spe"]:
            score -= self.SPEED_TIER_COEFICIENT

        score += mon.current_hp_fraction * self.HP_FRACTION_COEFICIENT
        score -= opponent.current_hp_fraction * self.HP_FRACTION_COEFICIENT

        return score

    def _should_dynamax(self, battle: AbstractBattle):
        n_remaining_mons = len(
            [m for m in battle.team.values() if m.fainted is False]
        )
        if battle.can_dynamax and self._dynamax_disable is False:
            # Last full HP mon
            if (
                len([m for m in battle.team.values() if m.current_hp_fraction == 1])
                == 1
                and battle.active_pokemon.current_hp_fraction == 1
            ):
                return True
            # Matchup advantage and full hp on full hp
            if (
                self._estimate_matchup(
                    battle.active_pokemon, battle.opponent_active_pokemon
                )
                > 0
                and battle.active_pokemon.current_hp_fraction == 1
                and battle.opponent_active_pokemon.current_hp_fraction == 1
            ):
                return True
            if n_remaining_mons == 1:
                return True
        return False


    def state_translate(self, battle: AbstractBattle):

        n_turn = self.config.T
        if "p1" in list(battle.team.keys())[0]:
            context_prompt = (f"Historical turns:\n" + "\n".join(
                battle.battle_msg_history.split("[sep]")[-1 * (n_turn + 1):]).
                                          replace("p1a: ", "").
                                          replace("p2a:","opposing").
                                          replace("Player1", "You").
                                          replace("Player2", "Opponent"))
        else:
            context_prompt = (f"Historical turns:\n" + "\n".join(
                battle.battle_msg_history.split("[sep]")[-1 * (n_turn + 1):]).
                              replace("p2a: ", "").
                              replace("p1a:", "opposing").
                              replace("Player2", "You").
                              replace("Player1", "Opponent"))

        if n_turn:
            battle_prompt = context_prompt + " (Current turn):\n"
                             # + "\nCurrent battle state:\n"
        else:
            battle_prompt = ""

        # number of fainted pokemon
        opponent_fainted_num = 0
        opponent_unfaint_inactive_pokemons = []
        for _, opponent_pokemon in battle.opponent_team.items():
            if opponent_pokemon.fainted:
                opponent_fainted_num += 1
            elif opponent_pokemon.active is False:
                opponent_unfaint_inactive_pokemons.append(opponent_pokemon.species)
        opponent_unfaint_inactive_pokemons = ",".join(opponent_unfaint_inactive_pokemons)

        opponent_unfainted_num = 6 - opponent_fainted_num
        opponent_hp_fraction = round(battle.opponent_active_pokemon.current_hp / battle.opponent_active_pokemon.max_hp * 100)
        opponent_stats = battle.opponent_active_pokemon.calculate_stats()
        opponent_boosts = battle.opponent_active_pokemon._boosts
        active_stats = battle.active_pokemon.stats
        active_boosts = battle.active_pokemon._boosts
        opponent_status = battle.opponent_active_pokemon.status
        # opponent_is_dynamax = battle.opponent_active_pokemon.is_dynamaxed

        def _safe_stat(stats: dict, key: str) -> int:
            value = stats.get(key)
            if value is None:
                return 0
            return int(value)

        def _effective_stat(stats: dict, boosts: dict, key: str) -> int:
            return round(_safe_stat(stats, key) * self.boost_multiplier(key, boosts[key]))

        def _format_stat(stats: dict, boosts: dict, key: str, label: str, *, suffix: str = ",") -> str:
            base_value = stats.get(key)
            if base_value is None:
                return f"{label}:?{suffix}"
            if boosts[key] == 0:
                return f"{label}:{base_value}{suffix}"
            return f"{label}:{_effective_stat(stats, boosts, key)}({boosts[key]} stage){suffix}"

        # Type information
        opponent_type = ""

        opponent_type_list = []
        if battle.opponent_active_pokemon.type_1:
            type_1 = battle.opponent_active_pokemon.type_1.name
            opponent_type += type_1
            opponent_type_list.append(type_1)

            if battle.opponent_active_pokemon.type_2:
                type_2 = battle.opponent_active_pokemon.type_2.name
                opponent_type = opponent_type + "&" + type_2
                opponent_type_list.append(type_2)

        opponent_prompt = (
                f"Opponent has {opponent_unfainted_num} pokemons left." +
                (f" Opponent's known pokemon off the field:{opponent_unfaint_inactive_pokemons}\n" if len(opponent_unfaint_inactive_pokemons) else "\n") +
                f"Opponent current pokemon:{battle.opponent_active_pokemon.species}:Type:{opponent_type},HP:{opponent_hp_fraction}%," +
                (f"Status:{self.check_status(opponent_status)}," if self.check_status(opponent_status) else "") +
                _format_stat(opponent_stats, opponent_boosts, "atk", "Atk") +
                _format_stat(opponent_stats, opponent_boosts, "def", "Def") +
                _format_stat(opponent_stats, opponent_boosts, "spa", "Spa") +
                _format_stat(opponent_stats, opponent_boosts, "spd", "Spd") +
                _format_stat(opponent_stats, opponent_boosts, "spe", "Spe", suffix="")
        )

        team_move_type = []
        for move in battle.available_moves:
            if move.base_power > 0:
                team_move_type.append(move.type.name)

        for pokemon in battle.available_switches:
            for move in pokemon.moves.values():
                if move.base_power > 0:
                    team_move_type.append(move.type.name)

        # Opponent active pokemon move
        opponent_move_prompt = ""
        if battle.opponent_active_pokemon.moves:
            for move_id, opponent_move in battle.opponent_active_pokemon.moves.items():
                if opponent_move.base_power == 0:
                    continue # only show attack move

                opponent_move_prompt += f"[{opponent_move.id},{opponent_move.type.name.capitalize()},Power:{opponent_move.base_power}],"
                opponent_type_list.append(opponent_move.type.name)

        opponent_side_condition_list = []
        for side_condition in battle.opponent_side_conditions:
            opponent_side_condition_list.append(" ".join(side_condition.name.lower().split("_")))

        opponent_side_condition = ",".join(opponent_side_condition_list)
        if opponent_side_condition:
            opponent_prompt = opponent_prompt + ",Opponent side condition:" + opponent_side_condition

        opponent_prompt += "\n"

        # The active pokemon
        active_hp_fraction = round(battle.active_pokemon.current_hp / battle.active_pokemon.max_hp * 100)
        active_status = battle.active_pokemon.status

        active_type = ""
        if battle.active_pokemon.type_1:
            active_type += battle.active_pokemon.type_1.name
            if battle.active_pokemon.type_2:
                active_type = active_type + "&" + battle.active_pokemon.type_2.name

        active_pokemon_prompt = (
            f"Your current pokemon:{battle.active_pokemon.species},Type:{active_type},HP:{active_hp_fraction}%," +
            (f"Status:{self.check_status(active_status)}," if self.check_status(active_status) else "" ) +
            _format_stat(active_stats, active_boosts, "atk", "Atk") +
            _format_stat(active_stats, active_boosts, "def", "Def") +
            _format_stat(active_stats, active_boosts, "spa", "Spa") +
            _format_stat(active_stats, active_boosts, "spd", "Spd") +
            _format_stat(active_stats, active_boosts, "spe", "Spe", suffix="")
        )

        side_condition_list = []
        for side_condition in battle.side_conditions:

            side_condition_name = " ".join(side_condition.name.lower().split("_"))
            if side_condition == SideCondition.SPIKES:
                effect = " (cause damage to your pokémon when switch in except flying type)"
            elif side_condition == SideCondition.STEALTH_ROCK:
                effect = " (cause rock-type damage to your pokémon when switch in)"
            elif side_condition == SideCondition.STICKY_WEB:
                effect = " (reduce the speed stat of your pokémon when switch in)"
            elif side_condition == SideCondition.TOXIC_SPIKES:
                effect = " (cause your pokémon toxic when switch in)"
            else:
                effect = ""

            # if knowledge:
                # side_condition_name = side_condition_name + effect
            side_condition_list.append(side_condition_name)

        side_condition_prompt = ",".join(side_condition_list)

        if side_condition_prompt:
            active_pokemon_prompt = active_pokemon_prompt + ", your side condition: " + side_condition_prompt + "\n"
        else:
            active_pokemon_prompt += "\n"

        # Move: numeric thesis format prefixes [0]-[3]; paper_legacy matches upstream (no brackets).
        paper_legacy = getattr(self.config, "action_format", "numeric") == "paper_legacy"
        move_prompt = f"Your {battle.active_pokemon.species} has {len(battle.available_moves)} moves can take:\n"
        for i, move in enumerate(battle.available_moves):

            if move.category.name == "SPECIAL":
                active_spa = _effective_stat(active_stats, active_boosts, "spa")
                opponent_spd = max(_effective_stat(opponent_stats, opponent_boosts, "spd"), 1)
                power = round(active_spa / opponent_spd * move.base_power)
                move_category = move.category.name.capitalize()
            elif move.category.name == "PHYSICAL":
                active_atk = _effective_stat(active_stats, active_boosts, "atk")
                opponent_def = max(_effective_stat(opponent_stats, opponent_boosts, "def"), 1)
                power = round(active_atk / opponent_def * move.base_power)
                move_category = move.category.name.capitalize()
            else:
                move_category = move.category.name.capitalize()
                power = 0

            move_line = f"{move.id}:Type:{move.type.name}," + (
                (f"Cate:{move_category}," if move_category else "")
            ) + (
                f"Power:{power},Acc:{round(move.accuracy * self.boost_multiplier('accuracy', active_boosts['accuracy'])*100)}%"
            )
            if not paper_legacy:
                move_prompt += f"[{i}] {move_line}"
            else:
                move_prompt += move_line
            # add knowledge
            if self.config.knowledge:
                try:
                    effect = self.move_effect[move.id]
                except:
                    effect = ""
                move_prompt += f",Effect:{effect}\n"
            else:
                move_prompt += "\n"

        # add knowledge
        if self.config.knowledge:
            opponent_move_type_damage_prompt = move_type_damage_wraper(battle.opponent_active_pokemon,
                                                                       self.defense_chart,
                                                                       self.attack_chart,
                                                                       team_move_type)
            if opponent_move_type_damage_prompt:
                opponent_prompt = opponent_prompt + opponent_move_type_damage_prompt

            # active_move_type_damage_prompt = move_type_damage_wraper(battle.active_pokemon, self.gen.type_chart,
            #                                                          opponent_type_list)
            # if active_move_type_damage_prompt:
            #     active_pokemon_prompt = active_pokemon_prompt + active_move_type_damage_prompt

        # Switch
        if len(battle.available_switches) > 0:
            switch_prompt = f"You have {len(battle.available_switches)} pokemons can switch:\n"
        else:
            switch_prompt = f"You have no pokemon left\n"

        for i, pokemon in enumerate(battle.available_switches):
            switch_code = 4 + i  # used for numeric action format only

            type = ""
            if pokemon.type_1:
                type_1 = pokemon.type_1.name
                type += type_1
                if pokemon.type_2:
                    type_2 = pokemon.type_2.name
                    type = type + "&" + type_2

            hp_fraction = round(pokemon.current_hp / pokemon.max_hp * 100)

            stats = pokemon.stats
            switch_move_list = []
            for _, move in pokemon.moves.items():
                if move.base_power == 0:
                    continue # only output attack move

                switch_move_list.append(f"[{move.id},{move.type.name}]")
            switch_move_prompt = ",".join(switch_move_list)

            bench_line = (
                f"{pokemon.species}:Type:{type},HP:{hp_fraction}%," +
                (f"Status:{self.check_status(pokemon.status)}, " if self.check_status(pokemon.status) else "") +
                f"Atk:{stats['atk']},Def:{stats['def']},Spa:{stats['spa']},Spd:{stats['spd']}," +
                (f"Spe:{stats['spe']}" + f",Moves:{switch_move_prompt}" if switch_move_prompt else "") +
                "\n"
            )
            if not paper_legacy:
                switch_prompt += f"[{switch_code}] {bench_line}"
            else:
                switch_prompt += bench_line

        if paper_legacy:
            legend = ""
        else:
            legend = self._action_code_legend(battle)
        if battle.force_switch:
            switch_prompt = f"This is a force switch, " + switch_prompt
            state_prompt = battle_prompt + opponent_prompt + switch_prompt + legend
            return state_prompt

        else: # take a move or active switch
            state_prompt = battle_prompt + opponent_prompt + active_pokemon_prompt + move_prompt + switch_prompt + legend
            return state_prompt

    def _action_code_legend(self, battle: AbstractBattle) -> str:
        nm = len(battle.available_moves)
        ns = len(battle.available_switches)
        mv_codes = ", ".join(str(i) for i in range(nm)) if nm else "—"
        sw_codes = ", ".join(str(4 + i) for i in range(ns)) if ns else "—"
        sw_lines = ", ".join(f"[{4 + i}]" for i in range(ns)) if ns else ""

        lines = [
            "",
            "--- Action codes for this turn ---",
            'Reply with exactly one JSON object: {"action": N} where N is a SINGLE INTEGER (digits 0–8 only).',
            f'• Moves: N ∈ {{{mv_codes}}} selects the active Pokemon move labeled [0],[1],[2],[3] in order.',
        ]
        if ns:
            lines.append(
                f"• Bench: N ∈ {{{sw_codes}}} selects Pokémon labeled {sw_lines} (code 4 = first bench Pokémon listed, …, up to 8)."
            )
        else:
            lines.append("• No bench Pokémon available — do not choose codes 4–8.")
        if battle.force_switch:
            lines.append("• Mandatory switch — use only valid bench codes; do NOT use 0–3.")
        lines.append("")
        return "\n".join(lines)

    @staticmethod
    def _coerce_action_int(raw: object) -> Optional[int]:
        if raw is None or isinstance(raw, bool):
            return None
        if isinstance(raw, int):
            return raw
        if isinstance(raw, float):
            return int(raw)
        if isinstance(raw, str):
            s = raw.strip()
            if s.isdigit() or (s.startswith("-") and s[1:].isdigit()):
                return int(s)
            return None
        return None

    def _resolve_action_code(self, n: int, battle: AbstractBattle) -> Optional[tuple]:
        """Map 0–3 = moves, 4–8 = bench switches. Returns (BattleOrder, last_step) or None."""
        if battle.force_switch:
            if n < 4 or n > 8:
                return None
            si = n - 4
            if not (0 <= si < len(battle.available_switches)):
                return None
            od = self.create_order(battle.available_switches[si])
            return (od, "force_switch")

        if 0 <= n <= 3:
            if n >= len(battle.available_moves):
                return None
            od = self.create_order(
                battle.available_moves[n], dynamax=self._should_dynamax(battle)
            )
            return (od, "active_move")

        if 4 <= n <= 8:
            si = n - 4
            if not (0 <= si < len(battle.available_switches)):
                return None
            od = self.create_order(battle.available_switches[si])
            return (od, "active_switch")

        return None

    def _constraint_numeric_action(self, battle: AbstractBattle, *, cot: bool) -> str:
        if cot:
            if battle.force_switch:
                return (
                    'Choose a bench Pokémon. Reply with JSON ONLY, form: '
                    '{"thought":"<one short sentence>","action":N}. '
                    "N must match a bench line [4]…[8] above (no moves 0–3).\n"
                )
            return (
                'Choose this turn\'s action. Reply with JSON ONLY, form: '
                '{"thought":"<one short sentence>","action":N}. '
                "N is ONE integer in 0–8: prefer 0–3 (moves [0]–[3]) unless pivoting beats attacking; "
                "4–8 select bench order [4]–[8]. Do not spell move names or species.\n"
            )
        if battle.force_switch:
            return (
                'Reply with JSON ONLY: {"action":N}. '
                'N MUST be one of the bench codes [4],[5],[6],[7],[8] from the Pokémon lines above '
                "(matching this turn's switches). Never output 0–3.\n"
            )
        return (
            'Reply with JSON ONLY: {"action":N}. '
            'N MUST be ONE integer from 0 to 8 — 0–3 attack with the numbered move ([0]-[3]); '
            "4–8 switch to bench Pokémon numbered [4]–[8]. Prefer 0–3 when unsure.\n"
        )

    def parse(self, llm_output, battle):
        def _load_action_json(text: str) -> Optional[dict]:
            if not text:
                return None
            start = text.find("{")
            if start == -1:
                return None
            # Prefer outermost braces (handles trailing junk); fall back to first `}`.
            spans = []
            end_last = text.rfind("}")
            if end_last != -1 and end_last > start:
                spans.append((start, end_last + 1))
            end_first = text.find("}", start) + 1
            if end_first > start:
                spans.append((start, end_first))
            seen: Set[str] = set()
            for a, b in spans:
                frag = text[a:b]
                if frag in seen:
                    continue
                seen.add(frag)
                try:
                    return json.loads(frag)
                except json.JSONDecodeError:
                    continue
            return None

        llm_action_json = _load_action_json(llm_output)
        if llm_action_json is None:
            raise ValueError("JSON parse failed")

        next_action = None
        thought = llm_action_json.get("thought") or llm_action_json.get("Thought") or ""

        # Preferred: numeric action code (0–3 moves, 4–8 bench)
        if "action" in llm_action_json:
            n = self._coerce_action_int(llm_action_json.get("action"))
            if n is not None:
                res = self._resolve_action_code(n, battle)
                if res is not None:
                    next_action, step = res
                    self.last_step = step

        def _fuzzy_resolve_move(want: str):
            """Match LLM move string to a legal move this turn (typo / substring)."""
            if len(want) < 4:
                return None
            hits = []
            for move in battle.available_moves:
                cid = to_id_str(move.id)
                if want == cid:
                    return move
                if want in cid or cid in want:
                    hits.append(move)
            if len(hits) == 1:
                return hits[0]
            if len(hits) > 1:
                # Prefer closest length / prefix (e.g. 'drain' vs 'gigadrain' — multiple hits rare)
                best, best_sc = None, -1
                for move in hits:
                    cid = to_id_str(move.id)
                    sc = 0
                    if cid.startswith(want) or want.startswith(cid):
                        sc = min(len(cid), len(want))
                    else:
                        sc = min(len(cid), len(want)) // 2
                    if sc > best_sc:
                        best_sc, best = sc, move
                return best if best_sc >= 4 else None
            return None

        def _fuzzy_resolve_switch(want: str):
            """Match LLM species to a legal switch target (forms / substring)."""
            if len(want) < 3:
                return None
            hits = []
            for pokemon in battle.available_switches:
                sid = to_id_str(pokemon.species)
                if want == sid:
                    return pokemon
                if want in sid or sid in want:
                    hits.append(pokemon)
            if len(hits) == 1:
                return hits[0]
            if len(hits) > 1:
                best, best_sc = None, -1
                for pokemon in hits:
                    sid = to_id_str(pokemon.species)
                    sc = min(len(sid), len(want)) if (sid.startswith(want) or want.startswith(sid)) else 0
                    if sc > best_sc:
                        best_sc, best = sc, pokemon
                return best if best_sc >= 4 else None
            return None

        if next_action is None and "move" in llm_action_json.keys():
            raw_move = llm_action_json["move"]
            llm_move_id = to_id_str(str(raw_move))
            for i, move in enumerate(battle.available_moves):
                if to_id_str(move.id) == llm_move_id:
                    next_action = self.create_order(move, dynamax=self._should_dynamax(battle))
                    self.last_step = "active_move"
                    break
            if next_action is None:
                fb = _fuzzy_resolve_move(llm_move_id)
                if fb is not None:
                    next_action = self.create_order(fb, dynamax=self._should_dynamax(battle))
                    self.last_step = "active_move"

        elif next_action is None and "switch" in llm_action_json.keys():
            raw_sw = llm_action_json["switch"]
            target = to_id_str(str(raw_sw))
            for i, pokemon in enumerate(battle.available_switches):
                if to_id_str(pokemon.species) == target:
                    next_action = self.create_order(pokemon)
                    if battle.force_switch:
                        self.last_step = "force_switch"
                    else:
                        self.last_step = "active_switch"
                    break
            if next_action is None:
                fb = _fuzzy_resolve_switch(target)
                if fb is not None:
                    next_action = self.create_order(fb)
                    if battle.force_switch:
                        self.last_step = "force_switch"
                    else:
                        self.last_step = "active_switch"

        if not thought and ("thought" in llm_action_json.keys()):
            thought = llm_action_json["thought"]

        if next_action is None:
            raise ValueError("Value Error")
        return next_action, thought

    def parse_new(self, llm_output, battle):
        json_start = llm_output.find('{')
        json_end = llm_output.rfind('}') + 1 # find the first }
        json_content = llm_output[json_start:json_end]
        llm_action_json = json.loads(json_content)
        next_action = None
        action = llm_action_json["decision"]["action"]
        target = llm_action_json["decision"]["target"]
        target = target.replace(" ", "").replace("_", "")
        if action.lower() == "move":
            for i, move in enumerate(battle.available_moves):
                if move.id.lower() == target.lower():
                    next_action = self.create_order(move, dynamax=self._should_dynamax(battle))

        elif action.lower() == "switch":
            for i, pokemon in enumerate(battle.available_switches):
                if pokemon.species.lower() == target.lower():
                    next_action = self.create_order(pokemon)

        if next_action is None:
            raise ValueError("Value Error")

        return next_action

    def check_status(self, status):
        if status:
            if status.value == 1:
                return "burnt"
            elif status.value == 2:
                return "fainted"
            elif status.value == 3:
                return "frozen"
            elif status.value == 4:
                return "paralyzed"
            elif status.value == 5:
                return "poisoned"
            elif status.value == 7:
                return "toxic"
            elif status.value == 6:
                return "asleep"
        else:
            return ""

    def boost_multiplier(self, state, level):
        if state == "accuracy":
            if level == 0:
                return 1.0
            if level == 1:
                return 1.33
            if level == 2:
                return 1.66
            if level == 3:
                return 2.0
            if level == 4:
                return 2.5
            if level == 5:
                return 2.66
            if level == 6:
                return 3.0
            if level == -1:
                return 0.75
            if level == -2:
                return 0.6
            if level == -3:
                return 0.5
            if level == -4:
                return 0.43
            if level == -5:
                return 0.36
            if level == -6:
                return 0.33
        else:
            if level == 0:
                return 1.0
            if level == 1:
                return 1.5
            if level == 2:
                return 2.0
            if level == 3:
                return 2.5
            if level == 4:
                return 3.0
            if level == 5:
                return 3.5
            if level == 6:
                return 4.0
            if level == -1:
                return 0.67
            if level == -2:
                return 0.5
            if level == -3:
                return 0.4
            if level == -4:
                return 0.33
            if level == -5:
                return 0.29
            if level == -6:
                return 0.25
    def gen_with_io(self, battle: AbstractBattle, state_prompt):

        if getattr(self.config, "action_format", "numeric") == "paper_legacy":
            constraint_prompt = self._constraint_legacy_action(battle, cot=False)
        else:
            constraint_prompt = self._constraint_numeric_action(battle, cot=False)

        if battle.force_switch:
            if self.config.n_shot == 1:
                template = self._read_prompt_template("normal_forced_switch_1shot")
            elif self.config.n_shot == 3:
                template = self._read_prompt_template("normal_forced_switch_3shot")
            else: # n_shot = 0
                template = "[INPUT]"
        else:
            if self.config.n_shot == 1:
                template = self._read_prompt_template("normal_act_1shot")
            elif self.config.n_shot == 3:
                template = self._read_prompt_template("normal_act_3shot")
            else:
                template = "[INPUT]"

        state_prompt = template.replace("[INPUT]", state_prompt) + constraint_prompt

        next_action = None
        max_attempts = self._llm_max_attempts()
        api_retry = 0
        attempt = 0
        llm_output = None
        while next_action is None:
            try:
                llm_output = self.chatgpt(user_prompt=state_prompt,
                                          model=self.backend,
                                          temperature=self.temperature,
                                          max_tokens=self._llm_max_tokens(),
                                          json_format=True)
                next_action, _ = self.parse(llm_output, battle)
                suffix = "" if attempt == 0 else f" (try {attempt + 1})"
                print(f"LLM output{suffix}:", llm_output)
                if self.save_replay_dir:
                    with open(f"{self.save_replay_dir}/output.jsonl", "a") as f:
                        f.write(json.dumps({"turn": battle.turn,
                                            "algo": self.reason_algo,
                                            "system_prompt": getattr(self, "system_prompt_text", SYSTEM_PROMPT),
                                            "user_prompt": state_prompt,
                                            "llm_output": llm_output,
                                            "battle_tag": battle.battle_tag
                                            }) + "\n")
            except Exception as e:
                # API 层瞬时错误（429/5xx/连接/超时）：短退避重试，不消耗解析尝试次数
                if _is_api_level_error(e) and api_retry < len(_API_RETRY_DELAYS):
                    delay = _API_RETRY_DELAYS[api_retry] * (0.7 + 0.6 * random.random())
                    api_retry += 1
                    print(
                        f"LLM API transient error; retry {api_retry}/{len(_API_RETRY_DELAYS)} "
                        f"in {delay:.0f}s: {type(e).__name__}: {e}"
                    )
                    time.sleep(delay)
                    continue
                # 内容层错误（解析失败）或永久性 API 错误（4xx）：不重试，直接 fallback
                attempt += 1
                avail_m = [mv.id for mv in getattr(battle, "available_moves", [])]
                avail_s = [pk.species for pk in getattr(battle, "available_switches", [])]
                print(
                    f"LLM parse/API attempt {attempt} failed: {type(e).__name__}: {e} | "
                    f"turn={getattr(battle, 'turn', '?')} force_switch={getattr(battle, 'force_switch', '?')} "
                    f"llm_chose={llm_output!r} avail_moves={avail_m} avail_switches={avail_s}"
                )
                if attempt >= max_attempts:
                    break
        if next_action is None:
            self.except_cnt += 1
            next_action = self._llm_failed_fallback(battle)
        self.total_cnt += 1
        return next_action

    def gen_with_cot(self, battle: AbstractBattle, state_prompt):

        if getattr(self.config, "action_format", "numeric") == "paper_legacy":
            constraint_prompt = self._constraint_legacy_action(battle, cot=True)
        else:
            constraint_prompt = self._constraint_numeric_action(battle, cot=True)

        template = "[INPUT]"
        if battle.force_switch:
            if self.config.n_shot == 1:
                template = self._read_prompt_template("cot_forced_switch_1shot")
            elif self.config.n_shot == 3:
                template = self._read_prompt_template("cot_forced_switch_3shot")
        else:
            if self.config.n_shot == 1:
                template = self._read_prompt_template("cot_act_1shot")
            elif self.config.n_shot == 3:
                template = self._read_prompt_template("cot_act_3shot")

        state_prompt = template.replace("[INPUT]", state_prompt) + constraint_prompt
        next_action = None
        for i in range(self._llm_max_attempts()):
            try:
                llm_output = self.chatgpt(user_prompt=state_prompt,
                                          model=self.backend,
                                          temperature=self.temperature,
                                          max_tokens=self._llm_max_tokens(),
                                          json_format=True)
                print("LLM output:", llm_output)
                next_action, thought = self.parse(llm_output, battle)
                # self.last_thought = thought
                if self.save_replay_dir:
                    with open(f"{self.save_replay_dir}/output.jsonl", "a") as f:
                        f.write(json.dumps({"turn": battle.turn,
                                            "algo": self.reason_algo,
                                            "system_prompt": getattr(self, "system_prompt_text", SYSTEM_PROMPT),
                                            "user_prompt": state_prompt,
                                            "llm_output": llm_output,
                                            "battle_tag": battle.battle_tag
                                            }) + "\n")
                break
            except Exception as e:
                print(f"LLM parse/API (cot) failed: {type(e).__name__}: {e}")
                continue
        if next_action is None:
            self.except_cnt += 1
            next_action = self._llm_failed_fallback(battle)
            # self.last_thought = ""
        self.total_cnt += 1
        return next_action

    def gen_with_sc_cot(self, battle: AbstractBattle, state_prompt):

        if getattr(self.config, "action_format", "numeric") == "paper_legacy":
            constraint_prompt = self._constraint_legacy_action(battle, cot=True)
        else:
            constraint_prompt = self._constraint_numeric_action(battle, cot=True)

        if battle.force_switch:
            template_1 = self._read_prompt_template("sc_forced_switch_1shot_1")
            template_2 = self._read_prompt_template("sc_forced_switch_1shot_2")
            template_3 = self._read_prompt_template("sc_forced_switch_1shot_3")

        else:
            template_1 = self._read_prompt_template("sc_act_1shot_1")
            template_2 = self._read_prompt_template("sc_act_1shot_2")
            template_3 = self._read_prompt_template("sc_act_1shot_3")

        # shuffle three templates
        templates = [template_1, template_2, template_3]
        random.shuffle(templates)
        state_prompt_1 = templates[0].replace("[INPUT]", state_prompt) + constraint_prompt
        state_prompt_2 = templates[1].replace("[INPUT]", state_prompt) + constraint_prompt
        state_prompt_3 = templates[2].replace("[INPUT]", state_prompt) + constraint_prompt

        next_action1 = None
        next_action2 = None
        for i in range(self._llm_max_attempts()):
            try:
                llm_output1 = self.chatgpt(user_prompt=state_prompt_1,
                                           model=self.backend,
                                           temperature=self.temperature,
                                           max_tokens=self._llm_max_tokens(),
                                           json_format=True)
                print("llm_output1:", llm_output1)
                next_action1, _ = self.parse(llm_output1, battle)
                break
            except:
                continue

        for i in range(self._llm_max_attempts()):
            try:
                llm_output2 = self.chatgpt(user_prompt=state_prompt_2,
                                           model=self.backend,
                                           temperature=self.temperature,
                                           max_tokens=self._llm_max_tokens(),
                                           json_format=True)
                print("llm_output2:", llm_output2)
                next_action2, _ = self.parse(llm_output2, battle)
                break
            except:
                continue
        if next_action1 and next_action2:
            if next_action1.message == next_action2.message:
                with open(f"{self.save_replay_dir}/output.jsonl", "a") as f:
                    f.write(json.dumps({"turn": battle.turn,
                                        "system_prompt": getattr(self, "system_prompt_text", SYSTEM_PROMPT),
                                        "user_prompt": state_prompt_1,
                                        "llm_output1": llm_output1,
                                        "llm_output2": llm_output2,
                                        "battle_tag": battle.battle_tag
                                        }) + "\n")
                self.total_cnt += 1
                return next_action1
            else:
                next_action3 = None
                for i in range(self._llm_max_attempts()):
                    try:
                        llm_output3 = self.chatgpt(user_prompt=state_prompt_3,
                                                   model=self.backend,
                                                   temperature=self.temperature,
                                                   max_tokens=self._llm_max_tokens(),
                                                   json_format=True)
                        print("llm_output3:", llm_output3)
                        next_action3, _ = self.parse(llm_output3, battle)
                        break
                    except:
                        continue
                if next_action3:
                    with open(f"{self.save_replay_dir}/output.jsonl", "a") as f:
                        f.write(json.dumps({"turn": battle.turn,
                                            "system_prompt": getattr(self, "system_prompt_text", SYSTEM_PROMPT),
                                            "user_prompt": state_prompt_3,
                                            "llm_output1": llm_output1,
                                            "llm_output2": llm_output2,
                                            "llm_output3": llm_output3,
                                            "battle_tag": battle.battle_tag
                                            }) + "\n")
                    self.total_cnt += 1
                    return next_action3
                else:
                    self.total_cnt += 1
                    return next_action1
        next_action = self._llm_failed_fallback(battle)
        self.total_cnt += 1
        return next_action
    def gen_with_tot(self, battle: AbstractBattle, state_prompt):

        if battle.force_switch:
            step1_template = self._read_prompt_template("tot_forced_switch_step1_1shot")
            step2_template = self._read_prompt_template("tot_forced_switch_step2_1shot")
        else:
            step1_template = self._read_prompt_template("tot_act_step1_1shot")
            step2_template = self._read_prompt_template("tot_act_step2_1shot")

        # Step one: propose solution
        state_step1_prompt = step1_template.replace("[INPUT]", state_prompt)

        proposal = ""
        next_action = None
        for i in range(self._llm_max_attempts()):
            try:
                proposal = self.chatgpt(user_prompt=state_step1_prompt,
                                       model=self.backend,
                                       temperature=self.temperature,
                                           max_tokens=self._llm_max_tokens(),
                                       json_format=True)
                print("Phase 1 output:", proposal)
                break
            except:
                continue

        # Separate the llm_output without parse.
        if proposal == "":
            self.except_cnt += 1
            fb = self._llm_failed_fallback(battle)
            if fb is None:
                raise ValueError("LLM failed and no fallback action")
            return fb

        # Step 2: Evaluation and Critique
        state_step2_prompt = step2_template.replace("[INPUT]", state_prompt).replace("[PROPOSAL]", proposal)

        for i in range(self._llm_max_attempts()):
            try:
                llm_output2 = self.chatgpt(user_prompt=state_step2_prompt,
                                           model=self.backend,
                                           temperature=self.temperature,
                                           max_tokens=self._llm_max_tokens(),
                                           json_format=True)

                print("Phase 2 output:", llm_output2)
                next_action, evaluation = self.parse(llm_output2, battle)
                with open(f"{self.save_replay_dir}/output.jsonl", "a") as f:
                    f.write(json.dumps({"turn": battle.turn,
                                        "system_prompt": getattr(self, "system_prompt_text", SYSTEM_PROMPT),
                                        "user_prompt1": state_step1_prompt,
                                        "user_prompt2": state_step2_prompt,
                                        "llm_output1": proposal,
                                        "llm_output2": llm_output2,
                                        "battle_tag": battle.battle_tag
                                        }) + "\n")
                break
            except Exception as e:
                print(f"LLM parse/API (sc_cot) failed: {type(e).__name__}: {e}")
                continue

        if next_action is None:
            self.except_cnt += 1
            next_action = self._llm_failed_fallback(battle)
        self.total_cnt += 1
        return next_action

    def gen_with_reflexion(self, battle: AbstractBattle, state_prompt):
        # check if the last step is active move, active switch, or force switch
        # if the last step is force switch, then skip reflexion because nothing happened.
        # if the last step is active move, then use act template
        # if the last step is active switch, then use switch template

        if self.last_step not in ["", "force_switch"]:
            reflexion_template = self._read_prompt_template("reflexion")

            last_outcome = battle.battle_msg_history.split("[sep]")[-2].replace("p2a: ", "").replace("p1a:", "opposing").replace("Player2", "You").replace("Player1", "Opponent")

            reflexion_prompt = (reflexion_template.
                                replace("[INPUT]", self.last_state_prompt).
                                replace("[ACTION]", self.last_action).
                                replace("[OUTCOME]", last_outcome))

            reflexion = ""
            _saved_sysprompt = self.system_prompt_text
            self.system_prompt_text = (
                "Make a reflection on a pokemon battle state, action and its outcome"
            )
            print("=+=+=+=+=+=+=+=+=+=+=+=+=")
            print(reflexion_prompt)
            for i in range(self._llm_max_attempts()):
                try:
                    reflexion = self.chatgpt(user_prompt=reflexion_prompt,
                                             model=self.backend,
                                             temperature=self.temperature,
                                             max_tokens=self._llm_max_tokens(),
                                             json_format=True)
                    json_start = reflexion.find('{')
                    json_end = reflexion.find('}') + 1  # find the first }
                    reflexion = reflexion[json_start:json_end]
                    reflexion = json.loads(reflexion)["reflection"]
                    print("Refection:", reflexion)
                    break
                except Exception as e:
                    print(f"LLM parse/API (reflexion gen) failed: {type(e).__name__}: {e}")
                    continue

            if reflexion == "":
                self.except_cnt += 1
            self.system_prompt_text = _saved_sysprompt
        else:
            reflexion = "" #no reflection if the last step is beginning or force switch

        # Output the result with reflexion
        if getattr(self.config, "action_format", "numeric") == "paper_legacy":
            constraint_prompt = self._constraint_legacy_action(battle, cot=False)
        else:
            constraint_prompt = self._constraint_numeric_action(battle, cot=False)

        if reflexion:
            all_state_prompt = state_prompt + f"Refection on the last step: {reflexion}\n" + constraint_prompt
        else:
            all_state_prompt = state_prompt + constraint_prompt

        next_action = None
        if getattr(self.config, "action_format", "numeric") == "paper_legacy":
            self.system_prompt_text = PAPER_LEGACY_SYSTEM_PROMPT
        else:
            self.system_prompt_text = DEFAULT_BATTLE_SYSTEM_PROMPT
        print("=+=+=+=+=+=+=+=+=+=+=+=+=")
        print(all_state_prompt)
        for i in range(self._llm_max_attempts()):
            try:
                llm_output = self.chatgpt(user_prompt=all_state_prompt,
                                           model=self.backend,
                                           temperature=self.temperature,
                                           max_tokens=self._llm_max_tokens(),
                                           json_format=True)

                print("LLM output:", llm_output)
                next_action, _ = self.parse(llm_output, battle)
                if self.save_replay_dir:
                    with open(f"{self.save_replay_dir}/output.jsonl", "a") as f:
                        f.write(json.dumps({"turn": battle.turn,
                                        "system_prompt": getattr(self, "system_prompt_text", SYSTEM_PROMPT),
                                        "user_prompt": all_state_prompt,
                                        "last_user_prompt": self.last_state_prompt,
                                        "reflexion": reflexion,
                                        "llm_output": llm_output,
                                        "battle_tag": battle.battle_tag
                                        }) + "\n")
                break
            except Exception as e:
                print(f"LLM parse/API (reflexion) failed: {type(e).__name__}: {e}")
                continue

        self.last_state_prompt = state_prompt

        if next_action is None:
            self.except_cnt += 1
            next_action = self._llm_failed_fallback(battle)
        self.total_cnt += 1

        action = next_action.message.split(" ")[1]
        object = next_action.message.split(" ")[2]
        self.last_action = action + ":" + object

        return next_action

    async def choose_move(self, battle: AbstractBattle):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            _get_choose_move_thread_pool(), self._choose_move_sync, battle
        )

    def _choose_move_sync(self, battle: AbstractBattle):

        # state_prompt = self.state_translate(battle)
        # return self.choose_random_move(battle)

        if battle.active_pokemon.fainted and len(battle.available_switches) == 1:
            next_action = BattleOrder(battle.available_switches[0])
            return next_action

        # state_prompt = self.state_translate(battle)
        state_prompt = self.state_translate(battle) # add lower case

        if self.last_thought:
            state_prompt = state_prompt + f"Your thought from last step: {self.last_thought}\n"
        else:
            state_prompt = state_prompt

        # print("===================")
        # print(state_prompt)

        if self.reason_algo == "io":
            next_action = self.gen_with_io(battle, state_prompt)

        elif self.reason_algo == "cot":
            next_action = self.gen_with_cot(battle, state_prompt)

        elif self.reason_algo == "sc":
            next_action = self.gen_with_sc_cot(battle, state_prompt)

        elif self.reason_algo == "tot":
            next_action = self.gen_with_tot(battle, state_prompt)

        elif self.reason_algo == "reflexion":
            next_action = self.gen_with_reflexion(battle, state_prompt)

        else:
            raise ValueError("Unknown reason algo")

        return next_action

    def battle_summary(self):

        beat_list = []
        remain_list = []
        win_list = []
        tag_list = []
        for tag, battle in self.battles.items():
            beat_score = 0
            for mon in battle.opponent_team.values():
                beat_score += (1-mon.current_hp_fraction)

            beat_list.append(beat_score)

            remain_score = 0
            for mon in battle.team.values():
                remain_score += mon.current_hp_fraction

            remain_list.append(remain_score)
            if battle.won:
                win_list.append(1)

            tag_list.append(tag)

        return beat_list, remain_list, win_list, tag_list

    def reward_computing_helper(
        self,
        battle: AbstractBattle,
        *,
        fainted_value: float = 0.0,
        hp_value: float = 0.0,
        number_of_pokemons: int = 6,
        starting_value: float = 0.0,
        status_value: float = 0.0,
        victory_value: float = 1.0,
    ) -> float:
        """A helper function to compute rewards."""

        if battle not in self._reward_buffer:
            self._reward_buffer[battle] = starting_value
        current_value = 0

        for mon in battle.team.values():
            current_value += mon.current_hp_fraction * hp_value
            if mon.fainted:
                current_value -= fainted_value
            elif mon.status is not None:
                current_value -= status_value

        current_value += (number_of_pokemons - len(battle.team)) * hp_value

        for mon in battle.opponent_team.values():
            current_value -= mon.current_hp_fraction * hp_value
            if mon.fainted:
                current_value += fainted_value
            elif mon.status is not None:
                current_value += status_value

        current_value -= (number_of_pokemons - len(battle.opponent_team)) * hp_value

        if battle.won:
            current_value += victory_value
        elif battle.lost:
            current_value -= victory_value

        to_return = current_value - self._reward_buffer[battle] # the return value is the delta
        self._reward_buffer[battle] = current_value

        return to_return

    def choose_max_damage_move(self, battle: AbstractBattle):
        if battle.available_moves:
            best_move = max(battle.available_moves, key=lambda move: move.base_power)
            return self.create_order(best_move)
        return self.choose_random_move(battle)