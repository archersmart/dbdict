#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SQLite metadata collector.

Reads PRAGMA statements to extract table, column, key, index,
and foreign key metadata from a SQLite database file.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from dbdict.collectors.base import BaseCollector
from dbdict.schema import rebuild_search_index


class SQLiteCollector(BaseCollector):
    """Collect metadata from a SQLite database file."""

    def __init__(
        self,
        source_name: str,
        source: str | Path = "",
        schema_name: str | None = None,
        **kwargs,
    ):
        super().__init__(source_name=source_name, schema_name=schema_name)
        self.source = Path(source) if source else Path()

    def test_connection(self) -> bool:
        return self.source.exists() and self.source.is_file()

    def collect(self, conn: sqlite3.Connection) -> dict[str, int]:
        if not self.test_connection():
            raise SystemExit(f"找不到 SQLite 文件：{self.source}")

        self._delete_existing(conn, "sqlite")

        source_id = self._insert_data_source(
            conn,
            source_type="sqlite",
            connection_info=str(self.source.resolve()),
        )

        src = sqlite3.connect(str(self.source))
        src.row_factory = sqlite3.Row
        try:
            table_count = 0
            column_count = 0
            key_count = 0
            index_count = 0
            relation_count = 0

            # Get all user tables
            tables = src.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()

            table_name_to_id: dict[str, int] = {}

            for (table_name,) in tables:
                cur = conn.execute(
                    """
                    INSERT INTO tables (source_id, source_object_id, table_code, table_name, comment)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (source_id, table_name, table_name, table_name, ""),
                )
                tbl_id = int(cur.lastrowid)
                table_name_to_id[table_name] = tbl_id
                table_count += 1

                # --- Columns ---
                col_rows = src.execute(f"PRAGMA table_info('{table_name}')").fetchall()
                # Get PK columns from table_info (pk > 0 means part of PK)
                pk_columns: dict[str, int] = {}
                for row in col_rows:
                    col_pk = row[5]  # pk field
                    if col_pk > 0:
                        pk_columns[row[1]] = col_pk

                for row in col_rows:
                    # table_info: cid, name, type, notnull, default, pk
                    col_name = row[1]
                    col_type = row[2] or ""
                    notnull = row[3]
                    default = row[4]
                    pk = row[5]

                    # Parse type for length/precision
                    data_type, length, precision = _parse_sqlite_type(col_type)

                    cur = conn.execute(
                        """
                        INSERT INTO columns (
                            table_id, source_object_id, ordinal, column_code, column_name,
                            data_type, length, precision, nullable, default_value, comment,
                            is_primary_key
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            tbl_id,
                            f"{table_name}.{col_name}",
                            row[0] + 1,  # cid is 0-based, ordinal is 1-based
                            col_name,
                            col_name,
                            data_type,
                            length,
                            precision,
                            0 if notnull else 1,
                            default,
                            "",
                            1 if pk > 0 else 0,
                        ),
                    )
                    column_count += 1

                # --- Primary Key as table_keys ---
                if pk_columns:
                    pk_name = f"pk_{table_name}"
                    cur = conn.execute(
                        """
                        INSERT INTO table_keys (table_id, source_object_id, key_code, key_name, constraint_name, is_primary_key)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (tbl_id, pk_name, pk_name, pk_name, pk_name, 1),
                    )
                    pk_id = int(cur.lastrowid)
                    key_count += 1

                    # Get column IDs for PK columns
                    for col_name, pk_ordinal in pk_columns.items():
                        col_row = conn.execute(
                            "SELECT id FROM columns WHERE table_id = ? AND column_code = ?",
                            (tbl_id, col_name),
                        ).fetchone()
                        if col_row:
                            conn.execute(
                                "INSERT OR IGNORE INTO key_columns (key_id, column_id, ordinal) VALUES (?, ?, ?)",
                                (pk_id, col_row[0], pk_ordinal),
                            )

                # --- Indexes ---
                idx_rows = src.execute(f"PRAGMA index_list('{table_name}')").fetchall()
                for idx_row in idx_rows:
                    # index_list: seq, name, unique, origin, partial
                    idx_name = idx_row[1]
                    is_unique = idx_row[2]
                    origin = idx_row[3] if len(idx_row) > 3 else ""

                    # Skip auto-indexes (PK and UNIQUE constraints auto-generated)
                    if origin == "c":
                        # It's an auto-index for a constraint; record it
                        is_pk_idx = idx_name.startswith("sqlite_autoindex_")
                        if is_pk_idx:
                            # Skip PK auto-indexes, already handled via table_keys
                            continue

                    cur = conn.execute(
                        """
                        INSERT INTO indexes (table_id, source_object_id, index_code, index_name, is_unique, is_clustered, comment)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (tbl_id, f"{table_name}.{idx_name}", idx_name, idx_name, is_unique, 0, ""),
                    )
                    idx_id = int(cur.lastrowid)
                    index_count += 1

                    # Index columns
                    idx_col_rows = src.execute(f"PRAGMA index_info('{idx_name}')").fetchall()
                    for seq, ic_row in enumerate(idx_col_rows, start=1):
                        # index_info: seqno, cid, name
                        ic_name = ic_row[2]
                        col_row = conn.execute(
                            "SELECT id FROM columns WHERE table_id = ? AND column_code = ?",
                            (tbl_id, ic_name),
                        ).fetchone()
                        if col_row:
                            conn.execute(
                                "INSERT OR IGNORE INTO index_columns (index_id, column_id, ordinal) VALUES (?, ?, ?)",
                                (idx_id, col_row[0], seq),
                            )

                # --- Foreign Keys ---
                fk_rows = src.execute(f"PRAGMA foreign_key_list('{table_name}')").fetchall()
                seen_constraints: set[str] = set()
                for fk_row in fk_rows:
                    # foreign_key_list: id, seq, table, from, to, on_update, on_delete, match
                    fk_id = fk_row[0]
                    parent_table = fk_row[2]
                    child_column = fk_row[3]
                    parent_column = fk_row[4]

                    constraint_name = f"fk_{table_name}_{fk_id}"
                    if constraint_name in seen_constraints:
                        continue
                    seen_constraints.add(constraint_name)

                    parent_tbl_id = table_name_to_id.get(parent_table)
                    child_col_row = conn.execute(
                        "SELECT id FROM columns WHERE table_id = ? AND column_code = ?",
                        (tbl_id, child_column),
                    ).fetchone()
                    parent_col_row = None
                    if parent_tbl_id:
                        parent_col_row = conn.execute(
                            "SELECT id FROM columns WHERE table_id = ? AND column_code = ?",
                            (parent_tbl_id, parent_column),
                        ).fetchone()

                    conn.execute(
                        """
                        INSERT INTO relations (
                            source_id, source_object_id, relation_code, relation_name,
                            parent_table_id, parent_column_id, child_table_id, child_column_id,
                            parent_table_code, parent_column_code, child_table_code, child_column_code
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            source_id,
                            constraint_name,
                            constraint_name,
                            constraint_name,
                            parent_tbl_id,
                            parent_col_row[0] if parent_col_row else None,
                            tbl_id,
                            child_col_row[0] if child_col_row else None,
                            parent_table,
                            parent_column,
                            table_name,
                            child_column,
                        ),
                    )
                    if child_col_row:
                        conn.execute(
                            "UPDATE columns SET is_foreign_key = 1 WHERE id = ?",
                            (child_col_row[0],),
                        )
                    relation_count += 1

            # --- Rebuild search index ---
            rebuild_search_index(conn, source_id)
            conn.commit()

            return {
                "tables": table_count,
                "columns": column_count,
                "keys": key_count,
                "indexes": index_count,
                "relations": relation_count,
            }
        finally:
            src.close()


def _parse_sqlite_type(type_str: str) -> tuple[str, int | None, int | None]:
    """Parse a SQLite type string like VARCHAR(255) or DECIMAL(10,2)."""
    type_str = type_str.strip().upper()
    if "(" not in type_str:
        return type_str, None, None

    base = type_str[: type_str.index("(")]
    inner = type_str[type_str.index("(") + 1 : type_str.rindex(")")]

    length = None
    precision = None
    if "," in inner:
        parts = inner.split(",")
        try:
            length = int(parts[0].strip())
            precision = int(parts[1].strip())
        except ValueError:
            pass
    else:
        try:
            length = int(inner.strip())
        except ValueError:
            pass

    return base, length, precision
