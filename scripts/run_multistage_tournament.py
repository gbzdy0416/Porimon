#!/usr/bin/env python3
"""
Multi-stage tournament ablation, independent from all previously run experiments.

Unless noted with "-v" (not full KAG), every variant runs with the "thesis-only" static
knowledge extras enabled (ability/item blurbs + damage-oracle appendix, i.e.
ablation_mode=False — the "full KAG" condition). Unless a battle explicitly sweeps T,
every variant uses T=3.

None of this reuses any previously collected data (original 7500-battle round robin was
T=0; the full-knowledge-ablation script tests T=0 only; the short-term-KAG-ablation
script tests T=3/T=2048 only). T=3, T=5, T=10, alpha=0.5, and the full-KAG+T=3 combination
are all new, so every pair here is played from scratch.

CONFIG REVISION 2026-07-24-t-sweep-3-5-10: T-sweep changed from 5/10/1000 to 3/5/10.
Results across revisions are not comparable; resuming a pre-revision run dir is refused
via the config_revision.txt marker.

SCHEDULING MODEL (as specified): rather than pre-defined dependent "stages", this uses
two flat structures:

  - `battles`: every one of the 24 pairs, upfront, each referencing its two players by
    NAME. A battle's players may not exist yet (e.g. "w1" isn't known until the
    uniform-alpha three-way resolves).
  - `players`: a dict of name -> PlayerSpec that starts with everything statically
    known (lt0, lt0-v, pokellmon@T3/5/10, the 6 alpha variants, heuristic) and GROWS
    as aliases (p, w1, w2, wa, wb) and derived variants (w1_t3, w1_t10, w2_t3,
    w2_t10) get resolved.

Pipeline after every completed battle:
  1. If the battle belongs to a 3-way alias group (p/w1/w2/wa/wb) and all three of that
     group's battles are now done, compute the winner (aggregate win rate) and add it
     to `players` under the alias name.
  2. Check pending derived-player constructors (e.g. "w1_t10" needs "w1"); build and
     register any whose dependencies are now satisfied.
  3. Scan every still-pending battle; launch any whose both players are now in
     `players`.

This uses asyncio concurrency (not OS threads) — the right tool here since every task
is I/O-bound (waiting on the LLM API / Showdown server), matching how run_matchup /
run_agent_ablation_pool.py already work.

Winner rule: highest AGGREGATE win rate across a group's 3 pairs, no significance test —
if variants are statistically indistinguishable, that itself is a valid finding to report;
a nominal winner is still picked by raw win rate solely to decide which configuration
feeds into the next battles.

Usage:

  # Inspect the full plan without connecting to Showdown or spending anything:
  python scripts/run_multistage_tournament.py --dry-run

  # Run for real:
  python scripts/run_multistage_tournament.py --battles 500 --env-file configs/gpt_paper.env

  # Resume an interrupted run:
  python scripts/run_multistage_tournament.py --resume --run-dir battle_log/multistage_tournament/<run_id>
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import run_agent_ablation_pool as pool  # noqa: E402

DEFAULT_OUT = pool.ROOT / "battle_log" / "multistage_tournament"
DEFAULT_T = 5
T_SWEEP = [3, 5, 10]
# Bump when a change makes new battles incomparable with old run dirs (see module
# docstring). Written to <run_dir>/config_revision.txt on fresh runs, verified on
# --resume.
CONFIG_REVISION = "2026-07-24-t-sweep-3-5-10"

# ---------------------------------------------------------------------------
# Spec + override registry (T / full-KAG overrides applied post-construction,
# same technique as run_full_knowledge_ablation.py / run_short_term_kag_ablation.py)
# ---------------------------------------------------------------------------

OVERRIDES: Dict[str, Tuple[int, Optional[bool]]] = {}  # name -> (T, full_kag)


def _register(spec: pool.PlayerSpec, T: int, full_kag: Optional[bool]) -> pool.PlayerSpec:
    OVERRIDES[spec.name] = (T, full_kag)
    return spec


def thesis_spec(name: str, *, long_term_kag: bool, alpha: float = 0.5,
                 opp_weight: float = 0.7, use_mon_weights: bool = False,
                 T: int = DEFAULT_T, full_kag: bool = True) -> pool.PlayerSpec:
    spec = pool.PlayerSpec(
        name, "thesis", long_term_kag,
        retrieval_alpha=alpha, retrieval_opp_weight=opp_weight,
        use_mon_weights=use_mon_weights,
    )
    return _register(spec, T, full_kag)


def pokellmon_spec(name: str, *, T: int) -> pool.PlayerSpec:
    return _register(pool.PlayerSpec(name, "pokellmon"), T, None)


def t_variant_spec(base: pool.PlayerSpec, T: int) -> pool.PlayerSpec:
    if T == 5:
        return base
    return thesis_spec(
        f"{base.name}_t{T}", long_term_kag=base.long_term_kag, alpha=base.retrieval_alpha,
        opp_weight=base.retrieval_opp_weight, use_mon_weights=base.use_mon_weights,
        T=T, full_kag=True,
    )


_original_make_player = pool._make_player


def _make_player_with_overrides(spec: pool.PlayerSpec, **kwargs: Any):
    player = _original_make_player(spec, **kwargs)
    override = OVERRIDES.get(spec.name)
    if override is not None:
        T, full_kag = override
        player.config.T = T
        if full_kag is not None:
            # Extended = thesis-only prompt blocks AND the Smogon damage-oracle
            # appendix; both must track full_kag. The pool's _make_player
            # hardcodes include_damage_ranges=False, which silently stripped the
            # damage appendix from every full-KAG player in pre-revision runs
            # (e.g. 20260711-224307). Regular ("-v") keeps both off, matching
            # the information available to the pokellmon baseline.
            player.ablation_mode = not full_kag
            player.include_damage_ranges = full_kag
    return player


pool._make_player = _make_player_with_overrides

# ---------------------------------------------------------------------------
# Static players (available from the start)
# ---------------------------------------------------------------------------

LT0_V = thesis_spec("thesis_lt0_v", long_term_kag=False, full_kag=False)
LT0 = thesis_spec("thesis_lt0", long_term_kag=False, full_kag=True)
POKELLMON_T3 = pokellmon_spec("pokellmon_t3", T=3)
POKELLMON_T5 = pokellmon_spec("pokellmon_t5", T=5)
POKELLMON_T10 = pokellmon_spec("pokellmon_t10", T=10)
HEURISTIC = pool.ALL_SPECS["heuristic"]

ALPHAS = [0.3, 0.5, 0.7]
UNIFORM_SPECS = {a: thesis_spec(f"lt1_uniform_a{a:g}".replace(".", ""), long_term_kag=True,
                                  alpha=a, use_mon_weights=False, full_kag=True)
                  for a in ALPHAS}
WEIGHTED_SPECS = {a: thesis_spec(f"lt1_weighted_a{a:g}".replace(".", ""), long_term_kag=True,
                                   alpha=a, use_mon_weights=True, full_kag=True)
                   for a in ALPHAS}

STATIC_PLAYERS: Dict[str, pool.PlayerSpec] = {
    s.name: s for s in [
        LT0_V, LT0, POKELLMON_T3, POKELLMON_T5, POKELLMON_T10, HEURISTIC,
        *UNIFORM_SPECS.values(), *WEIGHTED_SPECS.values(),
    ]
}

# ---------------------------------------------------------------------------
# Derived players: buildable only once their dependency player(s) are available
# ---------------------------------------------------------------------------

PENDING_CONSTRUCTORS: Dict[str, Tuple[List[str], Callable[[Dict[str, pool.PlayerSpec]], pool.PlayerSpec]]] = {
    "w1_t3": (["w1"], lambda p: t_variant_spec(p["w1"], 3)),
    "w1_t10": (["w1"], lambda p: t_variant_spec(p["w1"], 10)),
    "w2_t3": (["w2"], lambda p: t_variant_spec(p["w2"], 3)),
    "w2_t10": (["w2"], lambda p: t_variant_spec(p["w2"], 10)),
}

# ---------------------------------------------------------------------------
# Battles: every pair, upfront, referencing players BY NAME
# ---------------------------------------------------------------------------

ALIAS_GROUPS: Dict[str, List[str]] = {
    "p": ["p_t3_t5", "p_t3_t10", "p_t5_t10"],
    "w1": ["w1_a03_a05", "w1_a03_a07", "w1_a05_a07"],
    "w2": ["w2_a03_a05", "w2_a03_a07", "w2_a05_a07"],
    "wa": ["wa_t3_t5", "wa_t3_t10", "wa_t5_t10"],
    "wb": ["wb_t3_t5", "wb_t3_t10", "wb_t5_t10"],
}


@dataclass
class Battle:
    label: str
    player_a: str
    player_b: str
    alias_group: Optional[str] = None
    status: str = "pending"  # pending / running / done
    result: Optional[Dict[str, Any]] = None


def build_battles() -> List[Battle]:
    return [
        Battle("lt0v_vs_p", "thesis_lt0_v", "p"),

        Battle("lt0_vs_lt0v", "thesis_lt0", "thesis_lt0_v"),

        Battle("p_t3_t5", "pokellmon_t3", "pokellmon_t5", "p"),
        Battle("p_t3_t10", "pokellmon_t3", "pokellmon_t10", "p"),
        Battle("p_t5_t10", "pokellmon_t5", "pokellmon_t10", "p"),

        Battle("w1_a03_a05", "lt1_uniform_a03", "lt1_uniform_a05", "w1"),
        Battle("w1_a03_a07", "lt1_uniform_a03", "lt1_uniform_a07", "w1"),
        Battle("w1_a05_a07", "lt1_uniform_a05", "lt1_uniform_a07", "w1"),

        Battle("w2_a03_a05", "lt1_weighted_a03", "lt1_weighted_a05", "w2"),
        Battle("w2_a03_a07", "lt1_weighted_a03", "lt1_weighted_a07", "w2"),
        Battle("w2_a05_a07", "lt1_weighted_a05", "lt1_weighted_a07", "w2"),

        Battle("wa_t3_t5", "w1_t3", "w1", "wa"),
        Battle("wa_t3_t10", "w1_t3", "w1_t10", "wa"),
        Battle("wa_t5_t10", "w1", "w1_t10", "wa"),

        Battle("wb_t3_t5", "w2_t3", "w2", "wb"),
        Battle("wb_t3_t10", "w2_t3", "w2_t10", "wb"),
        Battle("wb_t5_t10", "w2", "w2_t10", "wb"),

        Battle("lt0_vs_heuristic", "thesis_lt0", "heuristic"),
        Battle("p_vs_heuristic", "p", "heuristic"),
        Battle("wa_vs_heuristic", "wa", "heuristic"),
        Battle("wb_vs_heuristic", "wb", "heuristic"),

        # Cross-lineage finale: the three per-lineage champions (pokellmon T-sweep
        # winner, uniform-long-term-KAG T-sweep winner, weighted-long-term-KAG
        # T-sweep winner) head-to-head against each other. Added after noticing the
        # original plan only pitted each lineage champion against heuristic, never
        # against the other champions directly.
        Battle("p_vs_wa", "p", "wa"),
        Battle("p_vs_wb", "p", "wb"),
        Battle("wa_vs_wb", "wa", "wb"),
    ]


def print_plan(battles: List[Battle], battles_per_pair: int) -> None:
    print("=" * 70)
    print("MULTI-STAGE TOURNAMENT PLAN (dry run — nothing will be executed)")
    print("=" * 70)
    for b in battles:
        tag = f"  [alias group: {b.alias_group}]" if b.alias_group else ""
        print(f"  {b.label}: {b.player_a}  vs  {b.player_b}   [{battles_per_pair} battles]{tag}")
    print(f"\nTOTAL PAIRS: {len(battles)}   "
          f"TOTAL BATTLES (at {battles_per_pair}/pair): {len(battles) * battles_per_pair}")
    print("(Players named w1/w2/p/wa/wb/*_t3/*_t10 are resolved dynamically once "
          "their prerequisite battles complete — see module docstring for the pipeline.)")
    print("=" * 70)


def _oracle_preflight() -> None:
    """Fail fast if the Smogon damage oracle cannot serve requests.

    Every full-KAG player injects the damage appendix on every turn; when the
    oracle is broken, build_thesis_kag_text degrades to an 'Estimated damage:
    unavailable' line and thousands of battles would silently run without the
    very component this revision enables.
    """
    from damage_oracle import DamageOracle  # noqa: E402 (scripts/ on sys.path)

    try:
        oracle = DamageOracle(timeout=10.0, gen=8)
        res = oracle.calculate(
            "garchomp", "heatran", "earthquake",
            attacker_level=84, defender_level=84,
        )
        scenarios = getattr(res, "scenarios", None) or []
        usable = [s for s in scenarios if not getattr(s, "error", None)]
        if not usable:
            raise RuntimeError(f"probe returned no usable scenario: {res!r}")
    except SystemExit:
        raise
    except Exception as exc:
        print(
            "[multistage] FATAL: damage-oracle preflight failed "
            f"({type(exc).__name__}: {exc}).\n"
            "  Fix before launching (all full-KAG players need the oracle every turn):\n"
            "    1. cd repos/pokemon-showdown && npm install    # provides @smogon/calc\n"
            "    2. optionally ./scripts/start_damage_oracle_server.sh and\n"
            "       export DAMAGE_ORACLE_URL=http://127.0.0.1:8090/\n"
            "  Or pass --skip-oracle-preflight to launch anyway (NOT recommended).",
            file=sys.stderr, flush=True,
        )
        raise SystemExit(2)
    mode = os.environ.get("DAMAGE_ORACLE_URL", "").strip() or "node subprocess (no DAMAGE_ORACLE_URL)"
    print(f"[multistage] damage oracle OK via {mode}", flush=True)


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--battles", type=int, default=500)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--model", default=None)
    parser.add_argument("--battle-format",
                         default=os.environ.get("BATTLE_FORMAT", "gen8randombattle"))
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--env-file", type=Path, default=pool._default_env_file())
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--run-dir", type=Path, default=None)
    parser.add_argument("--checkpoint-every", type=int, default=1)
    parser.add_argument("--no-tqdm", action="store_true")
    parser.add_argument("--max-concurrent", type=int, default=12)
    parser.add_argument(
        "--skip-oracle-preflight", action="store_true",
        help="Skip the startup damage-oracle probe (NOT recommended: full-KAG "
             "players inject oracle output every turn).",
    )
    parser.add_argument(
        "--launch-stagger-seconds",
        type=float,
        default=2.0,
        help="Pause between starting matchups (spreads Showdown logins / API burst). 0=off.",
    )
    args = parser.parse_args()

    battles = build_battles()

    if args.dry_run:
        print_plan(battles, args.battles)
        return

    import random
    random.seed(args.seed)
    pool._load_env_file(args.env_file)
    if args.model:
        os.environ["OPENAI_MODEL"] = args.model.strip()
    pool._prepare_imports()
    os.chdir(pool.POKELLMON)

    from llm_api import resolve_openai_model, resolve_reasoning_effort, resolve_service_tier  # noqa: E402

    print(
        f"[multistage] LLM model={resolve_openai_model()} "
        f"tier={resolve_service_tier()} reasoning={resolve_reasoning_effort()} "
        f"max_concurrent={args.max_concurrent}",
        flush=True,
    )
    if args.max_concurrent >= 8:
        print(
            "[multistage] high concurrency: all matchups may show 0/N games for "
            "10–30+ minutes before the first finishes — normal under parallel LLM load.",
            flush=True,
        )

    if not args.skip_oracle_preflight:
        _oracle_preflight()

    zero_game_timeout_s = pool._zero_game_timeout_seconds()
    if args.max_concurrent >= 8:
        # First finished game is much slower when many matchups hit API/Showdown together.
        zero_game_timeout_s = max(zero_game_timeout_s, args.max_concurrent * 450.0)
        print(
            f"[multistage] zero_game_timeout={zero_game_timeout_s:.0f}s "
            f"(scaled for max_concurrent={args.max_concurrent})",
            flush=True,
        )

    if args.resume:
        if args.run_dir is None:
            latest = args.out_dir / "latest_run.txt"
            if not latest.is_file():
                raise RuntimeError("No latest_run.txt found; pass --run-dir or start fresh.")
            out_dir = Path(latest.read_text(encoding="utf-8").strip()).expanduser().resolve()
        else:
            out_dir = args.run_dir.expanduser().resolve()
        if not out_dir.is_dir():
            raise RuntimeError(f"Cannot resume missing run directory: {out_dir}")
    else:
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_dir = args.out_dir / run_id
    out_dir.mkdir(parents=True, exist_ok=True)

    revision_path = out_dir / "config_revision.txt"
    if args.resume:
        stamp = revision_path.read_text(encoding="utf-8").strip() if revision_path.is_file() else ""
        if stamp != CONFIG_REVISION:
            raise RuntimeError(
                f"Run dir {out_dir} was produced by config revision "
                f"{stamp or '<pre-revision>'}; this script is {CONFIG_REVISION}. "
                "Full-KAG players now include the damage-oracle appendix, so old "
                "battles are not comparable — start a fresh run (omit --resume), "
                "or use the matching older script version to finish that run."
            )
    else:
        revision_path.write_text(CONFIG_REVISION + "\n", encoding="utf-8")

    run_tag = pool._username_run_tag(out_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "latest_run.txt").write_text(str(out_dir) + "\n", encoding="utf-8")

    checkpoint = pool._load_checkpoint(out_dir)
    checkpoint.setdefault("completed_matchups", {})
    checkpoint.setdefault("battle_results", {})
    checkpoint.setdefault("resolved_players", {})
    pool._normalize_checkpoint(checkpoint)

    disable_tqdm = args.no_tqdm or not sys.stderr.isatty()
    sync_lock = threading.Lock()
    semaphore = asyncio.Semaphore(args.max_concurrent)

    players: Dict[str, pool.PlayerSpec] = dict(STATIC_PLAYERS)
    # Local copy: PENDING_CONSTRUCTORS is a module-level template and must not be
    # mutated in place, or a second invocation of main() within the same process
    # (e.g. tests, or any future programmatic reuse) would find it already drained.
    pending_constructors = dict(PENDING_CONSTRUCTORS)
    running: Dict[asyncio.Task, Battle] = {}
    pair_counter = 0

    def _launch_battle(b: Battle) -> None:
        """Fully synchronous registration — create_task + running[...] = b happen in
        one synchronous pass, so the scheduler's `while running:` loop can never
        observe an empty `running` dict between a battle becoming launchable and it
        actually being tracked (the same race class fixed in the earlier revision)."""
        nonlocal pair_counter
        b.status = "running"
        idx = pair_counter
        pair_counter += 1
        spec_a, spec_b = players[b.player_a], players[b.player_b]

        async def _run() -> Dict[str, Any]:
            backoff = 10.0
            attempt = 0
            while True:
                attempt += 1
                async with semaphore:
                    try:
                        _, summary = await pool.run_matchup(
                            spec_a, spec_b,
                            battles=args.battles, battle_format=args.battle_format,
                            out_dir=out_dir, base_out_dir=args.out_dir,
                            account_seed=idx * 2, run_tag=run_tag,
                            pair_index=idx, total_pairs=len(battles),
                            checkpoint=checkpoint, checkpoint_every=args.checkpoint_every,
                            disable_tqdm=disable_tqdm, sync_lock=sync_lock,
                            zero_game_timeout_s=zero_game_timeout_s,
                        )
                        return summary
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        # LLM call timeouts are handled by per-player fallback
                        # (max_retries=0 + _fallback_choose_move).  This catches
                        # matchup-level failures only (Showdown disconnect,
                        # zero-game timeout, etc.).  run_matchup reads existing
                        # JSONL on re-entry, so retries continue from where it
                        # left off — not from battle 0.
                        print(
                            f"[multistage] {b.label}: attempt {attempt} failed "
                            f"({type(exc).__name__}: {exc}); retrying in {backoff:.0f}s…",
                            file=sys.stderr, flush=True,
                        )
                # Release the semaphore during backoff so other matchups
                # can use the concurrency slot while we wait.
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 300.0)  # cap at 5 min

        task = asyncio.create_task(_run())
        running[task] = b

    def _resolve_alias_if_ready(group_name: str) -> None:
        if group_name in players:
            return
        labels = ALIAS_GROUPS[group_name]
        group_battles = [b for b in battles if b.label in labels]
        if not all(b.status in ("done", "failed") for b in group_battles):
            return
        if any(b.status == "failed" for b in group_battles):
            failed = [b.label for b in group_battles if b.status == "failed"]
            print(f"[multistage] alias group '{group_name}' has failed battles "
                  f"({', '.join(failed)}); use --resume to retry", file=sys.stderr, flush=True)
            return  # leave unresolved; dependent battles won't launch until --resume
        totals: Dict[str, Tuple[int, int]] = {}
        for b in group_battles:
            aw, n = b.result["a_wins"], b.result["battles"]
            bw = n - aw
            wa_, ba_ = totals.get(b.player_a, (0, 0))
            totals[b.player_a] = (wa_ + aw, ba_ + n)
            wb_, bb_ = totals.get(b.player_b, (0, 0))
            totals[b.player_b] = (wb_ + bw, bb_ + n)
        rates = {n: f"{w}/{tot} ({w/tot:.1%})" for n, (w, tot) in totals.items()}
        winner_name = max(totals, key=lambda n: totals[n][0] / totals[n][1])
        print(f"[multistage] group '{group_name}' records: {rates}", flush=True)
        print(f"[multistage] group '{group_name}' resolved -> '{winner_name}' "
              f"(no significance test applied)", flush=True)
        players[group_name] = players[winner_name]
        checkpoint["resolved_players"][group_name] = winner_name
        pool._write_checkpoint(out_dir, checkpoint)

    def _resolve_constructors() -> None:
        changed = True
        while changed:
            changed = False
            for name, (deps, ctor) in list(pending_constructors.items()):
                if name in players:
                    continue
                if all(d in players for d in deps):
                    players[name] = ctor(players)
                    del pending_constructors[name]
                    print(f"[multistage] derived player '{name}' "
                          f"(from {deps}) -> config ready", flush=True)
                    changed = True

    async def _launch_ready_battles() -> None:
        stagger = max(0.0, args.launch_stagger_seconds)
        for b in battles:
            if b.status == "pending" and b.player_a in players and b.player_b in players:
                if stagger > 0:
                    await asyncio.sleep(stagger)
                _launch_battle(b)

    await _launch_ready_battles()

    while running:
        done, _ = await asyncio.wait(list(running.keys()), return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            b = running.pop(task)
            # Check if the task failed (e.g. MatchupZeroGameTimeout after all retries)
            exc = task.exception()
            if exc is not None:
                b.status = "failed"
                print(f"[multistage] FAILED {b.label}: {b.player_a} vs {b.player_b} "
                      f"-> {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                checkpoint.setdefault("failed_battles", []).append(b.label)
                pool._write_checkpoint(out_dir, checkpoint)
                continue
            b.status = "done"
            b.result = task.result()
            checkpoint["battle_results"][b.label] = b.result
            pool._write_checkpoint(out_dir, checkpoint)
            print(f"[multistage] finished {b.label}: {b.player_a} vs {b.player_b} -> "
                  f"{b.result['a_wins']}/{b.result['battles']}", flush=True)
            if b.alias_group:
                _resolve_alias_if_ready(b.alias_group)

        # Pipeline, synchronous, before the loop condition is re-checked:
        # resolved aliases -> newly-buildable derived players -> newly-launchable battles.
        _resolve_constructors()
        await _launch_ready_battles()

    # ---- final summary ----
    summary_path = out_dir / "matchup_summary.csv"
    rows = []
    failed_labels = []
    for b in battles:
        if b.status == "failed" or b.result is None:
            failed_labels.append(b.label)
            rows.append({"label": b.label, "alias_group": b.alias_group or "", "status": "failed"})
            continue
        row = dict(b.result)
        row["label"] = b.label
        row["alias_group"] = b.alias_group or ""
        row["status"] = "done"
        rows.append(row)
    fieldnames = sorted({k for r in rows for k in r.keys()})
    with summary_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    winners_path = out_dir / "resolved_players.json"
    winners_path.write_text(
        json.dumps({k: v for k, v in checkpoint["resolved_players"].items()}, indent=2),
        encoding="utf-8",
    )

    if failed_labels:
        print(f"\n[multistage] DONE with {len(failed_labels)} FAILED pairs: "
              f"{', '.join(failed_labels)}", flush=True)
        print(f"[multistage] Use --resume to retry failed pairs.", flush=True)
    else:
        print(f"\n[multistage] ALL DONE. {len(rows)} pairs completed.", flush=True)
    print(f"[multistage] summary: {summary_path}", flush=True)
    print(f"[multistage] resolved: {winners_path} -> {checkpoint['resolved_players']}",
          flush=True)


if __name__ == "__main__":
    asyncio.run(main())
