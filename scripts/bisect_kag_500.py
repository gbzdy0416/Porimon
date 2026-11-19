#!/usr/bin/env python3
"""Bisect which parameter makes the long-term KAG summarization call 500.

Loads one pending item (a real stashed summarizer input) and tries the call with
progressively stripped parameters. Run from the repo root:

  python scripts/bisect_kag_500.py battle_log/multistage_tournament/20260808-082940

Prints OK/FAIL per variant — the first OK tells you what to drop.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from agent_player import LONG_TERM_KAG_SYSTEM_PROMPT, build_battle_memory_prompt  # noqa: E402
from llm_api import chat_completion, make_openai_client, resolve_openai_model  # noqa: E402
from run_agent_ablation_pool import _default_env_file, _load_env_file  # noqa: E402


def main() -> None:
    run_dir = Path(sys.argv[1])
    pending = sorted(run_dir.glob("**/*.pending/*.json"))
    if not pending:
        raise SystemExit(f"no pending files under {run_dir}")
    payload = json.loads(pending[0].read_text(encoding="utf-8"))
    prompt = build_battle_memory_prompt(payload["memory_input"])
    model = payload.get("model") or resolve_openai_model(None)
    print(f"[bisect] using {pending[0].name}")
    print(f"[bisect] model={model}, prompt {len(prompt)} chars")

    _load_env_file(_default_env_file())

    # 注意：reasoning_effort / service_tier 传 None 会回退到环境变量，
    # 要真正去掉参数必须把 env 置空（resolve_* 读到空字符串会返回 None）。
    variants = [
        ("A 原样（json_format+tier+effort）", {}, {}),
        ("B 去掉 response_format", {"json_format": False}, {}),
        ("C 去掉 reasoning_effort", {}, {"OPENAI_REASONING_EFFORT": ""}),
        ("D 去掉 service_tier", {}, {"OPENAI_SERVICE_TIER": ""}),
        ("E 显式 max_tokens=2000", {"max_tokens": 2000}, {}),
        ("F B+C+D 全去", {"json_format": False},
         {"OPENAI_REASONING_EFFORT": "", "OPENAI_SERVICE_TIER": ""}),
    ]

    for name, call_over, env_over in variants:
        saved = {}
        for k, v in env_over.items():
            saved[k] = os.environ.get(k)
            os.environ[k] = v
        kwargs = dict(
            model=model,
            user_prompt=prompt,
            system_prompt=LONG_TERM_KAG_SYSTEM_PROMPT,
            temperature=payload.get("temperature", 0.2),
            json_format=call_over.get("json_format", True),
        )
        if "max_tokens" in call_over:
            kwargs["max_tokens"] = call_over["max_tokens"]
        try:
            text, _usage = chat_completion(**kwargs)
            print(f"[bisect] {name}: OK（返回 {len(text)} 字符）")
        except Exception as exc:  # noqa: BLE001
            print(f"[bisect] {name}: FAIL {type(exc).__name__}: {str(exc)[:160]}")
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    # G：最小请求（短 prompt、裸参数）——判断端点本身是否活着
    try:
        client = make_openai_client()
        r = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "ping"}],
        )
        print(f"[bisect] G 最小请求: OK（{len(r.choices[0].message.content or '')} 字符）")
    except Exception as exc:  # noqa: BLE001
        print(f"[bisect] G 最小请求: FAIL {type(exc).__name__}: {str(exc)[:160]}")


if __name__ == "__main__":
    main()
