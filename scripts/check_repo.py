#!/usr/bin/env python3
"""Check Porimon source offline; never load credentials or run battles."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tokenize

REQUIRED = (
    "README.md",
    ".gitignore",
    "requirements.txt",
    "environment.yml",
    "configs/gpt_paper.env.example",
    "scripts/agent_player.py",
    "scripts/llm_api.py",
    "scripts/pokemon_meta_db.py",
    "scripts/damage_oracle.py",
    "scripts/build_pokemon_meta_db.py",
    "scripts/run_agent_ablation_pool.py",
    "scripts/run_multistage_tournament.py",
    "scripts/start_showdown.sh",
    "repos/PokeLLMon/src/player/gpt_player.py",
    "repos/PokeLLMon/src/data/static/pokedex/gen8pokedex.json",
    "repos/pokemon-showdown/package.json",
    "repos/pokemon-showdown/package-lock.json",
    "repos/pokemon-showdown/config/config-example.js",
)

# Imported modules must not open outbound connections. Do not instantiate players
# or load configuration files; socketpair used by asyncio remains available.
IMPORT_CHECK = r'''
import importlib
from pathlib import Path
import socket
import sys

def offline_only(*args, **kwargs):
    raise RuntimeError("Network access is disabled during the offline import check")

socket.create_connection = offline_only
socket.socket.connect = offline_only
socket.socket.connect_ex = offline_only
root = Path(sys.argv[1])
sys.path[:0] = [str(root / "scripts"), str(root / "repos" / "PokeLLMon")]
for name in ("llm_api", "pokemon_meta_db", "damage_oracle", "agent_player",
             "run_agent_ablation_pool", "run_multistage_tournament"):
    importlib.import_module(name)
    print("PASS import " + name)
'''


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--imports", action="store_true", help="Also check installed Python dependencies via imports")
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    failures: list[str] = []

    for relative in REQUIRED:
        if not (root / relative).is_file():
            failures.append(f"Missing required file: {relative}")
    if not failures:
        print(f"PASS {len(REQUIRED)} required files")

    python_files = sorted((root / "scripts").glob("*.py"))
    python_files += sorted((root / "repos" / "PokeLLMon" / "src").rglob("*.py"))
    syntax_failures = 0
    for path in python_files:
        try:
            with tokenize.open(path) as source:
                compile(source.read(), str(path), "exec", dont_inherit=True)
        except (SyntaxError, OSError, UnicodeError) as exc:
            syntax_failures += 1
            failures.append(f"Python syntax {path.relative_to(root)}: {exc}")
    if python_files and not syntax_failures:
        print(f"PASS syntax for {len(python_files)} Python files (no bytecode written)")

    for executable, option, pattern in (("bash", "-n", "*.sh"), ("node", "--check", "*.js")):
        program = shutil.which(executable)
        if program is None:
            print(f"SKIP {executable} syntax checks: executable not on PATH")
            continue
        files = sorted((root / "scripts").glob(pattern))
        tool_failures = 0
        for path in files:
            try:
                result = subprocess.run([program, option, str(path)], capture_output=True, text=True, timeout=30)
                if result.returncode:
                    tool_failures += 1
                    failures.append(f"{executable} syntax {path.relative_to(root)}: {result.stderr.strip()}")
            except (OSError, subprocess.TimeoutExpired) as exc:
                tool_failures += 1
                failures.append(f"{executable} syntax {path.relative_to(root)}: {exc}")
        if files and not tool_failures:
            print(f"PASS syntax for {len(files)} {executable} scripts")

    if args.imports:
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("OPENAI_", "LONG_TERM_KAG_"))
               and key not in ("PYTHONPATH", "GPT_PAPER_ENV_FILE")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            result = subprocess.run(
                [sys.executable, "-B", "-c", IMPORT_CHECK, str(root)],
                cwd=root, env=env, capture_output=True, text=True, timeout=60,
            )
            if result.stdout:
                print(result.stdout.rstrip())
            if result.returncode:
                failures.append("Core import check failed:\n" + result.stderr.strip())
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(f"Core import check failed: {exc}")

    for failure in failures:
        print("FAIL " + failure, file=sys.stderr)
    if failures:
        return 1
    print("Offline checks passed. No battles, API calls or package installation performed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
