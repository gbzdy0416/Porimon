# Repository status — 2026-11-19

## Source baseline

This snapshot preserves the locally developed Porimon agent, modified PokeLLMon client, experiment runners and thesis analysis material. It continues the original `gbzdy0416/Thesisproject` main history (`cd18519`). The separate `cursor/gpt-paper-env-file-0724` branch remains available for provenance comparison; its history was not merged wholesale.

The initial local copy had lost its Git metadata. Comparing it with the recovered remote found 379 missing tracked files. These were restored only where the target was absent: 376 Showdown files (mostly tests, plus migrations and chat plugins) and three historical helper scripts. Existing source and experiment records were preserved.

Treat `repos/PokeLLMon` as a modified vendor copy. Replacing it with a fresh upstream clone would discard local client, environment and player changes. `docs/pinned_commits.txt` records historical reference revisions; it does not independently prove which complete source snapshot produced each paper result.

## Validation

The actual pool runner completed one real model-powered Gen 8 matchup, with 24 turns and a persisted schema-v3 long-term memory record. Build, import, launcher and local integration checks also ran. See [runtime validation](runtime-validation.md) for commands, results and limitations, including observed policy fallbacks and an upstream DNS-dependent test failure. One successful battle is an execution check, not an estimate of performance or a paper reproduction.

## Runtime boundaries

| Entry | Purpose / caveat |
| --- | --- |
| `scripts/run_agent_ablation_pool.py` | Validated configurable runner; omitting player/count arguments selects the full pool with 100 battles per pair. |
| `scripts/run_multistage_tournament.py` | Historical multi-stage protocol with player overrides; review before reuse. |
| `scripts/run_gpt_paper.sh` | Legacy Hydra wrapper; default path imports extra dependencies and contains a 101-battle loop. |
| `scripts/check_repo.py` | Offline source and optional import checks. |
| `scripts/smoke_local_runtime.py` | Two bounded local battles with synthetic responses; no model API calls. |
| `scripts/mock_cache_ab_test.py` | Live API diagnostic despite its name. |
| `scripts/smoke_test_lt0w.py` | Manual script with filesystem and player-connection effects. |

Credentials remain in ignored local files. Installed dependencies, generated databases, battle logs, long-term memory stores and source backup copies are excluded from version control. Ignoring experiment records is not a backup strategy; preserve them separately.

## Follow-up work

1. Associate historical experiment directories with exact code, prompts, provider/model settings and configurations. The current source snapshot preserves development but does not reconstruct missing experiment provenance.
2. Resolve caller-relative paths before the pool runner changes directory. For now, use absolute output and resume paths.
3. Unify environment-file syntax and precedence. The Python loader accepts simple `KEY=value` and preserves exported variables; the shell wrapper sources files and replaces exported values.
4. Add behavioral coverage for request timing, legal action validation, retrieval cache invalidation and deterministic tied-score ordering. Existing tests observed opening-turn and invalid-action fallbacks; do not change paper behavior without a controlled comparison.
5. Separate supported runtime modules from historical upstream launchers and machine-specific watchdog scripts. Preserve the current layout until path/import tests cover a refactor.
6. Test a completely fresh Python installation and freeze a reproducible environment. Node dependencies were freshly installed from the lockfile in the validation copy; Python tests used the existing Conda environment.

No experimental algorithm or prompt was rewritten during this maintenance pass. Changes to startup preparation, documentation and ignored files are recorded with the source snapshot.
