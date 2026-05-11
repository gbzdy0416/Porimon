#!/usr/bin/env python3
"""
One battle: LocalGPTPlayer (OpenAI-compatible llama-server) vs HeuristicsPlayer on localhost Showdown.

Prerequisites:
  1) Pokemon Showdown: ../scripts/start_showdown.sh  (port 8000)
  2) llama-server: ../scripts/start_llama_server.sh   (default port 8080)
  3) env:
       export OPENAI_BASE_URL=http://127.0.0.1:8080/v1
       export LOCAL_LLM_MODEL=qwen-local   # any label llama-server accepts
       export OPENAI_API_KEY=dummy         # optional
"""
from __future__ import annotations

import asyncio
import importlib
import os
import random
import sys
from pathlib import Path

from omegaconf import OmegaConf
from openai import OpenAI

# PokeLLMon lives in repos/PokeLLMon
ROOT = Path(__file__).resolve().parents[1]
POKELLMON = ROOT / "repos" / "PokeLLMon"


def _import_pokellmon_modules():
    """Import PokeLLMon modules after injecting repo root into sys.path."""
    pokellmon_path = str(POKELLMON)
    if pokellmon_path not in sys.path:
        sys.path.insert(0, pokellmon_path)

    account_mod = importlib.import_module("src.client.account_configuration")
    baseline_mod = importlib.import_module("src.player.baselines")
    gpt_mod = importlib.import_module("src.player.gpt_player")
    return account_mod, baseline_mod, gpt_mod


async def main() -> None:
    # GPTPlayer loads JSON with paths relative to PokeLLMon repo root
    os.chdir(POKELLMON)
    account_mod, baseline_mod, gpt_mod = _import_pokellmon_modules()
    AccountConfiguration = account_mod.AccountConfiguration
    HeuristicsPlayer = baseline_mod.HeuristicsPlayer
    GPTPlayer = gpt_mod.GPTPlayer

    class LocalGPTPlayer(GPTPlayer):
        """Route OpenAI client to local llama-server (or any OpenAI-compatible endpoint)."""

        def chatgpt(
            self,
            user_prompt,
            model,
            temperature=0.7,
            json_format=False,
            seed=None,
            stop=None,
            max_tokens=1024,
        ) -> str:
            if stop is None:
                stop = []
            base_url = os.environ.get("OPENAI_BASE_URL", "http://127.0.0.1:8080/v1").rstrip("/")
            if not base_url.endswith("/v1"):
                base_url = base_url + "/v1"
            api_key = self.api_key or os.environ.get("OPENAI_API_KEY") or "dummy"
            client = OpenAI(api_key=api_key, base_url=base_url)

            kwargs = {
                "model": model,
                "messages": [
                    {"role": "system", "content": getattr(self, "system_prompt_text", gpt_mod.SYSTEM_PROMPT)},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
                "stream": False,
                "max_tokens": max_tokens,
                "stop": stop,
            }

            if json_format:
                kwargs["response_format"] = {"type": "json_object"}

            response = client.chat.completions.create(**kwargs)
            msg = response.choices[0].message
            outputs = msg.content or ""
            # Qwen3 / DeepSeek-style: thoughts may live outside .content
            reasoning = getattr(msg, "reasoning_content", None) or getattr(
                msg.model_extra or {}, "reasoning_content", None
            )
            if not outputs.strip() and reasoning:
                outputs = reasoning
            usage = response.usage
            if usage:
                self.completion_tokens += usage.completion_tokens or 0
                self.prompt_tokens += usage.prompt_tokens or 0
            return outputs

    cfg = OmegaConf.create(
        {
            "battle_format": os.environ.get("BATTLE_FORMAT", "gen8randombattle"),
            "knowledge": False,
            "temperature": float(os.environ.get("LLM_TEMPERATURE", "0.2")),
            "n_shot": int(os.environ.get("N_SHOT", "1")),
            "T": int(os.environ.get("T_HISTORY", "0")),
            "reason_algo": os.environ.get("REASON_ALGO", "io"),
            "max_output_length": int(os.environ.get("MAX_OUTPUT_LENGTH", "200")),
            "action_format": os.environ.get("ACTION_FORMAT", "numeric"),
            "exp_name": "smoke_local",
        }
    )

    index = str(random.randint(0, 10000))
    backend = os.environ.get("LOCAL_LLM_MODEL", "qwen-local")

    heuristic = HeuristicsPlayer(
        battle_format=str(cfg.battle_format),
        account_configuration=AccountConfiguration(f"Heuristic{index}", ""),
    )
    gpt = LocalGPTPlayer(
        config=cfg,
        api_key=os.getenv("OPENAI_API_KEY", ""),
        backend=backend,
        reason_algo=str(cfg.reason_algo),
        save_replay_dir="",
        account_configuration=AccountConfiguration(f"LLM{index}", ""),
    )

    heuristic._dynamax_disable = True
    gpt._dynamax_disable = True

    print(f"Battle format: {cfg.battle_format}")
    print(f"OpenAI base URL: {os.environ.get('OPENAI_BASE_URL', 'http://127.0.0.1:8080/v1')}")
    print(f"Model id (backend): {backend}")

    await gpt.battle_against(heuristic, n_battles=int(os.environ.get("N_BATTLES", "1")))

    for tag, battle in gpt.battles.items():
        if battle.finished:
            print(f"Battle {tag}: won={battle.won} turns={battle.turn}")
    print(f"Win rate (accrued): {gpt.win_rate}")
    print(f"Prompt tokens: {gpt.prompt_tokens}  Completion tokens: {gpt.completion_tokens}")
    print(f"Exceptions in choose_move: {gpt.except_cnt} / {gpt.total_cnt}")


if __name__ == "__main__":
    asyncio.run(main())
