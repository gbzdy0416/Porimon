#!/usr/bin/env python3
"""Render watch_battles.py LLM transcripts (``output.jsonl``) into readable logs.

watch_battles.py writes one ``output.jsonl`` per player directory; each line is
one turn's full LLM exchange: system prompt, user prompt (battle state + KAG
blocks), and the raw LLM output. This renderer merges both players' streams
into one readable file per battle, ordered by turn:

    ===== Turn 7 — thesis_lt0_w =====
    --- PROMPT ---
    <full user prompt the LLM received>
    --- LLM OUTPUT ---
    <raw LLM response>

Notes:
  * Only turns with a successfully parsed LLM response are recorded by
    GPTPlayer. Turns that fell back to max-damage (parse/API failure) are
    absent from the jsonl — gaps in turn numbers are expected.
  * The system prompt is identical within a battle; it is printed once at the
    top of each file instead of per turn.

Usage (works on the server or locally after scp; stdlib only):

  python scripts/render_llm_transcript.py battle_log/watch/<stamp>_thesis_lt0_vs_thesis_lt0_w/
  python scripts/render_llm_transcript.py <watch_dir> --no-prompt            # decisions only
  python scripts/render_llm_transcript.py <watch_dir> --max-prompt-chars 4000
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("watch_dir", type=Path, help="watch_battles output dir (contains one subdir per player)")
    parser.add_argument("--no-prompt", action="store_true", help="only show LLM outputs (compact decision log)")
    parser.add_argument("--max-prompt-chars", type=int, default=0, help="truncate each prompt (0 = full)")
    parser.add_argument("--out", type=Path, default=None, help="output dir (default: <watch_dir>/transcripts)")
    args = parser.parse_args()

    if not args.watch_dir.is_dir():
        raise SystemExit(f"not a directory: {args.watch_dir}")

    # battle_tag -> list of (turn, player_name, record)
    battles: dict[str, list[tuple[int, str, dict]]] = defaultdict(list)
    jsonl_files = sorted(args.watch_dir.glob("*/output.jsonl"))
    if not jsonl_files:
        raise SystemExit(f"no */output.jsonl found under {args.watch_dir}")

    for jsonl in jsonl_files:
        player = jsonl.parent.name
        for line in jsonl.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            battles[str(rec.get("battle_tag", "?"))].append(
                (int(rec.get("turn", 0)), player, rec)
            )

    out_dir = args.out or (args.watch_dir / "transcripts")
    out_dir.mkdir(parents=True, exist_ok=True)

    for tag, items in sorted(battles.items()):
        items.sort(key=lambda x: (x[0], x[1]))
        players = sorted({p for _, p, _ in items})
        out: list[str] = [
            f"# Battle {tag}",
            f"# Players: {' vs '.join(players)}",
            f"# Recorded turns (successful LLM calls): {len(items)}",
            "",
        ]

        sys_prompts = sorted({str(r.get("system_prompt", "")) for _, _, r in items})
        if sys_prompts and sys_prompts[0]:
            out += [
                "# ===== System prompt (identical every turn; shown once) =====",
                sys_prompts[0],
                "",
            ]

        for turn, player, rec in items:
            out.append(f"\n===== Turn {turn} — {player} =====")
            if not args.no_prompt:
                prompt = str(rec.get("user_prompt", ""))
                if args.max_prompt_chars and len(prompt) > args.max_prompt_chars:
                    prompt = prompt[: args.max_prompt_chars] + (
                        f"\n…[truncated, {len(prompt) - args.max_prompt_chars} more chars]"
                    )
                out += ["--- PROMPT ---", prompt]
            out += ["--- LLM OUTPUT ---", str(rec.get("llm_output", ""))]

        path = out_dir / f"{tag}.md"
        path.write_text("\n".join(out), encoding="utf-8")
        print(f"[render] {path}  ({len(items)} recorded turns)")

    print(f"[render] done — {len(battles)} battle(s) → {out_dir}")


if __name__ == "__main__":
    sys.exit(main())
