#!/usr/bin/env python3
"""Smoke test for the lt0_w (extension-only) retrieval-information ablation.

Checks, WITHOUT running battles or calling the LLM API:
  1. Both edited modules import cleanly.
  2. PlayerSpec registration: thesis_lt0 / thesis_lt0_v / thesis_lt0_w exist with
     the expected game_info_profile values.
  3. _make_player constructs all three players with dummy credentials and each
     ends up with the exact flag combination its profile promises.
  4. build_thesis_kag_text honors extension_only=True: ability/item blurbs are
     kept while type-matchup and per-move-effect blocks are omitted (verified on
     a lightweight mock battle).

Run from the repo root with the project conda env:

    /opt/anaconda3/envs/thesisproject/bin/python scripts/smoke_test_lt0w.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

# Dummy credentials so player construction passes the env checks.
os.environ.setdefault("OPENAI_API_KEY", "smoke-test-dummy-key")
os.environ.setdefault("OPENAI_MODEL", "smoke-test-dummy-model")

FAILURES: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {label}" + (f" — {detail}" if detail else ""))
    if not condition:
        FAILURES.append(label)


# --- 1. Imports -------------------------------------------------------------
import run_agent_ablation_pool as pool  # noqa: E402
import agent_player  # noqa: E402

check("modules import", True)

# --- 2. Spec registration ---------------------------------------------------
for name, profile in [
    ("thesis_lt0", "extended"),
    ("thesis_lt0_v", "regular"),
    ("thesis_lt0_w", "extension_only"),
]:
    spec = pool.ALL_SPECS.get(name)
    check(f"spec {name} registered", spec is not None)
    if spec is not None:
        check(
            f"spec {name} profile == {profile!r}",
            spec.game_info_profile == profile,
            f"got {spec.game_info_profile!r}",
        )
        check(f"spec {name} long_term_kag is False", spec.long_term_kag is False)

# --- 3. Player construction + flag combinations -----------------------------
out_dir = ROOT / "battle_log" / "smoke_test_lt0w"
out_dir.mkdir(parents=True, exist_ok=True)

# GPTPlayer loads static JSON via cwd-relative paths; the pool's main() does the
# same chdir before constructing players.
os.chdir(ROOT / "repos" / "PokeLLMon")

expected = {
    # name: (ablation_mode, include_damage_ranges, config.knowledge,
    #        kag_knowledge, kag_extension_only)
    "thesis_lt0": (False, True, True, None, False),
    "thesis_lt0_v": (True, False, True, None, False),
    "thesis_lt0_w": (False, True, False, True, True),
}

players = {}
for name, want in expected.items():
    spec = pool.ALL_SPECS[name]
    try:
        player = pool._make_player(
            spec,
            battle_format="gen8randombattle",
            out_dir=out_dir,
            matchup=f"smoke__{name}",
            account_index=0,
            run_tag="0000",
        )
    except Exception as exc:  # noqa: BLE001
        check(f"construct {name}", False, f"{type(exc).__name__}: {exc}")
        continue
    players[name] = player
    check(
        f"{name} has .tools after construction (init-order regression)",
        hasattr(player, "tools"),
    )
    got = (
        player.ablation_mode,
        player.include_damage_ranges,
        bool(player.config.knowledge),
        player.kag_knowledge,
        player.kag_extension_only,
    )
    check(f"flags {name}", got == want, f"got {got}, want {want}")

# Cross-checks that pin down the ablation logic.
if {"thesis_lt0", "thesis_lt0_v", "thesis_lt0_w"} <= set(players):
    lt0, lt0_v, lt0_w = (players[n] for n in ("thesis_lt0", "thesis_lt0_v", "thesis_lt0_w"))
    check(
        "lt0 vs lt0_v differ only in extension flags",
        lt0.config.knowledge == lt0_v.config.knowledge
        and lt0.ablation_mode != lt0_v.ablation_mode
        and lt0.include_damage_ranges != lt0_v.include_damage_ranges,
    )
    check(
        "lt0_w keeps extension blocks like lt0",
        lt0_w.ablation_mode == lt0.ablation_mode
        and lt0_w.include_damage_ranges == lt0.include_damage_ranges,
    )
    check(
        "lt0_w drops regular knowledge from state_translate",
        lt0_w.config.knowledge is False or not lt0_w.config.knowledge,
    )

# --- 4. build_thesis_kag_text extension_only behavior -----------------------
# Mock just enough of the battle surface for focus_actives_for_prompt +
# ability/item blurbs. Damage oracle is patched to avoid needing the server.

def _mock_mon(
    species: str, ability: str | None, item: str | None, type_1: str = "GRASS"
) -> SimpleNamespace:
    return SimpleNamespace(
        species=species,
        ability=ability,
        item=item,
        type_1=SimpleNamespace(name=type_1),
        type_2=None,
    )


mock_move = SimpleNamespace(
    id="seedbomb",
    type=SimpleNamespace(name="GRASS"),
    base_power=80,
    category=SimpleNamespace(name="PHYSICAL"),
    accuracy=1.0,
)
mock_battle = SimpleNamespace(
    turn=1,
    active_pokemon=_mock_mon("Abomasnow", "snowwarning", "leftovers"),
    opponent_active_pokemon=_mock_mon("Gastrodon", "stormdrain", None, "WATER"),
    available_moves=[mock_move],
    available_switches=[],
    team={},
    opponent_team={},
)

with patch.object(agent_player, "focus_actives_for_prompt") as mock_focus, patch.object(
    agent_player.BattleToolkit, "damage_prompt_block", return_value="(mocked damage table)"
), patch.object(
    agent_player, "move_type_damage_wraper", return_value="(mocked type hint)"
), patch.object(
    agent_player, "_damage_oracle_kwargs", return_value={}
):
    mock_focus.return_value = (
        mock_battle.active_pokemon,
        mock_battle.opponent_active_pokemon,
        [mock_move],
    )
    toolkit = agent_player.BattleToolkit.__new__(agent_player.BattleToolkit)
    # Bypass __init__; only the meta accessor is needed by the move-line formatter.
    toolkit._meta = SimpleNamespace(get_move=lambda _move_id: None)
    gen_data = SimpleNamespace(gen=8, type_chart={"GRASS": {"WATER": 0.5}})

    full_text = agent_player.build_thesis_kag_text(
        mock_battle, toolkit, gen_data, format_label="smoke", knowledge=True,
        include_damage=True, extension_only=False,
    )
    ext_text = agent_player.build_thesis_kag_text(
        mock_battle, toolkit, gen_data, format_label="smoke", knowledge=True,
        include_damage=True, extension_only=True,
    )

check(
    "full mode contains ability blurb",
    "**Your ability**" in full_text and "snowwarning" in full_text,
)
check(
    "extension_only keeps ability blurb",
    "**Your ability**" in ext_text and "snowwarning" in ext_text,
)
check(
    "extension_only keeps item blurb",
    "**Your item**" in ext_text,
)
check(
    "extension_only keeps damage appendix",
    "Estimated damage" in ext_text,
)
check(
    "extension_only drops type-matchup block",
    "Type matchup" not in ext_text,
    "block absent" if "Type matchup" not in ext_text else "BLOCK STILL PRESENT",
)
check(
    "extension_only drops per-move effect block",
    "Moves (this slot)" not in ext_text,
    "block absent" if "Moves (this slot)" not in ext_text else "BLOCK STILL PRESENT",
)
check(
    "full mode still has move block (no regression)",
    "Moves (this slot)" in full_text,
)

print()
if FAILURES:
    print(f"SMOKE TEST FAILED: {len(FAILURES)} check(s) failed: {FAILURES}")
    sys.exit(1)
print("SMOKE TEST PASSED — lt0_w profile is wired correctly.")
