"""Read-only SQLite API for species / moves / learnsets (see build_pokemon_meta_db.py)."""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_DB = ROOT / "data" / "pokemon_meta.sqlite"


@dataclass
class SpeciesRow:
    id: str
    num: int
    name: str
    type1: str
    type2: str
    hp: int
    atk: int
    def_: int
    spa: int
    spd: int
    spe: int
    ability_1: str
    ability_2: str
    ability_hidden: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "num": self.num,
            "name": self.name,
            "types": [t for t in (self.type1, self.type2) if t],
            "baseStats": {
                "hp": self.hp,
                "atk": self.atk,
                "def": self.def_,
                "spa": self.spa,
                "spd": self.spd,
                "spe": self.spe,
            },
            "abilities": {
                "0": self.ability_1 or None,
                "1": self.ability_2 or None,
                "H": self.ability_hidden or None,
            },
        }


class PokemonMetaDB:
    """Thin wrapper around the SQLite file built by build_pokemon_meta_db.py."""

    def __init__(self, path: Optional[Path] = None) -> None:
        p = path or Path(os.environ.get("POKEMON_META_DB", str(_DEFAULT_DB))).expanduser()
        self.path = p.resolve()
        if not self.path.is_file():
            raise FileNotFoundError(
                f"Pokemon meta DB not found: {self.path}\n"
                f"Run: python scripts/build_pokemon_meta_db.py --gen 8"
            )
        self._gen: Optional[str] = None

    def _conn(self) -> sqlite3.Connection:
        con = sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        return con

    def meta_gen(self) -> str:
        if self._gen is None:
            with self._conn() as c:
                row = c.execute("SELECT value FROM meta WHERE key='gen'").fetchone()
                self._gen = row[0] if row else "?"
        return self._gen

    def get_species(self, species_id: str) -> Optional[SpeciesRow]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM species WHERE id = ?", (species_id.lower(),)).fetchone()
            if row is None:
                row = c.execute("SELECT * FROM species WHERE id = ?", (species_id,)).fetchone()
            if row is None:
                return None
            return SpeciesRow(
                id=row["id"],
                num=row["num"],
                name=row["name"],
                type1=row["type1"],
                type2=row["type2"],
                hp=row["hp"],
                atk=row["atk"],
                def_=row["def"],
                spa=row["spa"],
                spd=row["spd"],
                spe=row["spe"],
                ability_1=row["ability_1"],
                ability_2=row["ability_2"],
                ability_hidden=row["ability_hidden"],
            )

    def get_move(self, move_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM moves WHERE id = ?", (move_id.lower(),)).fetchone()
            if row is None:
                return None
            return {
                "id": row["id"],
                "name": row["name"],
                "type": row["move_type"],
                "category": row["category"],
                "basePower": row["base_power"],
                "accuracy": row["accuracy"] or None,
                "pp": row["pp"],
                "num": row["move_num"],
            }

    def learnset(self, species_id: str) -> List[Dict[str, Any]]:
        """All moves the species can learn (per learnset.json), with move details when available."""
        sid = species_id.lower()
        with self._conn() as c:
            rows = c.execute(
                """
                SELECT sm.move_id, sm.sources_json, m.name, m.move_type, m.category,
                       m.base_power, m.accuracy, m.pp
                FROM species_moves sm
                LEFT JOIN moves m ON m.id = sm.move_id
                WHERE sm.species_id = ?
                ORDER BY sm.move_id
                """,
                (sid,),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            sources = json.loads(r["sources_json"])
            out.append(
                {
                    "moveId": r["move_id"],
                    "sources": sources,
                    "name": r["name"] or r["move_id"],
                    "type": r["move_type"] or None,
                    "category": r["category"] or None,
                    "basePower": r["base_power"],
                    "accuracy": r["accuracy"] or None,
                    "pp": r["pp"],
                }
            )
        return out

    def search_species(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        q = f"%{query.strip()}%"
        with self._conn() as c:
            rows = c.execute(
                """
                SELECT id, num, name, type1, type2 FROM species
                WHERE name LIKE ? OR id LIKE ?
                ORDER BY num
                LIMIT ?
                """,
                (q, q, limit),
            ).fetchall()
        return [dict(r) for r in rows]
