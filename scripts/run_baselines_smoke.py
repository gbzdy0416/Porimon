#!/usr/bin/env python3
"""
Two quick baselines (1 battle each by default):

  heuristic   — HeuristicsPlayer vs HeuristicsPlayer (mirror match smoke).
  gpt_paper   — GPTPlayer with paper-style prompts (action_format=paper_legacy from configs/baseline_paper.yaml)
                vs HeuristicsPlayer. Requires Showdown + llama-server (or set OPENAI_* for cloud).

Usage (from repo root, conda env active):

  python scripts/run_baselines_smoke.py --mode heuristic
  python scripts/run_baselines_smoke.py --mode gpt_paper

Env vars for gpt_paper:
  OPENAI_API_KEY   (required)
  OPENAI_MODEL     (required, e.g. gpt-4.1-mini)
  OPENAI_BASE_URL  (optional, default https://api.openai.com/v1)
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POKELLMON = ROOT / "repos" / "PokeLLMon"


def _resolve_openai_config() -> tuple[str, str, str]:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is required for commercial API mode.")

    model = os.environ.get("OPENAI_MODEL", "").strip() or os.environ.get("LOCAL_LLM_MODEL", "").strip()
    if not model:
        raise RuntimeError("OPENAI_MODEL is required (example: gpt-4.1-mini).")

    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
    if not base_url.endswith("/v1"):
        base_url = f"{base_url}/v1"

    return api_key, model, base_url


def _import_pokellmon():
    p = str(POKELLMON)
    if p not in sys.path:
        sys.path.insert(0, p)
    account_mod = importlib.import_module("src.client.account_configuration")
    baseline_mod = importlib.import_module("src.player.baselines")
    gpt_mod = importlib.import_module("src.player.gpt_player")
    omega_mod = importlib.import_module("omegaconf")
    return account_mod, baseline_mod, gpt_mod, omega_mod


async def run_heuristic_smoke(n_battles: int) -> None:
    os.chdir(POKELLMON)
    account_mod, baseline_mod, _, _ = _import_pokellmon()
    AccountConfiguration = account_mod.AccountConfiguration
    HeuristicsPlayer = baseline_mod.HeuristicsPlayer

    fmt = os.environ.get("BATTLE_FORMAT", "gen8randombattle")
    idx = random.randint(0, 100000)
    p1 = HeuristicsPlayer(
        battle_format=fmt,
        account_configuration=AccountConfiguration(f"HeurA{idx}", ""),
    )
    p2 = HeuristicsPlayer(
        battle_format=fmt,
        account_configuration=AccountConfiguration(f"HeurB{idx}", ""),
    )
    p1._dynamax_disable = True
    p2._dynamax_disable = True

    print(f"[heuristic] format={fmt}  battles={n_battles}")
    await p1.battle_against(p2, n_battles=n_battles)
    print(f"[heuristic] p1 win_rate={p1.win_rate}")


async def run_gpt_paper_smoke(n_battles: int) -> None:
    os.chdir(POKELLMON)
    account_mod, baseline_mod, gpt_mod, omega_mod = _import_pokellmon()
    AccountConfiguration = account_mod.AccountConfiguration
    HeuristicsPlayer = baseline_mod.HeuristicsPlayer
    GPTPlayer = gpt_mod.GPTPlayer
    OmegaConf = omega_mod.OmegaConf

    yaml_path = ROOT / "configs" / "baseline_paper.yaml"
    cfg = OmegaConf.load(yaml_path)
    api_key, model_name, base_url = _resolve_openai_config()
    # Allow env overrides for one-off experiments
    if os.environ.get("BATTLE_FORMAT"):
        cfg.battle_format = os.environ["BATTLE_FORMAT"]
    if os.environ.get("KNOWLEDGE") is not None:
        cfg.knowledge = os.environ["KNOWLEDGE"].lower() in ("1", "true", "yes")

    class LocalGPTPlayer(GPTPlayer):
        def chatgpt(
            self,
            user_prompt,
            model,
            temperature=0.7,
            json_format=False,
            stop=None,
            max_tokens=1024,
        ) -> str:
            from openai import OpenAI

            if stop is None:
                stop = []
            client = OpenAI(api_key=api_key, base_url=base_url)
            sys_prompt = getattr(self, "system_prompt_text", gpt_mod.SYSTEM_PROMPT)
            kwargs = {
                "model": model,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
                "stream": False,
            }
            if stop:
                kwargs["stop"] = stop
            if json_format:
                kwargs["response_format"] = {"type": "json_object"}
            # Newer OpenAI models (e.g. GPT-5 family) require max_completion_tokens.
            # Fall back to max_tokens only when max_completion_tokens itself is unsupported.
            try:
                response = client.chat.completions.create(
                    **kwargs, max_completion_tokens=max_tokens
                )
            except Exception as exc:
                err_msg = str(exc)
                if "param': 'stop'" in err_msg or 'param": "stop"' in err_msg:
                    kwargs.pop("stop", None)
                    response = client.chat.completions.create(
                        **kwargs, max_completion_tokens=max_tokens
                    )
                elif "max_completion_tokens" in err_msg:
                    response = client.chat.completions.create(
                        **kwargs, max_tokens=max_tokens
                    )
                else:
                    raise
            msg = response.choices[0].message
            outputs = msg.content or ""
            reasoning = getattr(msg, "reasoning_content", None) or getattr(
                msg.model_extra or {}, "reasoning_content", None
            )
            if not outputs.strip() and reasoning:
                outputs = reasoning
            usage = response.usage
            if usage:
                self.completion_tokens += getattr(usage, "completion_tokens", None) or 0
                self.prompt_tokens += getattr(usage, "prompt_tokens", None) or 0
            return outputs

    idx = random.randint(0, 100000)
    opponent = HeuristicsPlayer(
        battle_format=str(cfg.battle_format),
        account_configuration=AccountConfiguration(f"Heuristic{idx}", ""),
    )
    gpt = LocalGPTPlayer(
        config=cfg,
        api_key=api_key,
        backend=model_name,
        reason_algo=str(cfg.reason_algo),
        save_replay_dir="",
        account_configuration=AccountConfiguration(f"GPTPaper{idx}", ""),
    )
    opponent._dynamax_disable = True
    gpt._dynamax_disable = True

    print(f"[gpt_paper] cfg={yaml_path}  format={cfg.battle_format}  action_format={cfg.action_format}")
    print(f"[gpt_paper] knowledge={cfg.knowledge}  model={model_name}  url={base_url}")

    await gpt.battle_against(opponent, n_battles=n_battles)

    print(f"[gpt_paper] win_rate={gpt.win_rate}  exceptions={gpt.except_cnt}/{gpt.total_cnt}")
    print(f"[gpt_paper] prompt_tokens={gpt.prompt_tokens}  completion_tokens={gpt.completion_tokens}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("heuristic", "gpt_paper"), required=True)
    parser.add_argument("--battles", type=int, default=1, help="Number of battles")
    args = parser.parse_args()

    if args.mode == "heuristic":
        await run_heuristic_smoke(args.battles)
    else:
        await run_gpt_paper_smoke(args.battles)


if __name__ == "__main__":
    asyncio.run(main())
