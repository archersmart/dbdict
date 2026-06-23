#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Query logic for the unified data dictionary SQLite database.

All queries operate on the generalized schema (data_sources, tables,
columns, relations, indexes, search_index) and are data-source agnostic.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Sequence


def connect(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise SystemExit(
            f"找不到数据库：{db_path}。请先运行：dbdict collect --type <type> --name <name> --db {db_path}"
        )
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def like(value: str) -> str:
    return f"%{value}%"


# ------------------------------------------------------------------
# Stats
# ------------------------------------------------------------------

def stats(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM data_sources) AS sources,
            (SELECT COUNT(*) FROM tables) AS tables,
            (SELECT COUNT(*) FROM columns) AS columns,
            (SELECT COUNT(*) FROM indexes) AS indexes,
            (SELECT COUNT(*) FROM relations) AS relations
        """
    ).fetchall()


def list_sources(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT
            ds.id,
            ds.source_type AS type,
            ds.source_name AS name,
            ds.schema_name AS schema,
            ds.connection_info,
            ds.collected_at,
            (SELECT COUNT(*) FROM tables t WHERE t.source_id = ds.id) AS table_count,
            (SELECT COUNT(*) FROM columns c JOIN tables t ON t.id = c.table_id WHERE t.source_id = ds.id) AS column_count
        FROM data_sources ds
        ORDER BY ds.id
        """
    ).fetchall()


# ------------------------------------------------------------------
# Keyword search (cross-table + column)
# ------------------------------------------------------------------

def query_keyword(conn: sqlite3.Connection, keyword: str, limit: int) -> list[sqlite3.Row]:
    value = like(keyword)
    return conn.execute(
        """
        SELECT *
        FROM (
            SELECT
                'table' AS object_type,
                ds.source_name,
                t.schema_name,
                t.table_code,
                t.table_name,
                NULL AS column_code,
                NULL AS column_name,
                NULL AS data_type,
                t.comment
            FROM tables t
            JOIN data_sources ds ON ds.id = t.source_id
            WHERE t.table_code LIKE ? COLLATE NOCASE
               OR t.table_name LIKE ?
               OR t.comment LIKE ?

            UNION ALL

            SELECT
                'column' AS object_type,
                ds.source_name,
                t.schema_name,
                t.table_code,
                t.table_name,
                c.column_code,
                c.column_name,
                c.data_type,
                COALESCE(NULLIF(c.comment, ''), c.default_value) AS comment
            FROM columns c
            JOIN tables t ON t.id = c.table_id
            JOIN data_sources ds ON ds.id = t.source_id
            WHERE c.column_code LIKE ? COLLATE NOCASE
               OR c.column_name LIKE ?
               OR c.comment LIKE ?
               OR t.table_code LIKE ? COLLATE NOCASE
               OR t.table_name LIKE ?
               OR t.comment LIKE ?
        )
        ORDER BY
            CASE object_type WHEN 'table' THEN 0 ELSE 1 END,
            table_code,
            column_code
        LIMIT ?
        """,
        (value, value, value, value, value, value, value, value, value, limit),
    ).fetchall()


# ------------------------------------------------------------------
# Table query
# ------------------------------------------------------------------

def find_tables(conn: sqlite3.Connection, keyword: str, limit: int) -> list[sqlite3.Row]:
    exact = conn.execute(
        """
        SELECT ds.source_name, ds.source_type, t.*
        FROM tables t
        JOIN data_sources ds ON ds.id = t.source_id
        WHERE t.table_code = ? COLLATE NOCASE OR t.table_name = ?
        ORDER BY ds.source_name, t.table_code
        LIMIT ?
        """,
        (keyword, keyword, limit),
    ).fetchall()
    if exact:
        return exact

    value = like(keyword)
    return conn.execute(
        """
        SELECT ds.source_name, ds.source_type, t.*
        FROM tables t
        JOIN data_sources ds ON ds.id = t.source_id
        WHERE t.table_code LIKE ? COLLATE NOCASE
           OR t.table_name LIKE ?
           OR t.comment LIKE ?
        ORDER BY ds.source_name, t.table_code
        LIMIT ?
        """,
        (value, value, value, limit),
    ).fetchall()


def columns_for_tables(conn: sqlite3.Connection, table_ids: Sequence[int]) -> list[sqlite3.Row]:
    if not table_ids:
        return []
    placeholders = ",".join("?" for _ in table_ids)
    return conn.execute(
        f"""
        SELECT
            ds.source_name,
            t.table_code,
            t.table_name,
            c.ordinal,
            c.column_code,
            c.column_name,
            c.data_type,
            c.length,
            c.precision,
            CASE c.nullable WHEN 1 THEN 'Y' ELSE 'N' END AS nullable,
            CASE c.is_primary_key WHEN 1 THEN 'PK' ELSE '' END AS pk,
            CASE c.is_foreign_key WHEN 1 THEN 'FK' ELSE '' END AS fk,
            c.default_value,
            c.comment
        FROM columns c
        JOIN tables t ON t.id = c.table_id
        JOIN data_sources ds ON ds.id = t.source_id
        WHERE t.id IN ({placeholders})
        ORDER BY ds.source_name, t.table_code, c.ordinal
        """,
        tuple(table_ids),
    ).fetchall()


# ------------------------------------------------------------------
# Column reverse search
# ------------------------------------------------------------------

def query_column(conn: sqlite3.Connection, keyword: str, limit: int) -> list[sqlite3.Row]:
    exact = conn.execute(
        """
        SELECT
            ds.source_name,
            t.schema_name,
            t.table_code,
            t.table_name,
            c.ordinal,
            c.column_code,
            c.column_name,
            c.data_type,
            CASE c.nullable WHEN 1 THEN 'Y' ELSE 'N' END AS nullable,
            CASE c.is_primary_key WHEN 1 THEN 'PK' ELSE '' END AS pk,
            CASE c.is_foreign_key WHEN 1 THEN 'FK' ELSE '' END AS fk,
            c.default_value,
            c.comment
        FROM columns c
        JOIN tables t ON t.id = c.table_id
        JOIN data_sources ds ON ds.id = t.source_id
        WHERE c.column_code = ? COLLATE NOCASE OR c.column_name = ?
        ORDER BY t.table_code, c.ordinal
        LIMIT ?
        """,
        (keyword, keyword, limit),
    ).fetchall()
    if exact:
        return exact

    value = like(keyword)
    return conn.execute(
        """
        SELECT
            ds.source_name,
            t.schema_name,
            t.table_code,
            t.table_name,
            c.ordinal,
            c.column_code,
            c.column_name,
            c.data_type,
            CASE c.nullable WHEN 1 THEN 'Y' ELSE 'N' END AS nullable,
            CASE c.is_primary_key WHEN 1 THEN 'PK' ELSE '' END AS pk,
            CASE c.is_foreign_key WHEN 1 THEN 'FK' ELSE '' END AS fk,
            c.default_value,
            c.comment
        FROM columns c
        JOIN tables t ON t.id = c.table_id
        JOIN data_sources ds ON ds.id = t.source_id
        WHERE c.column_code LIKE ? COLLATE NOCASE
           OR c.column_name LIKE ?
           OR c.comment LIKE ?
        ORDER BY t.table_code, c.ordinal
        LIMIT ?
        """,
        (value, value, value, limit),
    ).fetchall()


# ------------------------------------------------------------------
# Relations
# ------------------------------------------------------------------

def query_relations(conn: sqlite3.Connection, keyword: str, limit: int) -> list[sqlite3.Row]:
    value = like(keyword)
    return conn.execute(
        """
        SELECT
            ds.source_name,
            r.relation_code,
            r.parent_table_code,
            r.parent_column_code,
            r.child_table_code,
            r.child_column_code,
            r.relation_name
        FROM relations r
        JOIN data_sources ds ON ds.id = r.source_id
        WHERE r.parent_table_code LIKE ? COLLATE NOCASE
           OR r.child_table_code LIKE ? COLLATE NOCASE
           OR r.parent_column_code LIKE ? COLLATE NOCASE
           OR r.child_column_code LIKE ? COLLATE NOCASE
           OR r.relation_code LIKE ? COLLATE NOCASE
           OR r.relation_name LIKE ?
        ORDER BY r.parent_table_code, r.child_table_code
        LIMIT ?
        """,
        (value, value, value, value, value, value, limit),
    ).fetchall()
