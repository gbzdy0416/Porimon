#!/usr/bin/env python3
"""Backfill deferred long-term KAG memories (the no-retry persistence path).

When the battle-side summarizer call fails (API outage, 429, 5xx, …), the player
stashes the locally built summarizer input into a ``<memory>.pending/`` dir next
to the memory JSONL instead of retrying inline. Run this script once the API is
healthy again to regenerate those memories:

  python scripts/backfill_long_term_kag.py battle_log/multistage_tournament/<run_id>
  python scripts/backfill_long_term_kag.py --dry-run <run_dir>   # 只统计不落盘

Each pending file is processed independently: on success the memory row is
appended to the original memory JSONL and the pending file is removed; on
failure the file stays in place for the next run.

NOTE: backfilled memories arrive *late* — battles that already ran could not
retrieve them. That is the intended tradeoff of the no-retry design (nothing
lost, battles never blocked), and it is worth documenting when reporting
long-term KAG results.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from agent_player import (  # noqa: E402
    LONG_TERM_KAG_SYSTEM_PROMPT,
    append_jsonl,
    build_battle_memory_prompt,
    normalize_battle_memory,
)
from llm_api import chat_completion  # noqa: E402
from run_agent_ablation_pool import _default_env_file, _load_env_file  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path, help="run dir containing memories/**/*.pending/")
    parser.add_argument("--env-file", type=Path, default=_default_env_file())
    parser.add_argument("--dry-run", action="store_true", help="only count pending items")
    args = parser.parse_args()

    pending_files = sorted(args.run_dir.glob("**/*.pending/*.json"))
    if not pending_files:
        print(f"[backfill] no pending items under {args.run_dir}")
        return
    print(f"[backfill] {len(pending_files)} pending item(s) under {args.run_dir}")
    if args.dry_run:
        for f in pending_files:
            print(f"  {f.parent.name}/{f.name}")
        return

    _load_env_file(args.env_file)

    ok = failed = 0
    for f in pending_files:
        try:
            payload = json.loads(f.read_text(encoding="utf-8"))
            prompt = build_battle_memory_prompt(payload["memory_input"])
            text, _usage = chat_completion(
                model=payload["model"],
                user_prompt=prompt,
                system_prompt=LONG_TERM_KAG_SYSTEM_PROMPT,
                temperature=payload.get("temperature", 0.2),
                json_format=True,
                max_tokens=None,
            )
            from agent_player import _extract_json_object  # local import: keep top clean

            model_obj = _extract_json_object(text)
            row = normalize_battle_memory(
                model_obj, payload["memory_input"], model_name=payload["model"]
            )
            append_jsonl(Path(payload["memory_path"]), row)
            f.unlink()
            ok += 1
            print(f"[backfill] OK  {f.parent.name}/{f.name}")
        except Exception as exc:  # noqa: BLE001 — leave file for next pass
            failed += 1
            print(f"[backfill] FAIL {f.parent.name}/{f.name}: {type(exc).__name__}: {exc}")

    print(f"[backfill] done: {ok} succeeded, {failed} still pending")


if __name__ == "__main__":
    sys.exit(main())
