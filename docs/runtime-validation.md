# Runtime validation — 2026-11-19

## Real model-backed run

After updating the ignored local API credential, the configured model returned a valid JSON response through the application's shared API adapter. Then the unmodified pool runner completed one real matchup:

```bash
python scripts/run_agent_ablation_pool.py \
  --players heuristic thesis_lt1_weighted_a03 \
  --battles 1 --parallel-matchups 1 --no-tqdm \
  --matchup-zero-game-timeout 240 \
  --out-dir /absolute/path/to/validation-output \
  --env-file /absolute/path/to/configs/gpt_paper.env
```

The test environment set `OPENAI_TIMEOUT_SECONDS=25`, `POKELLMON_MAX_OUTPUT_LENGTH=256`, `POKELLMON_LLM_MAX_ATTEMPTS=1` and `MATCHUP_ZERO_GAME_MAX_RETRIES=1`. The process had an outer 480-second limit. These bounded test settings do not replace the experiment defaults.

Observed results:

- Process exited successfully after about 61 seconds; the recorded battle duration was 28.21 seconds.
- One matchup completed with 24 turns. The Porimon player won this single game; this is not a meaningful performance estimate.
- The runner produced game records, summary, checkpoint and memory/snapshot outputs.
- A schema-v3 memory record contained a nonempty model-generated summary and per-Pokémon weights.
- There were 23 successful logged decision outputs and five parse/fallback diagnostics. Existing fallback behavior allowed completion; this is not a zero-error run.
- No deferred memory-persistence error was recorded.

Private credentials and raw validation battle data were kept outside the committed source snapshot.

## Other checks

| Check | Outcome |
| --- | --- |
| Python imports | Six core modules passed in the existing Conda Python 3.13.13 environment. |
| Source syntax | Python, shell and Node syntax checks passed; see `scripts/check_repo.py`. |
| Launcher regression tests | All nine tests passed: seven environment cases and two Showdown fresh-directory/config-preservation cases. |
| Node dependency install | A fresh `npm ci` from the Showdown lockfile succeeded in the isolated copy and was then repeated in the original project. |
| Showdown build | Passed with fresh dependencies under Node.js 24.9.0. |
| TypeScript | `npm run tsc` passed. |
| Showdown lint | Passed. |
| Showdown Mocha | 2,330 passing, 67 pending, one failing DNS-dependent loopback test. |
| Synthetic local integration | Two bounded Gen 8 battles passed in the isolated copy and again from the repaired original project, including damage and memory checks. |

The single upstream failure expected reverse DNS for `127.0.0.1` to return `localhost`; the host returned an empty hostname list and the application classified it as unknown. The isolated IP-tools suite reproduced the failure. This limitation was recorded rather than hidden by changing the test or simulator behavior.

The original local `node_modules` contained an unusable esbuild executable. Installing from the lockfile fixed the build in both the isolated copy and the original project. The original startup script was then exercised successfully, and its test server was shut down. For a fresh checkout or a copied environment, run `npm ci` inside `repos/pokemon-showdown` instead of copying installed dependencies.

## Repeatable local checks

```bash
python scripts/check_repo.py --imports
python -m unittest discover -s tests -v
```

With the local Showdown server running, the synthetic integration test is:

```bash
python scripts/smoke_local_runtime.py
```

It uses dummy credentials, a deterministic response function, temporary memory and a turn-8 forfeit cutoff. It explicitly counts the existing opening-request fallback and checks that no other policy failures occurred. The cutoff can produce a game-over diagnostic from the opponent; the test verifies both battles reached completion. It makes no real model calls and does not write to existing experiment memory.

## Scope

This validation establishes that the current main runner, model adapter, local simulator and memory persistence can execute together. It does not reproduce the thesis experiments, validate all ablation variants or guarantee model quality. A fully fresh Python environment and a long tournament were not tested.
