#!/usr/bin/env python3
"""Bounded local Showdown integration smoke; synthetic model, no API credentials."""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import uuid


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--turn-limit', type=int, default=8)
    args = parser.parse_args()
    if args.turn_limit < 3:
        parser.error('--turn-limit must be at least 3')
    root = Path(__file__).resolve().parents[1]
    os.chdir(root / 'repos' / 'PokeLLMon')
    sys.path[:0] = [str(root / 'scripts'), str(root / 'repos' / 'PokeLLMon')]
    for name in list(os.environ):
        if name.startswith(('OPENAI_', 'LONG_TERM_KAG_')):
            os.environ.pop(name)
    os.environ['THESISPROJECT_ROOT'] = str(root)
    os.environ.pop('DAMAGE_ORACLE_URL', None)
    os.environ['DAMAGE_ORACLE_PORT'] = '18090'
    import agent_player as ap
    import llm_api
    import src.player.gpt_player as gp
    from damage_oracle import DamageOracle, cleanup_auto_servers
    from src.client.account_configuration import AccountConfiguration
    from src.client.server_configuration import ServerConfiguration
    from src.player.baselines import MaxBasePowerPlayer
    from src.player.battle_order import ForfeitBattleOrder

    def forbidden_model_call(*a, **kw):
        raise AssertionError('External model calls are disabled during the local smoke')

    llm_api.chat_completion = ap.chat_completion = forbidden_model_call
    if hasattr(gp, 'chat_completion'):
        gp.chat_completion = forbidden_model_call

    class CheckedOracle(DamageOracle):
        good = 0

        def calculate(self, *a, **kw):
            result = super().calculate(*a, **kw)
            self.good += sum(not scenario.error for scenario in result.scenarios)
            return result

    def summarize(facts, prompt):
        return {
            'summary': 'Synthetic integration smoke memory; not research evidence.',
            'tactical_lessons': [], 'mistakes': [],
            'our_mon_weights': {m['species']: 1 for m in facts['our_team']},
            'opp_mon_weights': {m['species']: 1 for m in facts['opponent_team']},
        }

    class SmokePlayer(ap.ThesisAgentPlayer):
        def __init__(self, **kwargs):
            self.prompts = []
            self.fallbacks = 0
            self.empty_prompts = 0
            super().__init__(**kwargs)

        async def choose_move(self, battle):
            if battle.turn >= args.turn_limit:
                return ForfeitBattleOrder()
            return await super().choose_move(battle)

        def chatgpt(self, user_prompt, model, **kwargs):
            self.prompts.append(user_prompt)
            moves = [(int(i), int(power)) for i, power in re.findall(
                r'^\[([0-3])\].*?Power:(\d+)', user_prompt, re.M)]
            switches = re.findall(r'^\[([4-8])\]', user_prompt, re.M)
            if moves:
                action = max(moves, key=lambda pair: (pair[1], -pair[0]))[0]
            elif switches:
                action = int(switches[0])
            else:
                # Existing clients can receive the first turn before its request.
                # Count this condition and exercise the normal fallback path.
                self.empty_prompts += 1
                raise ValueError('Opening turn arrived before legal actions')
            return json.dumps({'action': action})

        def _fallback_choose_move(self, battle):
            self.fallbacks += 1
            return super()._fallback_choose_move(battle)

    async def run():
        config = SimpleNamespace(battle_format='gen8randombattle', temperature=0,
            knowledge=True, T=0, n_shot=0, llm_max_attempts=1,
            action_format='numeric', max_output_length=64)
        server = ServerConfiguration(f'127.0.0.1:{args.port}',
                                     f'http://127.0.0.1:{args.port}/action.php?')
        players = []
        with tempfile.TemporaryDirectory(prefix='porimon-smoke-') as temporary:
            memory = Path(temporary) / 'memory.jsonl'
            try:
                oracle = CheckedOracle(gen=8, timeout=5)
                direct = oracle.calculate('garchomp', 'pikachu', 'earthquake')
                assert any(not s.error and s.damage[1] > 0 for s in direct.scenarios), 'Damage calculator failed'
                tag = uuid.uuid4().hex[:8]
                player = SmokePlayer(config=config, api_key='synthetic-not-a-key',
                    backend='synthetic', reason_algo='io', save_replay_dir='',
                    account_configuration=AccountConfiguration('SmokeA' + tag, ''),
                    server_configuration=server, toolkit=ap.BattleToolkit(oracle=oracle),
                    ablation_mode=False, include_damage_ranges=True,
                    kag_knowledge=True, kag_compact=False, kag_extension_only=False,
                    long_term_kag_enabled=True, long_term_kag_path=memory,
                    long_term_kag_model='synthetic', long_term_kag_async=False,
                    long_term_kag_summarizer=summarize,
                    long_term_kag_min_memory_size=1, long_term_kag_top_k=1,
                    long_term_kag_use_mon_weights=True)
                players.append(player)
                opponent = MaxBasePowerPlayer(battle_format=config.battle_format,
                    account_configuration=AccountConfiguration('SmokeB' + tag, ''),
                    server_configuration=server)
                players.append(opponent)
                player._dynamax_disable = opponent._dynamax_disable = True
                for _ in range(2):
                    await asyncio.wait_for(player.battle_against(opponent, n_battles=1), timeout=90)
                rows = [json.loads(line) for line in memory.read_text().splitlines()]
                assert player.n_finished_battles == opponent.n_finished_battles == 2, 'Battles did not finish'
                assert len(rows) == 2 and all(row['schema_version'] == 3 for row in rows), 'Memory persistence failed'
                assert len(player.prompts) > player.empty_prompts, 'No actionable policy prompts'
                assert player.except_cnt == player.empty_prompts <= 2, 'Unexpected policy errors'
                assert player.fallbacks == player.empty_prompts, 'Fallback not explained by opening-request timing'
                assert any(',Effect:' in p for p in player.prompts), 'Short-term knowledge missing'
                assert oracle.good > 0 and any('## Damage check' in p for p in player.prompts), 'Damage prompt missing'
                assert any('LONG_TERM_MEMORY' in p for p in player.prompts), 'Memory retrieval missing'
                print(json.dumps({'status': 'passed', 'battles': 2,
                    'turn_limit': args.turn_limit, 'synthetic_decisions': len(player.prompts),
                    'oracle_scenarios': oracle.good, 'memory_rows': len(rows),
                    'outer_fallbacks': player.fallbacks,
                    'opening_request_fallbacks': player.empty_prompts,
                    'external_model_calls': 0}, sort_keys=True))
            finally:
                for player in players:
                    client = player.ps_client
                    if hasattr(client, 'websocket'):
                        with contextlib.suppress(Exception):
                            await asyncio.wait_for(client.stop_listening(), 5)
                    future = getattr(client, '_listening_coroutine', None)
                    if future is not None and not future.done():
                        future.cancel()
                cleanup_auto_servers()

    asyncio.run(run())


if __name__ == '__main__':
    main()
