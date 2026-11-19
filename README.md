# Porimon

Pokémon Showdown battle agent with short-term game knowledge and long-term battle memory. The implementation in this working tree is `scripts/agent_player.py` (`ThesisAgentPlayer`), built on a locally modified PokeLLMon copy.

This repository contains the Porimon implementation, experiment runners and thesis analysis material. The November 2026 source snapshot continues the original `gbzdy0416/Thesisproject` history. A real model-powered, memory-enabled matchup completed during validation; see [validation results](docs/runtime-validation.md) and [repository status](docs/repository-status.md) for the tested environment and remaining limitations. This execution check is not a reproduction of the paper's results.

## Code map

| Path | Purpose |
| --- | --- |
| `scripts/agent_player.py` | Porimon policy, knowledge context, long-term memory retrieval and persistence |
| `scripts/run_agent_ablation_pool.py` | Main configurable runner for pairwise agent comparisons |
| `scripts/run_multistage_tournament.py` | Historical multi-stage tournament protocol |
| `scripts/llm_api.py` | Shared OpenAI-compatible API adapter |
| `scripts/pokemon_meta_db.py`, `scripts/build_pokemon_meta_db.py` | Local species / move metadata database and builder |
| `scripts/damage_oracle.py`, `scripts/damage_oracle*.js` | Damage-calculation adapter and optional server |
| `repos/PokeLLMon/` | Modified upstream client, baselines, prompts and static game data; keep local modifications |
| `repos/pokemon-showdown/` | Local battle simulator and its Node dependency manifest |
| `configs/` | Example settings and private local credentials |
| `battle_log/`, `data/` | Local experimental outputs, memory and generated databases |
| `plan/`, `figures/` | Historical thesis notes and figures; not the runtime entrypoint |

The current scripts rely on this relative layout. Keep it intact until import and path handling have regression coverage.

## Environment

Run commands from the project root unless stated otherwise:

```bash
conda env create -f environment.yml
conda activate thesisproject
```

The environment requests Python 3.13. Python dependencies are in `requirements.txt`; their version ranges are not a reproducibility lockfile. The baseline import checks passed in the existing local environment during the 2026-11-19 cleanup; a fresh installation was not tested.

For the local simulator, install the dependencies from its own directory:

```bash
(cd repos/pokemon-showdown && npm ci)
```

Validation used Node.js 24.9.0 and a fresh `npm ci` from the simulator's lockfile, including `@smogon/calc`. Install Node dependencies inside `repos/pokemon-showdown`; do not copy `node_modules` from another installation. The existing local dependency directory failed to rebuild until dependencies were freshly installed in the validation copy. No package install is performed by the offline checks below.

## Offline checks

```bash
python scripts/check_repo.py
python scripts/check_repo.py --imports
python scripts/run_agent_ablation_pool.py --help
python scripts/run_multistage_tournament.py --help
```

The checker validates required local files, Python syntax, shell syntax and the available Node syntax checks. `--imports` also imports the main Python modules in a separate process without loading credential files. It does not start the simulator, play battles or call a model. It does not establish experimental reproducibility.

## API configuration

```bash
cp configs/gpt_paper.env.example configs/gpt_paper.env
# Edit the private file with your credentials and model identifier.
```

Set `OPENAI_API_KEY` and `OPENAI_MODEL`; use `OPENAI_BASE_URL` if your provider requires it. The example's model identifier is a historical setting, not a verified current model recommendation. API calls are made by `scripts/llm_api.py`, whose unset defaults are `priority` service tier and `medium` reasoning effort. The example file explicitly overrides reasoning effort to `none`.

For the main runner, use simple `KEY=value` lines in the environment file. Its Python loader preserves already exported variables and does not implement all Bash syntax. In particular, omit the `export` prefix in that file. Environment configuration is not automatically loaded merely by activating Conda.

## Starting a small comparison

Build the metadata database once:

```bash
python scripts/build_pokemon_meta_db.py --gen 8
```

Start Showdown in a separate terminal:

```bash
bash scripts/start_showdown.sh
```

Then explicitly choose a small comparison. This command makes model API calls:

```bash
python scripts/run_agent_ablation_pool.py \
  --players heuristic thesis_lt0 \
  --battles 1 \
  --parallel-matchups 1 \
  --env-file configs/gpt_paper.env
```

`thesis_lt0` uses the extended game-information profile without long-term memory. Memory-enabled choices include `thesis_lt1_uniform_a03`, `thesis_lt1_weighted_a03` and `thesis_lt1_weighted_a07`; inspect `--help` and the runner's `PlayerSpec` definitions before selecting a protocol. Omitting `--players` and `--battles` runs the full default pool with 100 battles per pair.

For a resumed run, pass an **absolute** run-directory path; the runner currently changes its working directory before resolving this argument:

```bash
python scripts/run_agent_ablation_pool.py \
  --resume --run-dir "$PWD/battle_log/agent_ablation_pool/YOUR_RUN_ID" \
  --players heuristic thesis_lt0 --battles 1
```

Match the original run's player set and settings when resuming. Review existing records first; a successful resume command alone does not verify protocol compatibility.

## Historical scripts

- `scripts/run_gpt_paper.sh` wraps the legacy PokeLLMon Hydra entrypoint. It accepts either a configuration file or exported API settings. Its no-argument path still uses legacy imports, requires PyTorch outside the base requirements, and contains a 101-battle loop. Use the main runner above for a small comparison.
- `scripts/mock_cache_ab_test.py` is a **live API diagnostic**, despite “mock” in its name.
- `scripts/smoke_test_lt0w.py` is a manual smoke script, not an offline unit test.
- `start_when_healthy.sh`, `supervise_multistage.sh` and the KAG watcher scripts contain historical machine/run settings. Inspect them before use; some continuously make API requests or resume old experiments.
- `scripts/run_baselines_smoke.py` and other missing upstream helpers were restored from the original main commit. They are historical tools; the pool runner above is the validated entrypoint.

## Version control and local artifacts

Keep source, prompts, dependency manifests, example configuration and provenance notes in Git. Keep credentials, installed dependencies, generated databases, caches, battle logs and long-term memory stores local. Ignoring an artifact does not back it up: preserve experiment records separately before any later cleanup.

The source snapshot includes Porimon's implementation, runners, tests and historical thesis analysis material. Local credentials, source backup copies, installed dependencies and generated battle artifacts are excluded. Missing upstream files were restored from the original baseline without replacing existing local code. Review [remaining work](docs/repository-status.md) before a structural refactor.
