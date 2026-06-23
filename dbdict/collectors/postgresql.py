#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PostgreSQL metadata collector.

Reads information_schema and pg_catalog to extract table, column, key,
index, and foreign key metadata from a PostgreSQL database.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from dbdict.collectors.base import BaseCollector
from dbdict.schema import rebuild_search_index


class PostgreSQLCollector(BaseCollector):
    """Collect metadata from a PostgreSQL database."""

    def __init__(
        self,
        source_name: str,
        host: str = "localhost",
        port: int = 5432,
        database: str = "",
        user: str = "postgres",
        password: str = "",
        schema_name: str | None = None,
        **kwargs,
    ):
        # Default schema_name to "public" for PostgreSQL
        super().__init__(source_name=source_name, schema_name=schema_name or "public")
        self.host = host
        self.port = port
        self.database = database
        self.user = user
        self.password = password

    def _connect(self):
        """Lazily import psycopg2 and create a connection."""
        try:
            import psycopg2
        except ImportError:
            raise SystemExit(
                "PostgreSQL 采集器需要 psycopg2 库。请安装：pip install psycopg2-binary"
            )
        return psycopg2.connect(
            host=self.host,
            port=self.port,
            dbname=self.database,
            user=self.user,
            password=self.password,
        )

    def test_connection(self) -> bool:
        try:
            conn = self._connect()
            conn.close()
            return True
        except Exception:
            return False

    def collect(self, conn: sqlite3.Connection) -> dict[str, int]:
        pg = self._connect()
        try:
            self._delete_existing(conn, "postgresql")

            connection_info = f"{self.host}:{self.port}/{self.database}"
            source_id = self._insert_data_source(
                conn,
                source_type="postgresql",
                connection_info=connection_info,
            )

            schema = self.schema_name or "public"

            table_count = 0
            column_count = 0
            key_count = 0
            index_count = 0
            relation_count = 0

            # --- Tables ---
            tables = self._fetch_tables(pg, schema)
            table_name_to_id: dict[str, int] = {}
            table_oid_to_id: dict[int, int] = {}
            for tbl in tables:
                cur = conn.execute(
                    """
                    INSERT INTO tables (source_id, source_object_id, schema_name, table_code, table_name, comment)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_id,
                        f"{schema}.{tbl['table_name']}",
                        schema,
                        tbl["table_name"],
                        tbl["comment"] or "",
                        tbl["comment"] or "",
                    ),
                )
                tid = int(cur.lastrowid)
                table_name_to_id[tbl["table_name"]] = tid
                table_oid_to_id[tbl["oid"]] = tid
                table_count += 1

            # --- Columns ---
            column_key_to_id: dict[tuple[str, str], int] = {}
            columns = self._fetch_columns(pg, schema)
            for col in columns:
                tbl_id = table_name_to_id.get(col["table_name"])
                if tbl_id is None:
                    continue
                cur = conn.execute(
                    """
                    INSERT INTO columns (
                        table_id, source_object_id, ordinal, column_code, column_name,
                        data_type, length, precision, nullable, default_value, comment
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tbl_id,
                        f"{schema}.{col['table_name']}.{col['column_name']}",
                        col["ordinal_position"],
                        col["column_name"],
                        col["comment"] or "",
                        col["data_type"],
                        col["character_maximum_length"],
                        col["numeric_precision"],
                        1 if col["is_nullable"] == "YES" else 0,
                        col["column_default"],
                        col["comment"] or "",
                    ),
                )
                column_key_to_id[(col["table_name"], col["column_name"])] = int(cur.lastrowid)
                column_count += 1

            # --- Keys (PRIMARY + UNIQUE) ---
            keys = self._fetch_keys(pg, schema)
            constraint_name_to_id: dict[str, int] = {}
            for key_row in keys:
                tbl_id = table_name_to_id.get(key_row["table_name"])
                if tbl_id is None:
                    continue
                is_pk = 1 if key_row["constraint_type"] == "PRIMARY KEY" else 0
                cur = conn.execute(
                    """
                    INSERT INTO table_keys (table_id, source_object_id, key_code, key_name, constraint_name, is_primary_key)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tbl_id,
                        key_row["constraint_name"],
                        key_row["constraint_name"],
                        key_row["constraint_name"],
                        key_row["constraint_name"],
                        is_pk,
                    ),
                )
                k_id = int(cur.lastrowid)
                constraint_name_to_id[key_row["constraint_name"]] = k_id
                key_count += 1

            # --- Key columns ---
            key_cols = self._fetch_key_columns(pg, schema)
            for kc in key_cols:
                k_id = constraint_name_to_id.get(kc["constraint_name"])
                c_id = column_key_to_id.get((kc["table_name"], kc["column_name"]))
                if k_id is not None and c_id is not None:
                    conn.execute(
                        "INSERT OR IGNORE INTO key_columns (key_id, column_id, ordinal) VALUES (?, ?, ?)",
                        (k_id, c_id, kc["ordinal_position"]),
                    )
                    # Mark PK columns
                    if kc.get("is_primary"):
                        conn.execute("UPDATE columns SET is_primary_key = 1 WHERE id = ?", (c_id,))

            # --- Indexes ---
            indexes = self._fetch_indexes(pg, schema)
            index_name_to_id: dict[tuple[str, str], int] = {}  # (table, index) -> id
            for idx in indexes:
                tbl_id = table_oid_to_id.get(idx["table_oid"])
                if tbl_id is None:
                    continue
                # Skip auto-generated PK indexes
                if idx.get("is_pk"):
                    continue
                cur = conn.execute(
                    """
                    INSERT INTO indexes (table_id, source_object_id, index_code, index_name, is_unique, is_clustered, comment)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tbl_id,
                        f"{schema}.{idx['index_name']}",
                        idx["index_name"],
                        idx["index_name"],
                        1 if idx["is_unique"] else 0,
                        0,
                        "",
                    ),
                )
                idx_id = int(cur.lastrowid)
                index_name_to_id[(idx["table_name"], idx["index_name"])] = idx_id
                index_count += 1

            # --- Index columns ---
            idx_cols = self._fetch_index_columns(pg, schema)
            for ic in idx_cols:
                i_id = index_name_to_id.get((ic["table_name"], ic["index_name"]))
                c_id = column_key_to_id.get((ic["table_name"], ic["column_name"]))
                if i_id is not None and c_id is not None:
                    conn.execute(
                        "INSERT OR IGNORE INTO index_columns (index_id, column_id, ordinal) VALUES (?, ?, ?)",
                        (i_id, c_id, ic["ordinal"]),
                    )

            # --- Relations (Foreign Keys) ---
            relations = self._fetch_relations(pg, schema)
            for rel in relations:
                parent_tbl_id = table_name_to_id.get(rel["parent_table"])
                child_tbl_id = table_name_to_id.get(rel["child_table"])
                parent_col_id = column_key_to_id.get((rel["parent_table"], rel["parent_column"]))
                child_col_id = column_key_to_id.get((rel["child_table"], rel["child_column"]))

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
                        rel["constraint_name"],
                        rel["constraint_name"],
                        rel["constraint_name"],
                        parent_tbl_id,
                        parent_col_id,
                        child_tbl_id,
                        child_col_id,
                        rel["parent_table"] or "",
                        rel["parent_column"] or "",
                        rel["child_table"],
                        rel["child_column"],
                    ),
                )
                if child_col_id is not None:
                    conn.execute("UPDATE columns SET is_foreign_key = 1 WHERE id = ?", (child_col_id,))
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
            pg.close()

    # ------------------------------------------------------------------
    # SQL queries
    # ------------------------------------------------------------------

    def _fetch_tables(self, pg, schema: str) -> list[dict[str, Any]]:
        with pg.cursor() as cur:
            cur.execute(
                """
                SELECT c.oid, c.relname AS table_name,
                       obj_description(c.oid) AS comment
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = %s
                  AND c.relkind = 'r'
                ORDER BY c.relname
                """,
                (schema,),
            )
            cols = [desc[0] for desc in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def _fetch_columns(self, pg, schema: str) -> list[dict[str, Any]]:
        with pg.cursor() as cur:
            cur.execute(
                """
                SELECT
                    c.table_name,
                    c.column_name,
                    c.ordinal_position,
                    c.data_type,
                    c.udt_name,
                    c.is_nullable,
                    c.column_default,
                    c.character_maximum_length,
                    c.numeric_precision,
                    col_description(
                        (SELECT oid FROM pg_class WHERE relname = c.table_name
                         AND relnamespace = (SELECT oid FROM pg_namespace WHERE nspname = %s)),
                        c.ordinal_position
                    ) AS comment
                FROM information_schema.columns c
                WHERE c.table_schema = %s
                ORDER BY c.table_name, c.ordinal_position
                """,
                (schema, schema),
            )
            cols = [desc[0] for desc in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def _fetch_keys(self, pg, schema: str) -> list[dict[str, Any]]:
        with pg.cursor() as cur:
            cur.execute(
                """
                SELECT tc.constraint_name, tc.table_name, tc.constraint_type
                FROM information_schema.table_constraints tc
                WHERE tc.table_schema = %s
                  AND tc.constraint_type IN ('PRIMARY KEY', 'UNIQUE')
                ORDER BY tc.table_name, tc.constraint_type
                """,
                (schema,),
            )
            cols = [desc[0] for desc in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def _fetch_key_columns(self, pg, schema: str) -> list[dict[str, Any]]:
        with pg.cursor() as cur:
            cur.execute(
                """
                SELECT
                    kcu.constraint_name,
                    kcu.table_name,
                    kcu.column_name,
                    kcu.ordinal_position,
                    tc.constraint_type
                FROM information_schema.key_column_usage kcu
                JOIN information_schema.table_constraints tc
                    ON tc.constraint_name = kcu.constraint_name
                    AND tc.table_schema = kcu.table_schema
                WHERE kcu.table_schema = %s
                ORDER BY kcu.table_name, kcu.constraint_name, kcu.ordinal_position
                """,
                (schema,),
            )
            cols = [desc[0] for desc in cur.description]
            rows = [dict(zip(cols, row)) for row in cur.fetchall()]
            for row in rows:
                row["is_primary"] = row.get("constraint_type") == "PRIMARY KEY"
            return rows

    def _fetch_indexes(self, pg, schema: str) -> list[dict[str, Any]]:
        with pg.cursor() as cur:
            cur.execute(
                """
                SELECT
                    ic.relname AS index_name,
                    t.oid AS table_oid,
                    t.relname AS table_name,
                    i.indisunique AS is_unique,
                    i.indisprimary AS is_pk
                FROM pg_index i
                JOIN pg_class t ON t.oid = i.indrelid
                JOIN pg_namespace n ON n.oid = t.relnamespace
                JOIN pg_class ic ON ic.oid = i.indexrelid
                WHERE n.nspname = %s
                ORDER BY t.relname, ic.relname
                """,
                (schema,),
            )
            cols = [desc[0] for desc in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def _fetch_index_columns(self, pg, schema: str) -> list[dict[str, Any]]:
        with pg.cursor() as cur:
            cur.execute(
                """
                SELECT
                    t.relname AS table_name,
                    ic.relname AS index_name,
                    a.attname AS column_name,
                    array_position(i.indkey, a.attnum) AS ordinal
                FROM pg_index i
                JOIN pg_class t ON t.oid = i.indrelid
                JOIN pg_class ic ON ic.oid = i.indexrelid
                JOIN pg_namespace n ON n.oid = t.relnamespace
                JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(i.indkey)
                WHERE n.nspname = %s
                  AND NOT i.indisprimary
                ORDER BY t.relname, ic.relname, ordinal
                """,
                (schema,),
            )
            cols = [desc[0] for desc in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def _fetch_relations(self, pg, schema: str) -> list[dict[str, Any]]:
        with pg.cursor() as cur:
            cur.execute(
                """
                SELECT
                    tc.constraint_name,
                    kcu.table_name AS child_table,
                    kcu.column_name AS child_column,
                    ccu.table_name AS parent_table,
                    ccu.column_name AS parent_column
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                    ON tc.constraint_name = kcu.constraint_name
                    AND tc.table_schema = kcu.table_schema
                JOIN information_schema.constraint_column_usage ccu
                    ON ccu.constraint_name = tc.constraint_name
                    AND ccu.table_schema = tc.table_schema
                WHERE tc.table_schema = %s
                  AND tc.constraint_type = 'FOREIGN KEY'
                ORDER BY tc.constraint_name
                """,
                (schema,),
            )
            cols = [desc[0] for desc in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
