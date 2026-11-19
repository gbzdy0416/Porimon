#!/usr/bin/env python3
"""
Build a local SQLite DB for thesis agents: species (stats, types, abilities),
moves (from gen-N moves file), and full learnsets (learnset.json).

Data source: repos/PokeLLMon/src/data/static/ (same as PokeLLMon GenData).

Usage (from repo root):

    python scripts/build_pokemon_meta_db.py --gen 8
    python scripts/build_pokemon_meta_db.py --gen 9 --out data/pokemon_gen9.sqlite

Then in code:

    from pokemon_meta_db import PokemonMetaDB
    db = PokemonMetaDB()
    print(db.get_species("garchomp").to_dict())
    print(len(db.learnset("bulbasaur")))
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POKELLMON_STATIC = ROOT / "repos" / "PokeLLMon" / "src" / "data" / "static"


def _acc_to_text(v) -> str:
    if v is True:
        return "true"
    if v is None:
        return ""
    return str(v)


def build(gen: int, out_path: Path) -> None:
    dex_path = POKELLMON_STATIC / "pokedex" / f"gen{gen}pokedex.json"
    moves_path = POKELLMON_STATIC / "moves" / f"gen{gen}moves.json"
    learn_path = POKELLMON_STATIC / "learnset.json"

    for p in (dex_path, moves_path, learn_path):
        if not p.is_file():
            raise FileNotFoundError(f"Missing data file: {p}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()

    dex = json.loads(dex_path.read_text(encoding="utf-8"))
    moves_json = json.loads(moves_path.read_text(encoding="utf-8"))
    learn_root = json.loads(learn_path.read_text(encoding="utf-8"))

    con = sqlite3.connect(out_path)
    cur = con.cursor()
    cur.executescript(
        """
        PRAGMA journal_mode = WAL;
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE species (
            id TEXT PRIMARY KEY,
            num INTEGER NOT NULL,
            name TEXT NOT NULL,
            type1 TEXT NOT NULL,
            type2 TEXT,
            hp INTEGER, atk INTEGER, def INTEGER, spa INTEGER, spd INTEGER, spe INTEGER,
            ability_1 TEXT, ability_2 TEXT, ability_hidden TEXT
        );
        CREATE TABLE moves (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            move_type TEXT,
            category TEXT,
            base_power INTEGER,
            accuracy TEXT,
            pp INTEGER,
            move_num INTEGER
        );
        CREATE TABLE species_moves (
            species_id TEXT NOT NULL,
            move_id TEXT NOT NULL,
            sources_json TEXT NOT NULL,
            PRIMARY KEY (species_id, move_id),
            FOREIGN KEY (species_id) REFERENCES species(id),
            FOREIGN KEY (move_id) REFERENCES moves(id)
        );
        CREATE INDEX idx_species_moves_species ON species_moves(species_id);
        CREATE INDEX idx_species_num ON species(num);
        """
    )
    cur.execute("INSERT INTO meta VALUES ('gen', ?)", (str(gen),))

    # moves
    move_rows = []
    for mid, m in moves_json.items():
        move_rows.append(
            (
                mid,
                m.get("name", mid),
                m.get("type") or "",
                m.get("category") or "",
                int(m.get("basePower") or 0),
                _acc_to_text(m.get("accuracy")),
                int(m.get("pp") or 0),
                int(m.get("num") or -1),
            )
        )
    cur.executemany(
        "INSERT INTO moves VALUES (?,?,?,?,?,?,?,?)",
        move_rows,
    )

    # species
    sp_rows = []
    dex_ids = set(dex.keys())
    for sid, s in dex.items():
        bs = s.get("baseStats") or {}
        ab = s.get("abilities") or {}
        types = s.get("types") or []
        t1 = types[0] if len(types) > 0 else ""
        t2 = types[1] if len(types) > 1 else ""
        sp_rows.append(
            (
                sid,
                int(s.get("num") or 0),
                s.get("name") or sid,
                t1,
                t2,
                int(bs.get("hp") or 0),
                int(bs.get("atk") or 0),
                int(bs.get("def") or 0),
                int(bs.get("spa") or 0),
                int(bs.get("spd") or 0),
                int(bs.get("spe") or 0),
                ab.get("0") or "",
                ab.get("1") or "",
                ab.get("H") or "",
            )
        )
    cur.executemany(
        "INSERT INTO species VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        sp_rows,
    )

    # learnsets: only species present in this gen's dex
    sm_rows = []
    missing_moves: set[str] = set()
    for sid in dex_ids:
        block = learn_root.get(sid)
        if not block or "learnset" not in block:
            continue
        for move_id, sources in block["learnset"].items():
            sm_rows.append((sid, move_id, json.dumps(sources, ensure_ascii=False)))
            if move_id not in moves_json:
                missing_moves.add(move_id)

    # placeholder rows for moves referenced only in learnsets (e.g. transfer-only)
    for mid in sorted(missing_moves):
        cur.execute(
            "INSERT OR IGNORE INTO moves VALUES (?,?,?,?,?,?,?,?)",
            (mid, mid.replace("-", " ").title(), "", "", 0, "", 0, -1),
        )

    cur.executemany(
        "INSERT INTO species_moves VALUES (?,?,?)",
        sm_rows,
    )
    con.commit()
    con.close()
    print(f"Wrote {out_path}  species={len(sp_rows)}  moves={len(move_rows)}  learnset_edges={len(sm_rows)}  extra_move_stubs={len(missing_moves)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gen", type=int, default=8, help="Generation for pokedex + moves files")
    ap.add_argument(
        "--out",
        type=Path,
        default=ROOT / "data" / "pokemon_meta.sqlite",
        help="Output SQLite path",
    )
    args = ap.parse_args()
    try:
        build(args.gen, args.out.resolve())
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
