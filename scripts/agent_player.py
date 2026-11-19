"""
Thesis-side helpers for a custom Showdown `Player`:

  * **BattleToolkit** — query local SQLite meta DB (`pokemon_meta_db`) and run the
    damage oracle (`damage_oracle`).
  * **ThesisAgentPlayer** — subclasses **HeuristicsPlayer**; ``build_llm_context(battle)``
    adds PokeLLMon-style KAG (move/ability/item JSON) plus optional Smogon damage ranges.
    Override `_primary_choose_move` for LLM policy; heuristic fallback unchanged.

Import order: this file prepends `repos/PokeLLMon` and `scripts/` to `sys.path` so
`src.*` resolves the same way as other thesis scripts.

Build the DB once:

    python scripts/build_pokemon_meta_db.py --gen 8

`Player` (ABC) — required implementation
----------------------------------------

Subclassers must implement exactly one abstract method:

* ``choose_move(self, battle) -> BattleOrder | Awaitable[BattleOrder]`` — return a
  legal order for the current request. Use ``self.create_order(move)``,
  ``self.create_order(pokemon)``, and optional ``dynamax=``, ``mega=``, etc.

``ThesisAgentPlayer`` subclasses **GPTPlayer** for per-turn LLM + KAG; on failure
uses **max-damage** by default, or **HeuristicsPlayer** if ``heuristic_fallback_enabled=True``.

For doubles, either implement slot logic or delegate to ``choose_random_doubles_move``.

``BattleToolkit`` uses offline dex/learnset (SQLite) and the damage oracle; species
keys match ``to_id_str(pokemon.species)`` (same as column ``species.id``).
"""

from __future__ import annotations

import asyncio
import csv
import json
import os
import random
import re
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

_ROOT = Path(__file__).resolve().parents[1]
_POKELLMON = _ROOT / "repos" / "PokeLLMon"
_SCRIPTS = Path(__file__).resolve().parent
_DEFAULT_LONG_TERM_KAG_PATH = _ROOT / "data" / "rag" / "battle_memories.jsonl"

# Bounded thread pool for async long-term KAG summarization (prevents unbounded
# thread creation when many battles finish concurrently).
_KAG_THREAD_POOL: Optional[ThreadPoolExecutor] = None
_KAG_POOL_LOCK = threading.Lock()


def _get_kag_thread_pool() -> ThreadPoolExecutor:
    global _KAG_THREAD_POOL
    if _KAG_THREAD_POOL is not None:
        return _KAG_THREAD_POOL
    with _KAG_POOL_LOCK:
        if _KAG_THREAD_POOL is None:
            max_workers = max(1, int(os.environ.get("OPENAI_LONG_TERM_MAX_CONCURRENCY", "4")))
            _KAG_THREAD_POOL = ThreadPoolExecutor(
                max_workers=max_workers, thread_name_prefix="kag-sum"
            )
    return _KAG_THREAD_POOL


# Per-turn ``choose_move`` used to run synchronously inside poke-env's single
# shared event loop thread (``POKE_LOOP``): a blocking LLM HTTP call there
# stalls *every* concurrent battle/matchup, not just this one, so real
# parallelism collapsed to ~1 in-flight call regardless of
# ``--max-concurrent``. Offload the blocking body to a worker thread so the
# event loop keeps servicing other battles while this call is in flight.
_CHOOSE_MOVE_THREAD_POOL: Optional[ThreadPoolExecutor] = None
_CHOOSE_MOVE_POOL_LOCK = threading.Lock()


def _get_choose_move_thread_pool() -> ThreadPoolExecutor:
    global _CHOOSE_MOVE_THREAD_POOL
    if _CHOOSE_MOVE_THREAD_POOL is not None:
        return _CHOOSE_MOVE_THREAD_POOL
    with _CHOOSE_MOVE_POOL_LOCK:
        if _CHOOSE_MOVE_THREAD_POOL is None:
            max_workers = max(
                1, int(os.environ.get("THESIS_CHOOSE_MOVE_MAX_WORKERS", "64"))
            )
            _CHOOSE_MOVE_THREAD_POOL = ThreadPoolExecutor(
                max_workers=max_workers, thread_name_prefix="thesis-choose-move"
            )
    return _CHOOSE_MOVE_THREAD_POOL


for _p in (_POKELLMON, _SCRIPTS):
    s = str(_p)
    if s not in sys.path:
        sys.path.insert(0, s)


def _is_transient_llm_error(exc: Exception) -> bool:
    """True for API failures worth retrying: 429, 5xx, connection/timeout.

    4xx client errors (400/401/403/404) and JSON parse failures are permanent —
    retrying them just burns time. OpenAI SDK status errors carry
    ``status_code``; connection/timeout errors are matched by class name so we
    don't need a hard import of the openai exception hierarchy here.
    """
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status in (408, 409, 429) or status >= 500
    name = type(exc).__name__
    return any(k in name for k in ("Connection", "Timeout", "RateLimit"))


# Backoff schedule (seconds, pre-jitter) — kept for reference; not used by the
# deferred-backfill persistence path (no in-run LLM retries by design).
_LONG_TERM_KAG_RETRY_DELAYS: Tuple[float, ...] = (20.0, 60.0, 150.0)

from damage_oracle import DamageOracle  # noqa: E402
from llm_api import chat_completion  # noqa: E402
from pokemon_meta_db import PokemonMetaDB, SpeciesRow  # noqa: E402

from src.data.gen_data import GenData  # noqa: E402
from src.data.normalize import to_id_str  # noqa: E402
from src.environment.abstract_battle import AbstractBattle  # noqa: E402
from src.environment.double_battle import DoubleBattle  # noqa: E402
from src.environment.move import Move  # noqa: E402
from src.environment.pokemon import Pokemon  # noqa: E402
from src.environment.status import Status  # noqa: E402
from src.player.baselines import HeuristicsPlayer  # noqa: E402
from src.player.battle_order import BattleOrder  # noqa: E402
from src.player.gpt_player import GPTPlayer, move_type_damage_wraper  # noqa: E402


def species_id(pokemon_or_name: Union[Pokemon, str]) -> str:
    """Showdown-style id (lowercase alnum) for dex / learnset keys."""
    if isinstance(pokemon_or_name, Pokemon):
        return to_id_str(pokemon_or_name.species)
    return to_id_str(str(pokemon_or_name))


_POKELLMON_STATIC = _POKELLMON / "src" / "data" / "static"

_MOVE_EFFECT_JSON: Optional[Dict[str, str]] = None
_ABILITY_EFFECT_JSON: Optional[Dict[str, str]] = None
_ITEM_EFFECT_JSON: Optional[Dict[str, str]] = None


def _load_pokellmon_static_json(relative: str) -> Dict[str, Any]:
    path = _POKELLMON_STATIC / relative
    if not path.is_file():
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def poke_llmon_move_effects() -> Dict[str, str]:
    """Same source as ``GPTPlayer``: ``src/data/static/moves/moves_effect.json``."""
    global _MOVE_EFFECT_JSON
    if _MOVE_EFFECT_JSON is None:
        _MOVE_EFFECT_JSON = _load_pokellmon_static_json("moves/moves_effect.json")
    return _MOVE_EFFECT_JSON


def poke_llmon_ability_effects() -> Dict[str, str]:
    global _ABILITY_EFFECT_JSON
    if _ABILITY_EFFECT_JSON is None:
        _ABILITY_EFFECT_JSON = _load_pokellmon_static_json("abilities/ability_effect.json")
    return _ABILITY_EFFECT_JSON


def poke_llmon_item_effects() -> Dict[str, str]:
    global _ITEM_EFFECT_JSON
    if _ITEM_EFFECT_JSON is None:
        _ITEM_EFFECT_JSON = _load_pokellmon_static_json("items/item_effect.json")
    return _ITEM_EFFECT_JSON


def _team_move_types_for_opponent_hint(battle: AbstractBattle) -> List[str]:
    """Attack-move types from your available options + bench (PokeLLMon ``team_move_type``)."""
    types: List[str] = []
    if isinstance(battle, DoubleBattle):
        for slot in battle.available_moves:
            for m in slot:
                if m.base_power > 0:
                    types.append(m.type.name)
    else:
        for m in battle.available_moves:
            if m.base_power > 0:
                types.append(m.type.name)
    for mon in battle.available_switches:
        for mv in mon.moves.values():
            if mv.base_power > 0:
                types.append(mv.type.name)
    return types


def focus_actives_for_prompt(
    battle: AbstractBattle,
) -> Tuple[Optional[Pokemon], Optional[Pokemon], List[Move]]:
    """
    Pick (active, opponent active, that slot's move list).

    Doubles: first slot index where your active is non-fainted; oracle/knowledge use that slot only.
    """
    if isinstance(battle, DoubleBattle):
        for slot in range(2):
            if not battle.active_pokemon or slot >= len(battle.active_pokemon):
                break
            act = battle.active_pokemon[slot]
            if act is None or act.fainted:
                continue
            opp = (
                battle.opponent_active_pokemon[slot]
                if battle.opponent_active_pokemon and slot < len(battle.opponent_active_pokemon)
                else None
            )
            moves = (
                list(battle.available_moves[slot])
                if battle.available_moves and slot < len(battle.available_moves)
                else []
            )
            return act, opp, moves
        return None, None, []
    moves = list(battle.available_moves) if battle.available_moves else []
    return battle.active_pokemon, battle.opponent_active_pokemon, moves


def _invert_type_chart(defense_chart: Dict[str, Dict[str, float]]) -> Dict[str, Dict[str, float]]:
    """Same construction as ``GPTPlayer`` (attack type → defense type → multiplier)."""
    attack_chart: Dict[str, Dict[str, float]] = {}
    for defense_type, defense_dict in defense_chart.items():
        for attack_type, mult in defense_dict.items():
            if attack_type not in attack_chart:
                attack_chart[attack_type] = {}
            attack_chart[attack_type][defense_type] = mult
    return attack_chart


_STATUS_TO_ORACLE: Dict[Status, str] = {
    Status.BRN: "brn",
    Status.FNT: "fnt",
    Status.FRZ: "frz",
    Status.PAR: "par",
    Status.PSN: "psn",
    Status.SLP: "slp",
    Status.TOX: "tox",
}


def _oracle_status(mon: Optional[Pokemon]) -> Optional[str]:
    if mon is None or mon.status is None:
        return None
    return _STATUS_TO_ORACLE.get(mon.status, mon.status.name.lower())


def _static_ability_blurb(ability_id: Optional[str]) -> str:
    if not ability_id:
        return ""
    data = poke_llmon_ability_effects().get(ability_id)
    if not data:
        return ""
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        return str(data.get("effect") or data.get("name") or "")
    return ""


def _static_item_blurb(item_id: Optional[str]) -> str:
    if not item_id:
        return ""
    data = poke_llmon_item_effects().get(item_id)
    if not data:
        return ""
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        return str(data.get("effect") or data.get("name") or "")
    return ""


def _format_boosts_for_oracle(boosts: Dict[str, int]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for k, v in boosts.items():
        if v != 0:
            out[k] = v
    return out


def _damage_oracle_kwargs(active: Pokemon, opp: Optional[Pokemon]) -> Dict[str, Any]:
    """Smogon-calc keyword args from live battle state (best-effort)."""
    if opp is None:
        return {}
    out: Dict[str, Any] = {
        "attacker_level": active.level,
        "defender_level": opp.level,
        "defender_hp_fraction": max(0.0, min(1.0, float(opp.current_hp_fraction))),
    }
    if active.ability:
        out["attacker_ability"] = active.ability
    if opp.ability:
        out["defender_ability"] = opp.ability
    it_a = active.item
    if isinstance(it_a, str) and it_a and it_a != "unknown_item":
        out["attacker_item"] = it_a
    it_d = opp.item
    if isinstance(it_d, str) and it_d and it_d != "unknown_item":
        out["defender_item"] = it_d
    st_a = _oracle_status(active)
    if st_a and st_a != "fnt":
        out["attacker_status"] = st_a
    st_d = _oracle_status(opp)
    if st_d and st_d != "fnt":
        out["defender_status"] = st_d
    ab = _format_boosts_for_oracle(dict(active.boosts))
    if ab:
        out["attacker_boosts"] = ab
    db = _format_boosts_for_oracle(dict(opp.boosts))
    if db:
        out["defender_boosts"] = db
    return out


def format_move_lines_pokellmon_knowledge(
    moves: Sequence[Move],
    tools: BattleToolkit,
    *,
    include_meta_row: bool = True,
) -> str:
    """
    One line per move: id, type, base power, category, accuracy, PokeLLMon effect string,
    optional SQLite row (name, pp) from ``pokemon_meta`` DB.
    """
    effects = poke_llmon_move_effects()
    lines: List[str] = []
    for m in moves:
        eff = effects.get(m.id, "")
        acc_pct = round(m.accuracy * 100) if m.accuracy is not None else None
        acc_s = f"{acc_pct}%" if acc_pct is not None else "—"
        head = (
            f"- {m.id} | {m.type.name} | BP:{m.base_power} | {m.category.name} | Acc:{acc_s}"
        )
        if eff:
            head += f"\n  Effect (PokeLLMon): {eff}"
        if include_meta_row:
            try:
                row = tools.get_move_dict(m.id)
            except (FileNotFoundError, OSError):
                row = None
            if row:
                head += (
                    f"\n  Meta: {row.get('name', m.id)} | PP:{row.get('pp', '—')}"
                )
        lines.append(head)
    return "\n".join(lines) if lines else "(no moves in request)"


def build_thesis_kag_text(
    battle: AbstractBattle,
    tools: BattleToolkit,
    gen_data: GenData,
    *,
    format_label: str = "?",
    knowledge: bool = True,
    include_damage: bool = True,
    compact: bool = False,
    extension_only: bool = False,
) -> str:
    """
    PokeLLMon-style static KAG (type chart + move effects) plus optional Smogon damage table.

    Does **not** replace full ``state_translate``; append this block to your LLM user prompt.

    When ``compact=True``, only adds ability/item blurbs (and optional damage oracle)
    that are **not** already in ``state_translate`` — avoids duplicating move effects
    and type-chart text on every turn.

    When ``extension_only=True`` (non-compact), the thesis-only *extension* blocks are
    kept (ability/item blurbs) while the blocks duplicating PokeLLMon-regular
    knowledge (type-matchup hint, per-move effect lines) are omitted. Pair with
    ``config.knowledge=False`` so ``state_translate`` also drops the regular
    knowledge: the resulting prompt contains exactly Extended minus Regular
    (ability/item descriptions + damage-oracle appendix). Used by the lt0_w
    retrieval-information ablation player.
    """
    active, opp, moves = focus_actives_for_prompt(battle)
    if active is None:
        return "(Thesis KAG: no active Pokémon in this request.)"

    if compact:
        parts: List[str] = []
        if knowledge and opp is not None:
            ab = _static_ability_blurb(active.ability)
            if ab:
                parts.append(f"**Your ability** ({active.ability}): {ab}")
            ob = _static_ability_blurb(opp.ability)
            if ob:
                parts.append(f"**Opponent ability** ({opp.ability}): {ob}")
            ai = _static_item_blurb(active.item if isinstance(active.item, str) else None)
            if ai:
                parts.append(f"**Your item**: {ai}")
            oi = _static_item_blurb(opp.item if isinstance(opp.item, str) else None)
            if oi:
                parts.append(f"**Opponent item**: {oi}")
        if include_damage and opp is not None:
            atk_moves = [m for m in moves if m.base_power and m.base_power > 0]
            if atk_moves:
                kwa = _damage_oracle_kwargs(active, opp)
                kwa.setdefault("gen", gen_data.gen)
                try:
                    block = tools.damage_prompt_block(
                        species_id(active),
                        species_id(opp),
                        [m.id for m in atk_moves],
                        extreme_corners=True,
                        **kwa,
                    )
                    parts.append("**Estimated damage:**\n" + block)
                except Exception as exc:
                    parts.append(f"**Estimated damage:** unavailable ({exc}).")
        return ("\n\n".join(parts) + "\n") if parts else ""

    defense_chart = gen_data.type_chart
    attack_chart = _invert_type_chart(defense_chart)
    parts: List[str] = [
        f"### Thesis KAG (format={format_label}, turn={battle.turn})",
        f"**Active:** {active.species}  |  **Opponent:** {opp.species if opp else '?'}",
    ]

    if knowledge:
        if opp is not None:
            ab = _static_ability_blurb(active.ability)
            if ab:
                parts.append(f"**Your ability** ({active.ability}): {ab}")
            ob = _static_ability_blurb(opp.ability)
            if ob:
                parts.append(f"**Opponent ability** ({opp.ability}): {ob}")
            ai = _static_item_blurb(active.item if isinstance(active.item, str) else None)
            if ai:
                parts.append(f"**Your item**: {ai}")
            oi = _static_item_blurb(opp.item if isinstance(opp.item, str) else None)
            if oi:
                parts.append(f"**Opponent item**: {oi}")

        if not extension_only:
            team_types = _team_move_types_for_opponent_hint(battle)
            if opp is not None:
                type_hint = move_type_damage_wraper(
                    opp,
                    defense_chart,
                    attack_chart,
                    team_types or None,
                )
                if type_hint.strip():
                    parts.append("**Type matchup (attacking types you might use vs opponent):**\n" + type_hint)

            parts.append("**Moves (this slot)**:\n" + format_move_lines_pokellmon_knowledge(moves, tools))

    if include_damage and opp is not None:
        atk_moves = [m for m in moves if m.base_power and m.base_power > 0]
        status_moves = [m for m in moves if not m.base_power or m.base_power <= 0]
        if status_moves:
            parts.append(
                "**Non-damaging moves (no damage roll):** "
                + ", ".join(m.id for m in status_moves)
            )
        move_ids = [m.id for m in atk_moves]
        if not move_ids:
            parts.append(
                "**Estimated damage (Smogon @smogon/calc):** no attacking moves in request."
            )
        else:
            kwa = _damage_oracle_kwargs(active, opp)
            kwa.setdefault("gen", gen_data.gen)
            try:
                block = tools.damage_prompt_block(
                    species_id(active),
                    species_id(opp),
                    move_ids,
                    extreme_corners=True,
                    **kwa,
                )
                parts.append("**Estimated damage (ranges; unknown EVs / corner scenarios):**\n" + block)
            except Exception as exc:
                parts.append(
                    f"**Estimated damage:** unavailable ({exc}). "
                    "Install oracle deps or set DAMAGE_ORACLE_URL; see scripts/damage_oracle.py."
                )
    elif include_damage and opp is None:
        parts.append("**Estimated damage:** skipped (no opponent active).")

    return "\n\n".join(parts) + "\n"


LONG_TERM_KAG_SYSTEM_PROMPT = """You write compact JSON battle memories for long-term retrieval in Gen 8 Random Battle.
Use only the provided facts. Do not invent unrevealed sets or hidden information.

Return exactly one JSON object. Keep it small (fits in ~1200 tokens):
- summary: at most 2 sentences.
- tactical_lessons: at most 2 items. Prefer SITUATIONAL/PREDICTIVE lessons over pokedex trivia.
  Good lessons describe opponent intent, decision windows, or matchup-level patterns, e.g.:
    * "Opponent likely predicts our switch to <wall> and clicks a coverage move that hits it."
    * "Opponent's <move> can KO our active <mon>; decide whether to preserve or pivot."
    * "Opponent sets hazards aggressively (spikes / stealth rock) — punish with hazard removal or pressure."
    * "Opponent runs sub + toxic stall on <mon>; status moves are wasted, click breakers."
  Avoid lessons that any LLM already knows from the pokedex (e.g. "Garchomp is weak to ice").
  Each item: type, subject, object, claim, evidence (array of 1-2 short strings), confidence (0-1), tags (array).
- mistakes: at most 1 item with turn, claim, evidence (1 string), confidence.
- retrieval_keys: species, moves, abilities, items, concepts (each array, max 5 strings).
  `concepts` should capture archetype/playstyle tags useful for retrieval (e.g. "hazard_stack",
  "sub_stall", "trick_room", "screens_setup", "choice_locked", "weather_team").
- our_mon_weights: dict mapping each of OUR pokemon (species_id, lowercase alnum) to an integer 1-10.
  10 = matchup-defining / clutch, 5 = average contribution, 1 = irrelevant / dead weight.
- opp_mon_weights: dict mapping each REVEALED opponent pokemon (species_id) to an integer 1-10.
  10 = primary threat that drove the matchup, 5 = ordinary, 1 = non-threat.
- IMPORTANT: our_mon_weights and opp_mon_weights MUST share the SAME 1-10 scale. A score reflects
  the absolute strategic impact of that pokemon on this battle's outcome, regardless of side.
  In Random Battle, where the opponent's team is partially revealed, a primary opposing threat
  typically deserves a higher score than an average member of your own team, reflecting its
  information density and impact.

Output valid JSON only. No markdown. No trailing commas.
"""

LONG_TERM_KAG_SYSTEM_PROMPT_COMPACT = LONG_TERM_KAG_SYSTEM_PROMPT + (
    "\nRETRY: previous output was invalid or truncated. "
    "Return minimal JSON only: 1-sentence summary, 1 tactical_lesson, mistakes=[]."
)


# ---------------------------------------------------------------------------
# Long-term memory retrieval — situational similarity for gen8randombattle.
#
# Per-mon similarity = alpha * stat_sim + (1 - alpha) * categorical_sim
#   stat_sim         : exp(-L2(normalized base_stats + current_hp_fraction))
#   categorical_sim  : Tanimoto over (types | ability | status), each token
#                      namespaced so e.g. type:fire and ability:fire-prefix can't
#                      collide.
# Team similarity = symmetric bipartite max-match average over the two sides.
# Memory-row score = opp_weight * opp_team_sim + (1 - opp_weight) * our_team_sim
# ---------------------------------------------------------------------------

_BASE_STAT_KEYS: Tuple[str, ...] = ("hp", "atk", "def", "spa", "spd", "spe")
# Normalize base stats by ~typical max so each axis contributes O(1) before L2.
_BASE_STAT_SCALE: float = 100.0


def _ns_tokens(prefix: str, items: Optional[Sequence[Optional[str]]]) -> Set[str]:
    if not items:
        return set()
    out: Set[str] = set()
    for x in items:
        if x is None:
            continue
        s = str(x).strip().lower()
        if s and s != "none" and s != "unknown_item":
            out.add(f"{prefix}:{s}")
    return out


def _mon_categorical_set(mon: Dict[str, Any]) -> Set[str]:
    """Stable categorical token set for a memory-dict-style mon."""
    tokens: Set[str] = set()
    tokens |= _ns_tokens("type", mon.get("types") or [])
    tokens |= _ns_tokens("ability", [mon.get("ability")])
    tokens |= _ns_tokens("status", [mon.get("status")])
    return tokens


def _tanimoto(a: Set[str], b: Set[str]) -> float:
    if not a and not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _mon_stat_vec(mon: Dict[str, Any]) -> Optional[List[float]]:
    bs = mon.get("base_stats") or {}
    if not bs:
        return None
    vec: List[float] = []
    for k in _BASE_STAT_KEYS:
        v = bs.get(k)
        try:
            vec.append(float(v) / _BASE_STAT_SCALE if v is not None else 0.0)
        except (TypeError, ValueError):
            vec.append(0.0)
    hp_frac = mon.get("hp_fraction")
    try:
        vec.append(float(hp_frac) if hp_frac is not None else 1.0)
    except (TypeError, ValueError):
        vec.append(1.0)
    return vec


def _stat_similarity(mon_a: Dict[str, Any], mon_b: Dict[str, Any]) -> float:
    va = _mon_stat_vec(mon_a)
    vb = _mon_stat_vec(mon_b)
    if va is None or vb is None:
        return 0.0
    d2 = 0.0
    for x, y in zip(va, vb):
        d2 += (x - y) ** 2
    # exp(-d) keeps similarity in (0, 1]; with normalized stats typical d ~ 0.3-1.5.
    import math

    return math.exp(-math.sqrt(d2))


def _mon_similarity(
    mon_a: Dict[str, Any], mon_b: Dict[str, Any], alpha: float
) -> float:
    cat = _tanimoto(_mon_categorical_set(mon_a), _mon_categorical_set(mon_b))
    stat = _stat_similarity(mon_a, mon_b)
    a = max(0.0, min(1.0, alpha))
    return a * stat + (1.0 - a) * cat


def _team_similarity(
    side_a: Sequence[Dict[str, Any]],
    side_b: Sequence[Dict[str, Any]],
    alpha: float,
) -> float:
    """Symmetric bipartite max-match average. O(|a|*|b|)."""
    if not side_a or not side_b:
        return 0.0

    def best_match_avg(left: Sequence[Dict[str, Any]], right: Sequence[Dict[str, Any]]) -> float:
        if not left:
            return 0.0
        total = 0.0
        for la in left:
            best = 0.0
            for rb in right:
                s = _mon_similarity(la, rb, alpha)
                if s > best:
                    best = s
            total += best
        return total / len(left)

    return 0.5 * (best_match_avg(side_a, side_b) + best_match_avg(side_b, side_a))


def _memory_row_teams(row: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Teams stored for retrieval (schema v2) or species-only fallback (schema v1)."""
    mem_our = row.get("our_team") or []
    mem_opp = row.get("opponent_team") or []
    if not isinstance(mem_our, list):
        mem_our = []
    if not isinstance(mem_opp, list):
        mem_opp = []
    if mem_our or mem_opp:
        return mem_our, mem_opp
    ctx = row.get("team_context") or {}
    if not isinstance(ctx, dict):
        return [], []
    return (
        [{"species": s} for s in ctx.get("our_revealed_species", []) if s],
        [{"species": s} for s in ctx.get("opponent_revealed_species", []) if s],
    )


# Default per-mon weight for the unified-weighted retrieval mode.
# Used when a memory row stores weights for some but not all mons (LLM omission).
_DEFAULT_MON_WEIGHT: float = 5.0


def _row_mon_weight_map(row: Dict[str, Any], side: str) -> Dict[str, float]:
    """Pull the (sanitized) per-mon weight dict for one side from a memory row.

    `side` is "our" or "opp". Returns species_id -> float in [1, 10].
    Missing / malformed entries simply absent — callers default to _DEFAULT_MON_WEIGHT.
    """
    key = "our_mon_weights" if side == "our" else "opp_mon_weights"
    raw = row.get(key)
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, float] = {}
    for sp, val in raw.items():
        if not isinstance(sp, str):
            continue
        try:
            v = float(val)
        except (TypeError, ValueError):
            continue
        # Clamp to the documented 1..10 range; tolerate floats too.
        if v < 0.0:
            v = 0.0
        out[sp.lower()] = v
    return out


def _weighted_unified_score(
    our_query: Sequence[Dict[str, Any]],
    opp_query: Sequence[Dict[str, Any]],
    mem_our: Sequence[Dict[str, Any]],
    mem_opp: Sequence[Dict[str, Any]],
    *,
    alpha: float,
    weights_our: Dict[str, float],
    weights_opp: Dict[str, float],
) -> float:
    """Single-pool weighted similarity.

    Forward (query → memory): per-side mean, then averaged across sides present.
    Query side has no LLM weights → uniform.

    Backward (memory → query): per-mon contribution weighted by the memory's stored
    weight (default _DEFAULT_MON_WEIGHT), summed across BOTH sides into a single
    weighted average. This is the mechanism that absorbs the old `opp_weight` knob:
    the relative influence of own vs opp emerges from the LLM's per-mon scoring.
    """
    # ---------- forward: uniform, per-side mean, then mean over sides ----------
    fwd_parts: List[float] = []
    if our_query and mem_our:
        fwd_parts.append(
            sum(max(_mon_similarity(q, m, alpha) for m in mem_our) for q in our_query)
            / len(our_query)
        )
    if opp_query and mem_opp:
        fwd_parts.append(
            sum(max(_mon_similarity(q, m, alpha) for m in mem_opp) for q in opp_query)
            / len(opp_query)
        )
    fwd = sum(fwd_parts) / len(fwd_parts) if fwd_parts else 0.0

    # ---------- backward: weighted across union of memory mons ----------
    bwd_num = 0.0
    bwd_den = 0.0
    for m in mem_our:
        if not our_query:
            continue
        w = weights_our.get(str(m.get("species", "")).lower(), _DEFAULT_MON_WEIGHT)
        best = max(_mon_similarity(m, q, alpha) for q in our_query)
        bwd_num += w * best
        bwd_den += w
    for m in mem_opp:
        if not opp_query:
            continue
        w = weights_opp.get(str(m.get("species", "")).lower(), _DEFAULT_MON_WEIGHT)
        best = max(_mon_similarity(m, q, alpha) for q in opp_query)
        bwd_num += w * best
        bwd_den += w
    bwd = bwd_num / bwd_den if bwd_den else 0.0

    return 0.5 * (fwd + bwd)


def _score_memory_row(
    row: Dict[str, Any],
    *,
    our_query: Sequence[Dict[str, Any]],
    opp_query: Sequence[Dict[str, Any]],
    alpha: float,
    use_mon_weights: bool = True,
    opp_weight: float = 0.7,
) -> float:
    """Score a stored memory row against the current battle query.

    When `use_mon_weights=True` (default), uses the unified weighted scoring that
    absorbs the old `opp_weight` knob into the LLM-emitted per-mon weights stored
    on the memory row.

    When `use_mon_weights=False`, falls back to the legacy split:
        score = (1-opp_weight) * our_team_sim + opp_weight * opp_team_sim
    Kept for ablation against the previous design.
    """
    mem_our, mem_opp = _memory_row_teams(row)

    if use_mon_weights:
        weights_our = _row_mon_weight_map(row, "our")
        weights_opp = _row_mon_weight_map(row, "opp")
        return _weighted_unified_score(
            our_query, opp_query, mem_our, mem_opp,
            alpha=alpha, weights_our=weights_our, weights_opp=weights_opp,
        )

    our_sim = _team_similarity(our_query, mem_our, alpha)
    opp_sim = _team_similarity(opp_query, mem_opp, alpha) if opp_query else 0.0
    if not opp_query:
        return our_sim
    w = max(0.0, min(1.0, opp_weight))
    return w * opp_sim + (1.0 - w) * our_sim


def _status_name(mon: Pokemon) -> Optional[str]:
    if mon.status is None:
        return None
    return mon.status.name.lower()


def _safe_hp_fraction(mon: Pokemon) -> Optional[float]:
    try:
        return round(float(mon.current_hp_fraction), 4)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _pokemon_memory_dict(mon: Pokemon) -> Dict[str, Any]:
    """Compact, serializable Pokemon state for battle-end memory summarization."""
    moves = sorted(mon.moves.keys()) if getattr(mon, "moves", None) else []
    item = mon.item if isinstance(mon.item, str) and mon.item != "unknown_item" else None
    # Types: tuple of PokemonType (type_2 may be None). Lower-cased name strings; drop None.
    types_list: List[str] = []
    try:
        for t in mon.types:
            if t is not None:
                # PokemonType is an enum with .name
                name = getattr(t, "name", None) or str(t)
                types_list.append(str(name).lower())
    except Exception:
        types_list = []
    base_stats = dict(mon.base_stats) if getattr(mon, "base_stats", None) else {}
    return {
        "species": species_id(mon),
        "display_name": mon.species,
        "active": mon.active,
        "fainted": mon.fainted,
        "hp_fraction": _safe_hp_fraction(mon),
        "status": _status_name(mon),
        "ability": mon.ability,
        "item": item,
        "moves": moves,
        "boosts": {k: v for k, v in mon.boosts.items() if v},
        "types": types_list,
        "base_stats": base_stats,
    }


def _battle_result(battle: AbstractBattle) -> str:
    if battle.won:
        return "win"
    if battle.lost:
        return "loss"
    if battle.finished:
        return "tie"
    return "unfinished"


def _battle_replay_lines(battle: AbstractBattle, max_lines: int) -> List[str]:
    raw = getattr(battle, "_replay_data", None)
    if not raw:
        return []
    lines = ["|".join(parts) for parts in raw if isinstance(parts, list)]
    return lines[-max_lines:] if max_lines > 0 else lines


def build_battle_memory_input(
    battle: AbstractBattle,
    *,
    format_label: str,
    max_history_chars: int = 12000,
    max_replay_lines: int = 120,
) -> Dict[str, Any]:
    """
    Deterministic facts given to the model before long-term KAG summarization.

    This is the guardrail: the model summarizes facts we extracted instead of
    freely hallucinating from a vague instruction.
    """
    history = getattr(battle, "battle_msg_history", "") or ""
    if max_history_chars > 0 and len(history) > max_history_chars:
        history = history[-max_history_chars:]
    replay_lines = _battle_replay_lines(battle, max_replay_lines)
    our_team = [_pokemon_memory_dict(mon) for mon in battle.team.values()]
    opp_team = [_pokemon_memory_dict(mon) for mon in battle.opponent_team.values()]
    source_payload = {
        "history": history,
        "replay_lines": replay_lines,
        "our_team": our_team,
        "opponent_team": opp_team,
    }
    source_hash = sha256(
        json.dumps(source_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return {
        "schema_version": 1,
        "battle_tag": battle.battle_tag,
        "format": format_label,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "result": _battle_result(battle),
        "turns": battle.turn,
        "our_team": our_team,
        "opponent_team": opp_team,
        "battle_msg_history": history,
        "replay_tail": replay_lines,
        "source": {
            "battle_msg_history_hash": source_hash,
            "used_raw_replay": bool(replay_lines),
        },
    }


def build_battle_memory_prompt(memory_input: Dict[str, Any], *, compact: bool = False) -> str:
    payload = json.dumps(memory_input, ensure_ascii=False, separators=(",", ":"))
    if compact:
        return (
            "Summarize this battle into minimal long-term memory JSON.\n"
            f"BATTLE_FACTS_JSON:{payload}\n"
        )
    return (
        "Summarize this finished Pokemon battle into long-term retrieval memory.\n"
        "Use only the facts below.\n\n"
        f"BATTLE_FACTS_JSON:{payload}\n"
    )


def _strip_code_fences(text: str) -> str:
    t = text.strip()
    if not t.startswith("```"):
        return t
    lines = t.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip().startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _repair_json_text(text: str) -> str:
    """Best-effort fixes for common LLM JSON mistakes."""
    text = _strip_code_fences(text)
    text = re.sub(r",\s*}", "}", text)
    text = re.sub(r",\s*]", "]", text)
    return text


def _close_json_suffix(fragment: str) -> str:
    """Append closers for unclosed strings/brackets (stack order, not naive counts)."""
    stack: List[str] = []
    in_string = False
    escape = False
    for ch in fragment:
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]" and stack and stack[-1] == ch:
            stack.pop()
    suffix: List[str] = []
    if in_string:
        suffix.append('"')
    suffix.extend(reversed(stack))
    return "".join(suffix)


def _try_parse_json_dict(candidate: str) -> Optional[Dict[str, Any]]:
    for text in (candidate, _repair_json_text(candidate)):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None


def _salvage_truncated_json_object(text: str) -> Optional[Dict[str, Any]]:
    start = text.find("{")
    if start < 0:
        return None
    fragment = text[start:]

    close = _close_json_suffix(fragment)
    for extra in (close, close + "}", close + "]}"):
        parsed = _try_parse_json_dict(fragment + extra)
        if parsed is not None:
            return parsed

    # Peel back from the end: common when the model truncates mid-field.
    trimmed = fragment.rstrip()
    for _ in range(min(400, len(trimmed))):
        if not trimmed:
            break
        trimmed = trimmed.rstrip(", \n\r\t")
        if trimmed and trimmed[-1] in "{[":
            trimmed = trimmed[:-1]
        close = _close_json_suffix(trimmed)
        parsed = _try_parse_json_dict(trimmed + close)
        if parsed is not None:
            return parsed
        trimmed = trimmed[:-1]
    return None


def _extract_json_object(text: str) -> Dict[str, Any]:
    """Parse a JSON object from model output with repair and salvage fallbacks."""
    text = _strip_code_fences(text)
    candidates: List[str] = []
    if text:
        candidates.append(text)
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start : end + 1])

    seen: Set[str] = set()
    for raw in candidates:
        for candidate in (raw, _repair_json_text(raw)):
            if candidate in seen:
                continue
            seen.add(candidate)
            try:
                obj = json.loads(candidate)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue

    start = text.find("{")
    if start >= 0:
        fragment = text[start:]
        closed = fragment + _close_json_suffix(fragment)
        for candidate in (closed, _repair_json_text(closed)):
            parsed = _try_parse_json_dict(candidate)
            if parsed is not None:
                return parsed

    salvaged = _salvage_truncated_json_object(text)
    if salvaged is not None:
        return salvaged
    raise json.JSONDecodeError("Could not parse long-term KAG JSON", text, 0)


def _as_str_list(value: Any) -> List[str]:
    if not isinstance(value, list):
        return []
    return [str(v) for v in value if v is not None]


def _confidence(value: Any) -> float:
    try:
        score = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, score))


def normalize_battle_memory(
    model_obj: Dict[str, Any],
    memory_input: Dict[str, Any],
    *,
    model_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate and wrap the model JSON before appending to JSONL."""
    lessons: List[Dict[str, Any]] = []
    for item in model_obj.get("tactical_lessons", []):
        if not isinstance(item, dict):
            continue
        claim = str(item.get("claim", "")).strip()
        evidence = _as_str_list(item.get("evidence"))
        if not claim:
            continue
        if not evidence:
            evidence = [claim]
        lessons.append(
            {
                "type": str(item.get("type", "general")),
                "subject": str(item.get("subject", "")),
                "object": str(item.get("object", "")),
                "claim": claim,
                "evidence": evidence,
                "confidence": _confidence(item.get("confidence")),
                "tags": _as_str_list(item.get("tags")),
            }
        )

    mistakes: List[Dict[str, Any]] = []
    for item in model_obj.get("mistakes", []):
        if not isinstance(item, dict):
            continue
        claim = str(item.get("claim", "")).strip()
        evidence = _as_str_list(item.get("evidence"))
        if not claim:
            continue
        if not evidence:
            evidence = [claim]
        mistakes.append(
            {
                "turn": item.get("turn"),
                "claim": claim,
                "evidence": evidence,
                "confidence": _confidence(item.get("confidence")),
            }
        )

    retrieval = model_obj.get("retrieval_keys", {})
    if not isinstance(retrieval, dict):
        retrieval = {}

    # Per-mon attention weights (v3, unified weighted retrieval). The summarizer LLM
    # is instructed to emit 1-10 scores for each of OUR and the REVEALED OPPONENT mons.
    # We sanitize here: drop non-numeric, clamp to [0, 10], lowercase the species id,
    # and keep only mons actually present in the persisted teams (defense-in-depth).
    def _clean_weights(raw: Any, allowed_species: Set[str]) -> Dict[str, float]:
        if not isinstance(raw, dict):
            return {}
        out: Dict[str, float] = {}
        for sp, val in raw.items():
            if not isinstance(sp, str):
                continue
            sp_id = sp.lower()
            if allowed_species and sp_id not in allowed_species:
                continue
            try:
                v = float(val)
            except (TypeError, ValueError):
                continue
            v = max(0.0, min(10.0, v))
            out[sp_id] = v
        return out

    _our_team = memory_input.get("our_team", []) or []
    _opp_team = memory_input.get("opponent_team", []) or []
    _our_species: Set[str] = {str(m.get("species", "")).lower() for m in _our_team if m.get("species")}
    _opp_species: Set[str] = {str(m.get("species", "")).lower() for m in _opp_team if m.get("species")}
    our_mon_weights = _clean_weights(model_obj.get("our_mon_weights"), _our_species)
    opp_mon_weights = _clean_weights(model_obj.get("opp_mon_weights"), _opp_species)

    source = dict(memory_input.get("source", {}))
    if model_name:
        source["model"] = model_name

    return {
        "schema_version": 3,
        "battle_tag": memory_input["battle_tag"],
        "format": memory_input["format"],
        "created_at": memory_input["created_at"],
        "result": memory_input["result"],
        "turns": memory_input["turns"],
        "team_context": {
            "our_revealed_species": [m["species"] for m in memory_input["our_team"]],
            "opponent_revealed_species": [m["species"] for m in memory_input["opponent_team"]],
        },
        # Full per-mon dicts (incl. types + base_stats) — needed for similarity retrieval.
        "our_team": _our_team,
        "opponent_team": _opp_team,
        # v3: per-mon attention weights for unified weighted retrieval.
        "our_mon_weights": our_mon_weights,
        "opp_mon_weights": opp_mon_weights,
        "summary": str(model_obj.get("summary", "")).strip(),
        "tactical_lessons": lessons,
        "mistakes": mistakes,
        "retrieval_keys": {
            "species": _as_str_list(retrieval.get("species")),
            "moves": _as_str_list(retrieval.get("moves")),
            "abilities": _as_str_list(retrieval.get("abilities")),
            "items": _as_str_list(retrieval.get("items")),
            "concepts": _as_str_list(retrieval.get("concepts")),
        },
        "source": source,
    }


def append_jsonl(path: Union[str, Path], row: Dict[str, Any]) -> None:
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def read_jsonl_rows(path: Union[str, Path]) -> List[Dict[str, Any]]:
    p = Path(path).expanduser()
    if not p.is_file():
        return []
    rows: List[Dict[str, Any]] = []
    with open(p, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _memory_has_mon_attention(rows: Sequence[Dict[str, Any]]) -> bool:
    for row in rows:
        our = row.get("our_mon_weights")
        opp = row.get("opp_mon_weights")
        if isinstance(our, dict) and our:
            return True
        if isinstance(opp, dict) and opp:
            return True
    return False


def build_attention_table_rows(
    memory_rows: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Return (per-memory attention records, flat species×weight rows)."""
    per_memory: List[Dict[str, Any]] = []
    flat: List[Dict[str, Any]] = []
    for idx, row in enumerate(memory_rows, start=1):
        our = row.get("our_mon_weights") if isinstance(row.get("our_mon_weights"), dict) else {}
        opp = row.get("opp_mon_weights") if isinstance(row.get("opp_mon_weights"), dict) else {}
        if not our and not opp:
            continue
        per_memory.append(
            {
                "memory_index": idx,
                "battle_tag": row.get("battle_tag"),
                "created_at": row.get("created_at"),
                "result": row.get("result"),
                "our_mon_weights": our,
                "opp_mon_weights": opp,
                "summary": row.get("summary", ""),
            }
        )
        for side, weights in (("our", our), ("opp", opp)):
            for species, weight in weights.items():
                flat.append(
                    {
                        "memory_index": idx,
                        "battle_tag": row.get("battle_tag"),
                        "side": side,
                        "species": species,
                        "weight": weight,
                    }
                )
    return per_memory, flat


def archive_long_term_kag_matchup_snapshot(
    *,
    memory_path: Union[str, Path],
    archive_root: Union[str, Path],
    matchup: str,
    player_name: str,
    battles_completed: int,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """
    Copy live matchup memory JSONL and (if present) per-mon attention tables to
    ``archive_root/<matchup>/<player_name>/``.

    Live file under ``memories/`` keeps updating during the matchup; snapshots are
    written once when the pool marks the matchup complete.
    """
    src = Path(memory_path).expanduser()
    if not src.is_file():
        return {}

    dest_dir = Path(archive_root).expanduser() / matchup / player_name
    dest_dir.mkdir(parents=True, exist_ok=True)
    written: Dict[str, str] = {}

    memory_copy = dest_dir / "memory.jsonl"
    shutil.copy2(src, memory_copy)
    written["memory_snapshot"] = str(memory_copy)

    memory_rows = read_jsonl_rows(src)
    snapshot_meta: Dict[str, Any] = {
        "matchup": matchup,
        "player_name": player_name,
        "battles_completed": battles_completed,
        "memory_rows": len(memory_rows),
        "has_mon_attention": _memory_has_mon_attention(memory_rows),
        "archived_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if meta:
        snapshot_meta.update(meta)

    if snapshot_meta["has_mon_attention"]:
        per_memory, flat = build_attention_table_rows(memory_rows)
        attn_jsonl = dest_dir / "attention_table.jsonl"
        with open(attn_jsonl, "w", encoding="utf-8") as f:
            for rec in per_memory:
                f.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
        written["attention_table_jsonl"] = str(attn_jsonl)

        attn_csv = dest_dir / "attention_table.csv"
        with open(attn_csv, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["memory_index", "battle_tag", "side", "species", "weight"],
            )
            writer.writeheader()
            for row in flat:
                writer.writerow(row)
        written["attention_table_csv"] = str(attn_csv)
        snapshot_meta["attention_memory_rows"] = len(per_memory)
        snapshot_meta["attention_flat_rows"] = len(flat)

    meta_path = dest_dir / "snapshot_meta.json"
    meta_path.write_text(
        json.dumps(snapshot_meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    written["snapshot_meta"] = str(meta_path)
    return written


# ---------------------------------------------------------------------------
# Pre-computed memory row features (avoids re-computing stat vectors and
# categorical token sets on every retrieval call).
# ---------------------------------------------------------------------------


@dataclass
class _PrecomputedMon:
    species: str
    stat_vec: Optional[List[float]]
    categorical: Set[str]
    raw: Dict[str, Any]


@dataclass
class _PrecomputedRow:
    our_mons: List[_PrecomputedMon]
    opp_mons: List[_PrecomputedMon]
    weights_our: Dict[str, float]
    weights_opp: Dict[str, float]
    result: str
    row: Dict[str, Any]


def _precompute_mon(mon: Dict[str, Any]) -> _PrecomputedMon:
    return _PrecomputedMon(
        species=str(mon.get("species", "")).lower(),
        stat_vec=_mon_stat_vec(mon),
        categorical=_mon_categorical_set(mon),
        raw=mon,
    )


def _precompute_row(row: Dict[str, Any]) -> _PrecomputedRow:
    mem_our, mem_opp = _memory_row_teams(row)
    return _PrecomputedRow(
        our_mons=[_precompute_mon(m) for m in mem_our],
        opp_mons=[_precompute_mon(m) for m in mem_opp],
        weights_our=_row_mon_weight_map(row, "our"),
        weights_opp=_row_mon_weight_map(row, "opp"),
        result=str(row.get("result", "")),
        row=row,
    )


def _mon_similarity_precomputed(pa: _PrecomputedMon, raw_b: Dict[str, Any], alpha: float) -> float:
    """Fast similarity using pre-computed features for side a."""
    vb = _mon_stat_vec(raw_b)
    if pa.stat_vec is None or vb is None:
        stat = 0.0
    else:
        d2 = 0.0
        for x, y in zip(pa.stat_vec, vb):
            d2 += (x - y) ** 2
        import math
        stat = math.exp(-math.sqrt(d2))
    cat_b = _mon_categorical_set(raw_b)
    cat = _tanimoto(pa.categorical, cat_b)
    a = max(0.0, min(1.0, alpha))
    return a * stat + (1.0 - a) * cat


def _mon_similarity_both_precomputed(pa: _PrecomputedMon, pb: _PrecomputedMon, alpha: float) -> float:
    """Fast similarity when both sides are pre-computed."""
    if pa.stat_vec is None or pb.stat_vec is None:
        stat = 0.0
    else:
        d2 = 0.0
        for x, y in zip(pa.stat_vec, pb.stat_vec):
            d2 += (x - y) ** 2
        import math
        stat = math.exp(-math.sqrt(d2))
    cat = _tanimoto(pa.categorical, pb.categorical)
    a = max(0.0, min(1.0, alpha))
    return a * stat + (1.0 - a) * cat


def _score_precomputed_row(
    prow: _PrecomputedRow,
    *,
    our_query: Sequence[Dict[str, Any]],
    opp_query: Sequence[Dict[str, Any]],
    alpha: float,
    use_mon_weights: bool = True,
    opp_weight: float = 0.7,
) -> float:
    """Score a pre-computed memory row against the current battle query."""
    if use_mon_weights:
        # Unified weighted scoring using pre-computed features for memory side.
        fwd_parts: List[float] = []
        if our_query and prow.our_mons:
            fwd_parts.append(
                sum(max(_mon_similarity_precomputed(m, q, alpha) for m in prow.our_mons) for q in our_query)
                / len(our_query)
            )
        if opp_query and prow.opp_mons:
            fwd_parts.append(
                sum(max(_mon_similarity_precomputed(m, q, alpha) for m in prow.opp_mons) for q in opp_query)
                / len(opp_query)
            )
        fwd = sum(fwd_parts) / len(fwd_parts) if fwd_parts else 0.0

        bwd_num = 0.0
        bwd_den = 0.0
        for m in prow.our_mons:
            if not our_query:
                continue
            w = prow.weights_our.get(m.species, _DEFAULT_MON_WEIGHT)
            best = max(_mon_similarity_precomputed(m, q, alpha) for q in our_query)
            bwd_num += w * best
            bwd_den += w
        for m in prow.opp_mons:
            if not opp_query:
                continue
            w = prow.weights_opp.get(m.species, _DEFAULT_MON_WEIGHT)
            best = max(_mon_similarity_precomputed(m, q, alpha) for q in opp_query)
            bwd_num += w * best
            bwd_den += w
        bwd = bwd_num / bwd_den if bwd_den else 0.0
        return 0.5 * (fwd + bwd)

    # Legacy split scoring.
    our_sim = _team_similarity(our_query, [m.raw for m in prow.our_mons], alpha)
    opp_sim = _team_similarity(opp_query, [m.raw for m in prow.opp_mons], alpha) if opp_query else 0.0
    if not opp_query:
        return our_sim
    w = max(0.0, min(1.0, opp_weight))
    return w * opp_sim + (1.0 - w) * our_sim


class BattleToolkit:
    """
    Read-only Pokémon reference + damage oracle.

    * Meta DB: `scripts/build_pokemon_meta_db.py --gen 8` → `data/pokemon_meta.sqlite`
      (override with env `POKEMON_META_DB` or constructor `meta_db_path`).
    * Damage: Node + `@smogon/calc`; optional HTTP via `DAMAGE_ORACLE_URL` (see `damage_oracle.py`).
    """

    def __init__(
        self,
        *,
        meta_db_path: Optional[Path] = None,
        oracle: Optional[DamageOracle] = None,
        oracle_gen: int = 8,
    ) -> None:
        self._meta_path = meta_db_path
        self._meta: Optional[PokemonMetaDB] = None
        self._oracle = oracle
        self._oracle_gen = oracle_gen

    @property
    def meta(self) -> PokemonMetaDB:
        if self._meta is None:
            self._meta = PokemonMetaDB(self._meta_path)
        return self._meta

    @property
    def oracle(self) -> DamageOracle:
        if self._oracle is None:
            self._oracle = DamageOracle(gen=self._oracle_gen)
        return self._oracle

    # --- Pokémon meta (SQLite) ---

    def get_species_row(self, pokemon_or_id: Union[Pokemon, str]) -> Optional[SpeciesRow]:
        return self.meta.get_species(species_id(pokemon_or_id))

    def get_species_dict(self, pokemon_or_id: Union[Pokemon, str]) -> Optional[Dict[str, Any]]:
        row = self.get_species_row(pokemon_or_id)
        return row.to_dict() if row else None

    def learnset(self, pokemon_or_id: Union[Pokemon, str]) -> List[Dict[str, Any]]:
        return self.meta.learnset(species_id(pokemon_or_id))

    def get_move_dict(self, move_id: str) -> Optional[Dict[str, Any]]:
        return self.meta.get_move(to_id_str(move_id))

    def search_species(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        return self.meta.search_species(query, limit=limit)

    # --- Damage oracle (@smogon/calc) ---

    def damage_prompt_block(
        self,
        attacker: Union[Pokemon, str],
        defender: Union[Pokemon, str],
        move_names: Sequence[str],
        *,
        extreme_corners: bool = True,
        **oracle_kwargs: Any,
    ) -> str:
        """Markdown-ish table for LLM prompts (ranges across EV scenarios)."""
        a = species_id(attacker)
        d = species_id(defender)
        moves = [to_id_str(str(m)) for m in move_names]
        return self.oracle.prompt_block(a, d, list(moves), extreme_corners=extreme_corners, **oracle_kwargs)

    def damage_for_moves(
        self,
        attacker: Union[Pokemon, str],
        defender: Union[Pokemon, str],
        move_names: Sequence[str],
        **kwargs: Any,
    ):
        """Structured per-move results (`MoveResult` list from `damage_oracle`)."""
        a = species_id(attacker)
        d = species_id(defender)
        moves = [to_id_str(str(m)) for m in move_names]
        return self.oracle.calculate_moves(a, d, list(moves), **kwargs)

    def damage_single_move(
        self,
        attacker: Union[Pokemon, str],
        defender: Union[Pokemon, str],
        move_name: str,
        **kwargs: Any,
    ):
        """Single `MoveResult` from `damage_oracle.calculate`."""
        return self.oracle.calculate(species_id(attacker), species_id(defender), to_id_str(move_name), **kwargs)


class ThesisAgentPlayer(GPTPlayer, HeuristicsPlayer):
    """
    Thesis agent: **GPTPlayer** per-turn policy; optional **HeuristicsPlayer** fallback.

    Per-turn policy matches **GPTPlayer** / PokeLLMon:

    * **Short-term KAG** (same as pokellmon): ``config.knowledge`` in ``state_translate``
      (move effects + type chart). Always on for ablation via ``baseline_paper.yaml``.
    * **Long-term KAG** (thesis only, ablation lt0/lt1): post-battle JSONL + optional
      prompt injection when ``long_term_kag_enabled``.
    * **LLM failure fallback** (default off heuristic): ``choose_max_damage_move``;
      set ``heuristic_fallback_enabled=True`` for HeuristicsPlayer instead.
    * **Attempts**: ``config.llm_max_attempts`` (default 1, no retry).

    Set ``ablation_mode=True`` to avoid extra thesis-only prompt blocks (damage oracle
    appendix) so pool comparisons only differ by long-term KAG (lt0/lt1).
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        toolkit: Optional[BattleToolkit] = kwargs.pop("toolkit", None)
        disable_dynamax: bool = kwargs.pop("disable_dynamax", True)
        oracle_gen: Optional[int] = kwargs.pop("oracle_gen", None)
        kwargs.pop("battle_format", None)
        self.include_damage_ranges: bool = kwargs.pop("include_damage_ranges", True)
        self.ablation_mode: bool = kwargs.pop("ablation_mode", False)
        _kag_compact = os.environ.get("THESIS_KAG_COMPACT", "0").strip().lower()
        self.kag_compact: bool = kwargs.pop(
            "kag_compact",
            _kag_compact in ("1", "true", "yes", "on"),
        )
        # Explicit override for the `knowledge` flag of the thesis KAG block.
        # None (default) → fall back to ``config.knowledge`` (previous behavior).
        # Needed by extension-only players (lt0_w): ``config.knowledge=False``
        # strips PokeLLMon-regular knowledge from ``state_translate``, while the
        # thesis extension blocks (ability/item blurbs) must stay ON.
        self.kag_knowledge: Optional[bool] = kwargs.pop("kag_knowledge", None)
        # When True, the thesis KAG block keeps only the extension content
        # (ability/item blurbs + optional damage appendix); the type-matchup hint
        # and per-move effect lines (which duplicate PokeLLMon-regular knowledge)
        # are omitted. See build_thesis_kag_text(extension_only=...).
        _kag_ext_only = os.environ.get("THESIS_KAG_EXTENSION_ONLY", "0").strip().lower()
        self.kag_extension_only: bool = kwargs.pop(
            "kag_extension_only",
            _kag_ext_only in ("1", "true", "yes", "on"),
        )
        self.heuristic_fallback_enabled: bool = kwargs.pop(
            "heuristic_fallback_enabled", False
        )
        self.long_term_kag_enabled: bool = kwargs.pop(
            "long_term_kag_enabled",
            kwargs.pop("enable_long_term_kag", False),
        )
        self.long_term_kag_path = Path(
            kwargs.pop("long_term_kag_path", _DEFAULT_LONG_TERM_KAG_PATH)
        ).expanduser()
        self.long_term_kag_model: Optional[str] = kwargs.pop(
            "long_term_kag_model",
            os.environ.get("LONG_TERM_KAG_MODEL") or os.environ.get("OPENAI_MODEL"),
        )
        self.long_term_kag_temperature: float = float(
            kwargs.pop("long_term_kag_temperature", 0.2)
        )
        self.long_term_kag_async: bool = kwargs.pop("long_term_kag_async", True)
        self.long_term_kag_max_history_chars: int = int(
            kwargs.pop("long_term_kag_max_history_chars", 4000)
        )
        self.long_term_kag_max_replay_lines: int = int(
            kwargs.pop("long_term_kag_max_replay_lines", 25)
        )
        self.long_term_kag_prompt_entries: int = int(
            kwargs.pop("long_term_kag_prompt_entries", 3)
        )
        # Retrieval knobs (situational long-term memory, gen8randombattle-friendly).
        self.long_term_kag_alpha: float = float(
            kwargs.pop(
                "long_term_kag_alpha",
                os.environ.get("LONG_TERM_KAG_ALPHA", "0.5"),
            )
        )
        self.long_term_kag_opp_weight: float = float(
            kwargs.pop(
                "long_term_kag_opp_weight",
                os.environ.get("LONG_TERM_KAG_OPP_WEIGHT", "0.7"),
            )
        )
        # Unified weighted retrieval (LLM-emitted per-mon weights from the summarizer).
        # When True, retrieval uses _weighted_unified_score and `opp_weight` is ignored.
        # When False, retrieval falls back to the legacy split + opp_weight blend.
        # Default True: this is the v3 architecture; set the env var to "0" to opt out.
        _use_w = os.environ.get("LONG_TERM_KAG_USE_MON_WEIGHTS", "1").strip().lower()
        self.long_term_kag_use_mon_weights: bool = bool(
            kwargs.pop(
                "long_term_kag_use_mon_weights",
                _use_w not in ("0", "false", "no", ""),
            )
        )
        self.long_term_kag_min_memory_size: int = int(
            kwargs.pop(
                "long_term_kag_min_memory_size",
                os.environ.get("LONG_TERM_KAG_MIN_MEMORY", "3"),
            )
        )
        self.long_term_kag_top_k: int = int(
            kwargs.pop(
                "long_term_kag_top_k",
                os.environ.get("LONG_TERM_KAG_TOP_K", "3"),
            )
        )
        # Per-instance cache: avoid re-scoring memory every turn. Refresh when the
        # observed query (our team species + opponent revealed species) changes.
        self._long_term_query_cache_key: Optional[Tuple[Tuple[str, ...], Tuple[str, ...]]] = None
        self._long_term_query_cache_block: str = ""
        # File-level cache: track (mtime, size) so we don't re-read the entire JSONL
        # on every turn. Pre-computed feature vectors are cached alongside rows.
        self._long_term_mem_file_sig: Optional[Tuple[float, int]] = None
        self._long_term_mem_rows: List[Dict[str, Any]] = []
        self._long_term_mem_precomputed: List[_PrecomputedRow] = []
        self.long_term_kag_summarizer: Optional[
            Callable[[Dict[str, Any], str], Dict[str, Any]]
        ] = kwargs.pop("long_term_kag_summarizer", None)

        config = kwargs.pop("config", None)
        api_key = kwargs.pop("api_key", os.environ.get("OPENAI_API_KEY", "")).strip()
        backend = kwargs.pop("backend", os.environ.get("OPENAI_MODEL", "")).strip()
        reason_algo = kwargs.pop("reason_algo", "io")
        save_replay_dir = kwargs.pop("save_replay_dir", "")
        account_configuration = kwargs.pop("account_configuration", None)
        server_configuration = kwargs.pop("server_configuration", None)
        ping_interval = kwargs.pop("ping_interval", 20.0)
        ping_timeout = kwargs.pop("ping_timeout", 20.0)
        if config is None:
            raise RuntimeError("ThesisAgentPlayer requires config= (e.g. baseline_paper.yaml).")
        if not api_key or not backend:
            raise RuntimeError("ThesisAgentPlayer requires OPENAI_API_KEY and OPENAI_MODEL.")

        # Thesis-specific attributes MUST be assigned BEFORE GPTPlayer.__init__.
        # The parent constructor brings the player online (websocket login); any
        # battle message arriving after that point — e.g. the server re-attaching
        # a leftover battle room under the same username from a previous run —
        # triggers choose_move immediately, and build_llm_context needs
        # self.tools. With the old ordering this crashed early messages with
        # AttributeError: 'ThesisAgentPlayer' object has no attribute 'tools',
        # silently downgrading those turns to the max-damage fallback.
        gen = oracle_gen if oracle_gen is not None else GenData.from_format(
            str(getattr(config, "battle_format", "gen8randombattle"))
        ).gen
        self.tools = toolkit or BattleToolkit(oracle_gen=gen)
        self._gen_data: Optional[GenData] = None
        if disable_dynamax:
            self._dynamax_disable = True

        GPTPlayer.__init__(
            self,
            config=config,
            api_key=api_key,
            backend=backend,
            reason_algo=reason_algo,
            save_replay_dir=save_replay_dir,
            account_configuration=account_configuration,
            server_configuration=server_configuration,
            ping_interval=ping_interval,
            ping_timeout=ping_timeout,
        )

    @property
    def gen_data(self) -> GenData:
        if self._gen_data is None:
            self._gen_data = GenData.from_format(self.format)
        return self._gen_data

    def build_llm_context(self, battle: AbstractBattle) -> str:
        """
        Static KAG (same JSON sources as ``GPTPlayer`` when ``config.knowledge``)
        plus optional per-move damage ranges from ``BattleToolkit`` / Smogon calc.

        Intended to be concatenated with your base observation (e.g. from
        ``GPTPlayer.state_translate`` or a custom template).
        """
        kag_knowledge = self.kag_knowledge
        if kag_knowledge is None:
            kag_knowledge = bool(getattr(self.config, "knowledge", True))
        return build_thesis_kag_text(
            battle,
            self.tools,
            self.gen_data,
            format_label=self.format,
            knowledge=kag_knowledge,
            include_damage=self.include_damage_ranges,
            compact=self.kag_compact,
            extension_only=self.kag_extension_only,
        )

    def _should_dynamax(
        self, battle: AbstractBattle, n_remaining_mons: Optional[int] = None
    ) -> bool:
        """Heuristics passes ``n_remaining_mons``; GPTPlayer does not — dispatch by arity."""
        if n_remaining_mons is not None:
            return HeuristicsPlayer._should_dynamax(self, battle, n_remaining_mons)
        return GPTPlayer._should_dynamax(self, battle)

    def _llm_failed_fallback(self, battle: AbstractBattle) -> Optional[BattleOrder]:
        """Return None so ``choose_move`` uses max-damage or heuristic fallback (not GPT inline)."""
        return None

    def _load_memory_rows_cached(self) -> List[Dict[str, Any]]:
        """Read memory JSONL only if the file changed since last read (by mtime+size)."""
        if not self.long_term_kag_path.is_file():
            self._long_term_mem_file_sig = None
            self._long_term_mem_rows = []
            self._long_term_mem_precomputed = []
            return []
        stat = self.long_term_kag_path.stat()
        sig = (stat.st_mtime, stat.st_size)
        if sig == self._long_term_mem_file_sig and self._long_term_mem_rows:
            return self._long_term_mem_rows
        rows: List[Dict[str, Any]] = []
        with open(self.long_term_kag_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        self._long_term_mem_file_sig = sig
        self._long_term_mem_rows = rows
        self._long_term_mem_precomputed = [_precompute_row(r) for r in rows]
        return rows

    def _long_term_memory_prompt_block(self, battle: Optional[AbstractBattle] = None) -> str:
        if not self.long_term_kag_enabled:
            return ""
        rows = self._load_memory_rows_cached()
        if not rows:
            return ""
        if len(rows) < self.long_term_kag_min_memory_size:
            return ""

        if battle is None:
            # Backward-compatible degraded path: most-recent-N (no retrieval).
            tail = rows[-max(1, self.long_term_kag_top_k) :]
            chunks = self._format_memory_chunks(tail)
            return self._wrap_memory_block(chunks, retrieval=False)

        # Build the current query from the live battle.
        our_query = [_pokemon_memory_dict(mon) for mon in battle.team.values()]
        opp_query = [
            _pokemon_memory_dict(mon)
            for mon in battle.opponent_team.values()
        ]

        cache_key = (
            tuple(sorted(m["species"] for m in our_query)),
            tuple(sorted(m["species"] for m in opp_query)),
        )
        if cache_key == self._long_term_query_cache_key and self._long_term_query_cache_block:
            return self._long_term_query_cache_block

        precomputed = self._long_term_mem_precomputed
        scored: List[Tuple[float, int, _PrecomputedRow]] = []
        for idx, prow in enumerate(precomputed):
            score = _score_precomputed_row(
                prow,
                our_query=our_query,
                opp_query=opp_query,
                alpha=self.long_term_kag_alpha,
                use_mon_weights=self.long_term_kag_use_mon_weights,
                opp_weight=self.long_term_kag_opp_weight,
            )
            win_rank = 1 if prow.result == "win" else 0
            scored.append((score, win_rank, prow))

        # Sort by score desc, then win preference, then recency (file order).
        scored.sort(key=lambda t: (t[0], t[1], -0), reverse=True)
        top = [prow.row for _, _, prow in scored[: max(1, self.long_term_kag_top_k)]]
        chunks = self._format_memory_chunks(top)
        block = self._wrap_memory_block(chunks, retrieval=True)
        self._long_term_query_cache_key = cache_key
        self._long_term_query_cache_block = block
        return block

    def _format_memory_chunks(self, rows: Sequence[Dict[str, Any]]) -> List[str]:
        chunks: List[str] = []
        for row in rows:
            summary = row.get("summary") or row.get("battle_summary")
            lessons = row.get("tactical_lessons") or row.get("lessons") or []
            parts: List[str] = []
            if summary:
                parts.append(str(summary))
            if lessons:
                # Keep lessons compact in the prompt.
                try:
                    parts.append(json.dumps(lessons, ensure_ascii=False))
                except (TypeError, ValueError):
                    pass
            if parts:
                chunks.append(" | ".join(parts))
        return chunks

    @staticmethod
    def _wrap_memory_block(chunks: Sequence[str], *, retrieval: bool) -> str:
        if not chunks:
            return ""
        header = (
            "LONG_TERM_MEMORY (retrieved by team-similarity from past battles):"
            if retrieval
            else "LONG_TERM_MEMORY (recent battles):"
        )
        return header + "\n" + "\n---\n".join(chunks) + "\n"

    def _build_turn_prompt(self, battle: AbstractBattle) -> str:
        # Short-term KAG: embedded in state_translate when config.knowledge (same as pokellmon).
        state_prompt = self.state_translate(battle)
        if self.last_thought:
            state_prompt += f"Your thought from last step: {self.last_thought}\n"
        if not self.ablation_mode:
            kag = self.build_llm_context(battle)
            if kag.strip():
                state_prompt += "\n" + kag
        if self.long_term_kag_enabled:
            mem = self._long_term_memory_prompt_block(battle)
            if mem.strip():
                state_prompt += "\n" + mem
        return state_prompt

    def _llm_choose_move(self, battle: AbstractBattle) -> Optional[BattleOrder]:
        state_prompt = self._build_turn_prompt(battle)
        if self.reason_algo == "io":
            return self.gen_with_io(battle, state_prompt)
        if self.reason_algo == "cot":
            return self.gen_with_cot(battle, state_prompt)
        if self.reason_algo == "sc":
            return self.gen_with_sc_cot(battle, state_prompt)
        if self.reason_algo == "tot":
            return self.gen_with_tot(battle, state_prompt)
        if self.reason_algo == "reflexion":
            return self.gen_with_reflexion(battle, state_prompt)
        raise ValueError(f"Unknown reason algo: {self.reason_algo}")

    def _call_long_term_kag_model(self, prompt: str, *, compact: bool = False) -> Dict[str, Any]:
        """
        OpenAI-compatible JSON call for battle memory summarization.

        Uses the shared ``llm_api.chat_completion`` helper (same path as GPTPlayer).
        """
        if not self.long_term_kag_model:
            raise RuntimeError(
                "long_term_kag_model is not set. Pass long_term_kag_model=... "
                "or set LONG_TERM_KAG_MODEL / OPENAI_MODEL."
            )
        sys_prompt = (
            LONG_TERM_KAG_SYSTEM_PROMPT_COMPACT if compact else LONG_TERM_KAG_SYSTEM_PROMPT
        )
        text, _usage = chat_completion(
            model=self.long_term_kag_model,
            user_prompt=prompt,
            system_prompt=sys_prompt,
            api_key=self.api_key,
            temperature=self.long_term_kag_temperature,
            json_format=True,
            max_tokens=None,
        )
        return _extract_json_object(text)

    def summarize_battle_for_long_term_kag(self, battle: AbstractBattle) -> Dict[str, Any]:
        """Build facts, call the summarizer/model, and return normalized JSONL row."""
        memory_input = build_battle_memory_input(
            battle,
            format_label=self.format,
            max_history_chars=self.long_term_kag_max_history_chars,
            max_replay_lines=self.long_term_kag_max_replay_lines,
        )
        model_name = self.long_term_kag_model
        if self.long_term_kag_summarizer is not None:
            prompt = build_battle_memory_prompt(memory_input)
            model_obj = self.long_term_kag_summarizer(memory_input, prompt)
            model_name = getattr(self.long_term_kag_summarizer, "__name__", "custom")
            return normalize_battle_memory(model_obj, memory_input, model_name=model_name)

        prompt = build_battle_memory_prompt(memory_input)
        model_obj = self._call_long_term_kag_model(prompt, compact=False)
        return normalize_battle_memory(model_obj, memory_input, model_name=model_name)

    def persist_battle_long_term_kag(self, battle: AbstractBattle) -> Optional[Dict[str, Any]]:
        """Summarize one finished battle and append it to the configured JSONL file."""
        if not self.long_term_kag_enabled:
            return None
        row = self.summarize_battle_for_long_term_kag(battle)
        append_jsonl(self.long_term_kag_path, row)
        return row

    def archive_matchup_snapshot(
        self,
        *,
        matchup: str,
        out_dir: Union[str, Path],
        battles_completed: int,
    ) -> Dict[str, str]:
        """Archive memory + per-mon attention copies when a matchup finishes."""
        if not self.long_term_kag_enabled:
            return {}
        player_name = (
            self.long_term_kag_path.stem.split("__", 1)[-1]
            if "__" in self.long_term_kag_path.stem
            else "thesis"
        )
        return archive_long_term_kag_matchup_snapshot(
            memory_path=self.long_term_kag_path,
            archive_root=Path(out_dir).expanduser() / "snapshots",
            matchup=matchup,
            player_name=player_name,
            battles_completed=battles_completed,
            meta={
                "long_term_kag_use_mon_weights": self.long_term_kag_use_mon_weights,
                "long_term_kag_alpha": self.long_term_kag_alpha,
                "long_term_kag_opp_weight": self.long_term_kag_opp_weight,
            },
        )

    def _persist_battle_long_term_kag_safe(self, battle: AbstractBattle) -> None:
        """Summarize + persist: bounded retry on transient errors, stash on final failure.

        Two-layer robustness:

        1. **Bounded retry** (only transient 429/5xx/connection errors, jittered
           backoff over ~4 minutes): absorbs short API waves invisibly. Runs on
           the KAG thread pool, so sleeping never blocks battles. Methodologically
           inert: summarization is already asynchronous, so a retry delay is
           indistinguishable from normal async lag.
        2. **Stash for backfill**: if retries are exhausted (long outage) or the
           error is permanent (4xx), the locally built summarizer input is
           written to a ``*.pending/`` dir; ``scripts/backfill_long_term_kag.py``
           regenerates it later. Nothing is ever lost.
        """
        tag = getattr(battle, "battle_tag", "?")
        delays = _LONG_TERM_KAG_RETRY_DELAYS
        last_exc: Optional[Exception] = None
        for attempt in range(len(delays) + 1):
            try:
                self.persist_battle_long_term_kag(battle)
                if attempt:
                    self.logger.info(
                        "Long-term KAG persistence for %s succeeded on retry %d",
                        tag, attempt,
                    )
                return
            except Exception as exc:
                last_exc = exc
                if attempt >= len(delays) or not _is_transient_llm_error(exc):
                    break
                delay = delays[attempt] * (0.7 + 0.6 * random.random())
                self.logger.info(
                    "Long-term KAG persistence for %s hit %s; retry %d in %.0fs",
                    tag, type(exc).__name__, attempt + 1, delay,
                )
                time.sleep(delay)

        assert last_exc is not None
        try:
            pending_path = self._stash_long_term_kag_pending(battle, last_exc)
        except Exception as stash_exc:
            self.logger.warning(
                "Long-term KAG persistence failed for %s (%s) AND pending "
                "stash failed (%s) — this battle's memory is lost",
                tag, last_exc, stash_exc,
            )
            return
        self.logger.warning(
            "Long-term KAG persistence deferred for %s (%s); stashed → %s",
            tag, type(last_exc).__name__, pending_path,
        )

    def _stash_long_term_kag_pending(self, battle: AbstractBattle, exc: Exception) -> Path:
        """Dump everything a backfill pass needs to regenerate this memory item."""
        tag = getattr(battle, "battle_tag", "?")
        memory_input = build_battle_memory_input(
            battle,
            format_label=self.format,
            max_history_chars=self.long_term_kag_max_history_chars,
            max_replay_lines=self.long_term_kag_max_replay_lines,
        )
        pending_dir = self.long_term_kag_path.parent / (
            self.long_term_kag_path.stem + ".pending"
        )
        pending_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "battle_tag": tag,
            "memory_path": str(self.long_term_kag_path),
            "memory_input": memory_input,
            "model": self.long_term_kag_model,
            "temperature": self.long_term_kag_temperature,
            "error": f"{type(exc).__name__}: {exc}",
            "stashed_at": datetime.now(timezone.utc).isoformat(),
        }
        path = pending_dir / f"{tag}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def _battle_finished_callback(self, battle: AbstractBattle):
        # Invalidate retrieval cache so the next battle re-queries with fresh state.
        self._long_term_query_cache_key = None
        self._long_term_query_cache_block = ""
        # Invalidate file-level cache so the next battle picks up newly appended
        # memory rows (the summarizer thread appends asynchronously).
        self._long_term_mem_file_sig = None
        self._long_term_mem_rows = []
        self._long_term_mem_precomputed = []
        if not self.long_term_kag_enabled:
            return
        if self.long_term_kag_async:
            _get_kag_thread_pool().submit(self._persist_battle_long_term_kag_safe, battle)
            return
        self._persist_battle_long_term_kag_safe(battle)

    def _fallback_choose_move(self, battle: AbstractBattle) -> BattleOrder:
        """When per-turn LLM fails: max-damage (default) or heuristic if enabled."""
        if self.heuristic_fallback_enabled:
            # Thesis subclasses GPTPlayer (1-string state_translate); HeuristicsPlayer
            # expects the 2-tuple from baselines.state_translate — patch for one call.
            _orig_translate = self.state_translate
            try:
                self.state_translate = lambda b: HeuristicsPlayer.state_translate(self, b)  # type: ignore[method-assign]
                return HeuristicsPlayer.choose_move(self, battle)
            finally:
                self.state_translate = _orig_translate
        return self.choose_max_damage_move(battle)

    async def choose_move(self, battle: AbstractBattle) -> BattleOrder:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            _get_choose_move_thread_pool(), self._choose_move_sync, battle
        )

    def _choose_move_sync(self, battle: AbstractBattle) -> BattleOrder:
        if battle.active_pokemon.fainted and len(battle.available_switches) == 1:
            return BattleOrder(battle.available_switches[0])

        try:
            order = self._llm_choose_move(battle)
            if order is not None:
                return order
        except Exception as exc:
            self.logger.warning("Thesis LLM choose_move failed: %s", exc)

        return self._fallback_choose_move(battle)


__all__ = [
    "species_id",
    "BattleToolkit",
    "HeuristicsPlayer",
    "ThesisAgentPlayer",
    "build_thesis_kag_text",
    "build_battle_memory_input",
    "build_battle_memory_prompt",
    "normalize_battle_memory",
    "append_jsonl",
    "focus_actives_for_prompt",
]
