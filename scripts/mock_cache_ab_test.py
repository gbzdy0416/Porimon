#!/usr/bin/env python3
"""A/B mock test: does busting the prompt cache avoid relay-side 503s?

Hypothesis: long prompts with heavy shared prefixes (system prompt + battle
history) all hit the relay's prompt-cache layer; when that layer is overloaded,
requests 503. Busting the cache (unique nonce in the prefix) should route around
it. If both arms fail equally, the endpoint is just generally overloaded.

Design: ARMS ARE INTERLEAVED (cached, busted, cached, busted, ...) so that
time-correlated 503 waves affect both arms equally.

Mock data: synthetic battle-history prompt of realistic length (~7-8K chars,
matching real summarization prompts), plus the real LONG_TERM_KAG system prompt.

Usage (from repo root):

  python scripts/mock_cache_ab_test.py --n 8
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from agent_player import LONG_TERM_KAG_SYSTEM_PROMPT  # noqa: E402
from llm_api import chat_completion, resolve_openai_model  # noqa: E402
from run_agent_ablation_pool import _default_env_file, _load_env_file  # noqa: E402


def _mock_battle_prompt(n_turns: int = 40) -> str:
    """Synthetic but realistic summarization user prompt (~7-8K chars)."""
    lines = [
        "Summarize the following Gen 8 Random Battle into a compact JSON memory.",
        "",
        "Battle facts: format=gen8randombattle, turns=%d, result=win" % n_turns,
        "Our team: garchomp, dragapult, corviknight, slowkinggalar, heatran, tapufini",
        "Opponent revealed: landorustherian, weavile, ferrothorn, volcarona",
        "",
        "Turn-by-turn history:",
    ]
    moves = ["earthquake", "dragondarts", "bravebird", "scald", "magmastorm",
             "moonblast", "knockoff", "powerwhip", "flareblitz", "uturn"]
    for t in range(1, n_turns + 1):
        lines.append(
            "Turn %d: our garchomp used %s; opposing landorustherian used %s; "
            "the opposing landorustherian lost 23%% of its health; garchomp "
            "lost 18%% of its health." % (t, moves[t % 10], moves[(t + 3) % 10])
        )
        lines.append(
            "Turn %d detail: critical hit none; burn none; entry hazards: "
            "stealthrock on opposing side; leftovers recovery applied." % t
        )
    lines.append("")
    lines.append("Return exactly one JSON object with summary, tactical_lessons, "
                 "mistakes, retrieval_keys, our_mon_weights, opp_mon_weights.")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=8, help="calls per arm (interleaved)")
    parser.add_argument("--delay", type=float, default=2.0, help="seconds between calls")
    parser.add_argument("--env-file", type=Path,
                        default="/Users/zhuodongyin/Desktop/thesisproject/configs/gpt_paper.env")
    args = parser.parse_args()

    _load_env_file(Path(args.env_file))
    model = resolve_openai_model(None)
    mock_prompt = _mock_battle_prompt()
    print(f"[ab] model={model}, mock prompt {len(mock_prompt)} chars, "
          f"{args.n} calls/arm, interleaved")

    results = {"cached": [], "busted": []}
    for i in range(args.n):
        for arm in ("cached", "busted"):
            sys_prompt = LONG_TERM_KAG_SYSTEM_PROMPT
            if arm == "busted":
                sys_prompt = f"[request-nonce {uuid.uuid4()}]\n" + sys_prompt
            t0 = time.monotonic()
            try:
                text, _ = chat_completion(
                    model=model,
                    user_prompt=mock_prompt,
                    system_prompt=sys_prompt,
                    temperature=0.2,
                    json_format=True,
                    max_tokens=None,
                )
                dt = time.monotonic() - t0
                results[arm].append((True, dt))
                print(f"[ab] #{i+1} {arm:6s} OK   {dt:5.1f}s", flush=True)
            except Exception as exc:  # noqa: BLE001
                dt = time.monotonic() - t0
                results[arm].append((False, dt))
                print(f"[ab] #{i+1} {arm:6s} FAIL {dt:5.1f}s  "
                      f"{type(exc).__name__}: {str(exc)[:100]}", flush=True)
            time.sleep(args.delay)

    print()
    for arm in ("cached", "busted"):
        oks = [d for ok, d in results[arm] if ok]
        fails = len(results[arm]) - len(oks)
        mean_lat = sum(oks) / len(oks) if oks else float("nan")
        print(f"[ab] {arm:6s}: {len(oks)}/{len(results[arm])} ok, "
              f"{fails} failed, mean latency {mean_lat:.1f}s")


if __name__ == "__main__":
    main()
