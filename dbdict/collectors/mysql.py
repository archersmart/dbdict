#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MySQL metadata collector.

Reads INFORMATION_SCHEMA views to extract table, column, key, index,
and foreign key metadata from a MySQL database.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from dbdict.collectors.base import BaseCollector
from dbdict.schema import rebuild_search_index


class MySQLCollector(BaseCollector):
    """Collect metadata from a MySQL database via INFORMATION_SCHEMA."""

    def __init__(
        self,
        source_name: str,
        host: str = "localhost",
        port: int = 3306,
        database: str = "",
        user: str = "root",
        password: str = "",
        schema_name: str | None = None,
        **kwargs,
    ):
        super().__init__(source_name=source_name, schema_name=schema_name)
        self.host = host
        self.port = port
        self.database = database
        self.user = user
        self.password = password

    def _connect(self):
        """Lazily import pymysql and create a connection."""
        try:
            import pymysql
        except ImportError:
            raise SystemExit(
                "MySQL 采集器需要 pymysql 库。请安装：pip install pymysql"
            )
        return pymysql.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=self.database or None,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
        )

    def test_connection(self) -> bool:
        try:
            conn = self._connect()
            conn.close()
            return True
        except Exception:
            return False

    def collect(self, conn: sqlite3.Connection) -> dict[str, int]:
        mysql = self._connect()
        try:
            self._delete_existing(conn, "mysql")

            connection_info = f"{self.host}:{self.port}/{self.database}"
            source_id = self._insert_data_source(
                conn,
                source_type="mysql",
                connection_info=connection_info,
            )

            # Determine which schemas to collect
            schemas = self._get_schemas(mysql)

            table_count = 0
            column_count = 0
            key_count = 0
            index_count = 0
            relation_count = 0

            for schema in schemas:
                # --- Tables ---
                tables = self._fetch_tables(mysql, schema)
                table_id_map: dict[str, int] = {}  # TABLE_NAME -> SQLite id
                for tbl in tables:
                    cur = conn.execute(
                        """
                        INSERT INTO tables (source_id, source_object_id, schema_name, table_code, table_name, comment)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            source_id,
                            f"{schema}.{tbl['TABLE_NAME']}",
                            schema,
                            tbl["TABLE_NAME"],
                            tbl["TABLE_COMMENT"] or "",
                            tbl["TABLE_COMMENT"] or "",
                        ),
                    )
                    table_id_map[tbl["TABLE_NAME"]] = int(cur.lastrowid)
                    table_count += 1

                # --- Columns ---
                column_id_map: dict[tuple[str, str], int] = {}  # (table, column) -> SQLite id
                columns = self._fetch_columns(mysql, schema)
                for col in columns:
                    tbl_id = table_id_map.get(col["TABLE_NAME"])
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
                            f"{schema}.{col['TABLE_NAME']}.{col['COLUMN_NAME']}",
                            col["ORDINAL_POSITION"],
                            col["COLUMN_NAME"],
                            col["COLUMN_COMMENT"] or "",
                            col["COLUMN_TYPE"].split("(")[0] if col["COLUMN_TYPE"] else col["DATA_TYPE"],
                            self._extract_length(col),
                            self._extract_precision(col),
                            1 if col["IS_NULLABLE"] == "YES" else 0,
                            col["COLUMN_DEFAULT"],
                            col["COLUMN_COMMENT"] or "",
                        ),
                    )
                    column_id_map[(col["TABLE_NAME"], col["COLUMN_NAME"])] = int(cur.lastrowid)
                    column_count += 1

                # --- Keys (PRIMARY + UNIQUE constraints) ---
                keys = self._fetch_keys(mysql, schema)
                key_id_map: dict[str, int] = {}  # constraint_name -> SQLite id
                for key_row in keys:
                    tbl_id = table_id_map.get(key_row["TABLE_NAME"])
                    if tbl_id is None:
                        continue
                    is_pk = 1 if key_row["CONSTRAINT_TYPE"] == "PRIMARY KEY" else 0
                    cur = conn.execute(
                        """
                        INSERT INTO table_keys (table_id, source_object_id, key_code, key_name, constraint_name, is_primary_key)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            tbl_id,
                            key_row["CONSTRAINT_NAME"],
                            key_row["CONSTRAINT_NAME"],
                            key_row["CONSTRAINT_NAME"],
                            key_row["CONSTRAINT_NAME"],
                            is_pk,
                        ),
                    )
                    key_id = int(cur.lastrowid)
                    key_id_map[key_row["CONSTRAINT_NAME"]] = key_id
                    key_count += 1

                    # Mark PK columns
                    if is_pk:
                        for col_name in key_row.get("_pk_columns", []):
                            col_id = column_id_map.get((key_row["TABLE_NAME"], col_name))
                            if col_id is not None:
                                conn.execute("UPDATE columns SET is_primary_key = 1 WHERE id = ?", (col_id,))

                # --- Key columns ---
                key_columns = self._fetch_key_columns(mysql, schema)
                for kc in key_columns:
                    k_id = key_id_map.get(kc["CONSTRAINT_NAME"])
                    c_id = column_id_map.get((kc["TABLE_NAME"], kc["COLUMN_NAME"]))
                    if k_id is not None and c_id is not None:
                        conn.execute(
                            "INSERT OR IGNORE INTO key_columns (key_id, column_id, ordinal) VALUES (?, ?, ?)",
                            (k_id, c_id, kc["ORDINAL_POSITION"]),
                        )

                # --- Indexes ---
                indexes = self._fetch_indexes(mysql, schema)
                index_id_map: dict[tuple[str, str], int] = {}  # (table, index_name) -> SQLite id
                for idx in indexes:
                    tbl_id = table_id_map.get(idx["TABLE_NAME"])
                    if tbl_id is None:
                        continue
                    # Skip auto-generated PK indexes (already captured in table_keys)
                    if idx["INDEX_NAME"] == "PRIMARY":
                        continue
                    cur = conn.execute(
                        """
                        INSERT INTO indexes (table_id, source_object_id, index_code, index_name, is_unique, is_clustered, comment)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            tbl_id,
                            f"{schema}.{idx['TABLE_NAME']}.{idx['INDEX_NAME']}",
                            idx["INDEX_NAME"],
                            idx["INDEX_NAME"],
                            1 if idx["NON_UNIQUE"] == 0 else 0,
                            0,
                            "",
                        ),
                    )
                    idx_id = int(cur.lastrowid)
                    index_id_map[(idx["TABLE_NAME"], idx["INDEX_NAME"])] = idx_id
                    index_count += 1

                # --- Index columns ---
                idx_columns = self._fetch_index_columns(mysql, schema)
                for ic in idx_columns:
                    i_id = index_id_map.get((ic["TABLE_NAME"], ic["INDEX_NAME"]))
                    c_id = column_id_map.get((ic["TABLE_NAME"], ic["COLUMN_NAME"]))
                    if i_id is not None and c_id is not None:
                        conn.execute(
                            "INSERT OR IGNORE INTO index_columns (index_id, column_id, ordinal) VALUES (?, ?, ?)",
                            (i_id, c_id, ic["SEQ_IN_INDEX"]),
                        )

                # --- Relations (Foreign Keys) ---
                relations = self._fetch_relations(mysql, schema)
                for rel in relations:
                    parent_tbl_id = table_id_map.get(rel["REFERENCED_TABLE_NAME"])
                    child_tbl_id = table_id_map.get(rel["TABLE_NAME"])
                    parent_col_id = column_id_map.get((rel["REFERENCED_TABLE_NAME"], rel["REFERENCED_COLUMN_NAME"]))
                    child_col_id = column_id_map.get((rel["TABLE_NAME"], rel["COLUMN_NAME"]))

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
                            rel["CONSTRAINT_NAME"],
                            rel["CONSTRAINT_NAME"],
                            rel["CONSTRAINT_NAME"],
                            parent_tbl_id,
                            parent_col_id,
                            child_tbl_id,
                            child_col_id,
                            rel["REFERENCED_TABLE_NAME"] or "",
                            rel["REFERENCED_COLUMN_NAME"] or "",
                            rel["TABLE_NAME"],
                            rel["COLUMN_NAME"],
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
            mysql.close()

    # ------------------------------------------------------------------
    # SQL queries
    # ------------------------------------------------------------------

    def _get_schemas(self, mysql) -> list[str]:
        """Return the list of schemas to collect."""
        if self.database:
            return [self.database]
        with mysql.cursor() as cur:
            cur.execute("SHOW DATABASES")
            # Filter out system databases
            skip = {"information_schema", "mysql", "performance_schema", "sys"}
            return [row["Database"] for row in cur.fetchall() if row["Database"] not in skip]

    def _fetch_tables(self, mysql, schema: str) -> list[dict[str, Any]]:
        with mysql.cursor() as cur:
            cur.execute(
                """
                SELECT TABLE_NAME, TABLE_COMMENT
                FROM INFORMATION_SCHEMA.TABLES
                WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'
                ORDER BY TABLE_NAME
                """,
                (schema,),
            )
            return cur.fetchall()

    def _fetch_columns(self, mysql, schema: str) -> list[dict[str, Any]]:
        with mysql.cursor() as cur:
            cur.execute(
                """
                SELECT TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION,
                       COLUMN_TYPE, DATA_TYPE, IS_NULLABLE, COLUMN_DEFAULT,
                       COLUMN_COMMENT, NUMERIC_PRECISION, CHARACTER_MAXIMUM_LENGTH
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = %s
                ORDER BY TABLE_NAME, ORDINAL_POSITION
                """,
                (schema,),
            )
            return cur.fetchall()

    def _fetch_keys(self, mysql, schema: str) -> list[dict[str, Any]]:
        """Fetch PRIMARY KEY and UNIQUE constraints."""
        with mysql.cursor() as cur:
            cur.execute(
                """
                SELECT CONSTRAINT_NAME, TABLE_NAME, CONSTRAINT_TYPE
                FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
                WHERE TABLE_SCHEMA = %s
                  AND CONSTRAINT_TYPE IN ('PRIMARY KEY', 'UNIQUE')
                ORDER BY TABLE_NAME, CONSTRAINT_TYPE
                """,
                (schema,),
            )
            keys = cur.fetchall()

        # Enrich PK constraints with their column names
        for key_row in keys:
            if key_row["CONSTRAINT_TYPE"] == "PRIMARY KEY":
                with mysql.cursor() as cur:
                    cur.execute(
                        """
                        SELECT COLUMN_NAME
                        FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
                        WHERE TABLE_SCHEMA = %s AND CONSTRAINT_NAME = %s
                        ORDER BY ORDINAL_POSITION
                        """,
                        (schema, key_row["CONSTRAINT_NAME"]),
                    )
                    key_row["_pk_columns"] = [r["COLUMN_NAME"] for r in cur.fetchall()]
            else:
                key_row["_pk_columns"] = []

        return keys

    def _fetch_key_columns(self, mysql, schema: str) -> list[dict[str, Any]]:
        with mysql.cursor() as cur:
            cur.execute(
                """
                SELECT CONSTRAINT_NAME, TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION
                FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
                WHERE TABLE_SCHEMA = %s
                  AND CONSTRAINT_NAME != ''
                ORDER BY TABLE_NAME, CONSTRAINT_NAME, ORDINAL_POSITION
                """,
                (schema,),
            )
            return cur.fetchall()

    def _fetch_indexes(self, mysql, schema: str) -> list[dict[str, Any]]:
        with mysql.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT TABLE_NAME, INDEX_NAME, NON_UNIQUE
                FROM INFORMATION_SCHEMA.STATISTICS
                WHERE TABLE_SCHEMA = %s
                ORDER BY TABLE_NAME, INDEX_NAME
                """,
                (schema,),
            )
            return cur.fetchall()

    def _fetch_index_columns(self, mysql, schema: str) -> list[dict[str, Any]]:
        with mysql.cursor() as cur:
            cur.execute(
                """
                SELECT TABLE_NAME, INDEX_NAME, COLUMN_NAME, SEQ_IN_INDEX
                FROM INFORMATION_SCHEMA.STATISTICS
                WHERE TABLE_SCHEMA = %s
                  AND INDEX_NAME != 'PRIMARY'
                ORDER BY TABLE_NAME, INDEX_NAME, SEQ_IN_INDEX
                """,
                (schema,),
            )
            return cur.fetchall()

    def _fetch_relations(self, mysql, schema: str) -> list[dict[str, Any]]:
        with mysql.cursor() as cur:
            cur.execute(
                """
                SELECT
                    kcu.CONSTRAINT_NAME,
                    kcu.TABLE_NAME,
                    kcu.COLUMN_NAME,
                    kcu.REFERENCED_TABLE_NAME,
                    kcu.REFERENCED_COLUMN_NAME
                FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
                WHERE kcu.TABLE_SCHEMA = %s
                  AND kcu.REFERENCED_TABLE_NAME IS NOT NULL
                ORDER BY kcu.CONSTRAINT_NAME, kcu.ORDINAL_POSITION
                """,
                (schema,),
            )
            return cur.fetchall()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_length(col: dict[str, Any]) -> int | None:
        v = col.get("CHARACTER_MAXIMUM_LENGTH")
        if v is not None:
            return int(v)
        return None

    @staticmethod
    def _extract_precision(col: dict[str, Any]) -> int | None:
        v = col.get("NUMERIC_PRECISION")
        if v is not None:
            return int(v)
        return None
