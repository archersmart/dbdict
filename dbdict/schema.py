#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unified SQLite schema for the data dictionary.

All collectors write to the same schema so that the query layer
remains data-source agnostic.
"""

from __future__ import annotations

import sqlite3


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS data_sources (
    id              INTEGER PRIMARY KEY,
    source_type     TEXT NOT NULL,
    source_name     TEXT NOT NULL,
    connection_info TEXT,
    schema_name     TEXT,
    file_hash       TEXT,
    collected_at    TEXT NOT NULL,
    UNIQUE(source_type, source_name, schema_name)
);

CREATE TABLE IF NOT EXISTS tables (
    id               INTEGER PRIMARY KEY,
    source_id        INTEGER NOT NULL REFERENCES data_sources(id) ON DELETE CASCADE,
    source_object_id TEXT,
    schema_name      TEXT,
    table_code       TEXT NOT NULL,
    table_name       TEXT,
    comment          TEXT,
    UNIQUE(source_id, table_code)
);

CREATE TABLE IF NOT EXISTS columns (
    id               INTEGER PRIMARY KEY,
    table_id         INTEGER NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
    source_object_id TEXT,
    ordinal          INTEGER NOT NULL,
    column_code      TEXT NOT NULL,
    column_name      TEXT,
    data_type        TEXT,
    length           INTEGER,
    precision        INTEGER,
    nullable         INTEGER NOT NULL DEFAULT 1,
    default_value    TEXT,
    comment          TEXT,
    is_primary_key   INTEGER NOT NULL DEFAULT 0,
    is_foreign_key   INTEGER NOT NULL DEFAULT 0,
    UNIQUE(table_id, column_code)
);

CREATE TABLE IF NOT EXISTS table_keys (
    id               INTEGER PRIMARY KEY,
    table_id         INTEGER NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
    source_object_id TEXT,
    key_code         TEXT,
    key_name         TEXT,
    constraint_name  TEXT,
    is_primary_key   INTEGER NOT NULL DEFAULT 0,
    UNIQUE(table_id, key_code)
);

CREATE TABLE IF NOT EXISTS key_columns (
    key_id   INTEGER NOT NULL REFERENCES table_keys(id) ON DELETE CASCADE,
    column_id INTEGER NOT NULL REFERENCES columns(id) ON DELETE CASCADE,
    ordinal  INTEGER NOT NULL,
    PRIMARY KEY(key_id, column_id, ordinal)
);

CREATE TABLE IF NOT EXISTS indexes (
    id               INTEGER PRIMARY KEY,
    table_id         INTEGER NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
    source_object_id TEXT,
    index_code       TEXT,
    index_name       TEXT,
    is_unique        INTEGER NOT NULL DEFAULT 0,
    is_clustered     INTEGER NOT NULL DEFAULT 0,
    comment          TEXT,
    UNIQUE(table_id, index_code)
);

CREATE TABLE IF NOT EXISTS index_columns (
    index_id  INTEGER NOT NULL REFERENCES indexes(id) ON DELETE CASCADE,
    column_id INTEGER NOT NULL REFERENCES columns(id) ON DELETE CASCADE,
    ordinal   INTEGER NOT NULL,
    PRIMARY KEY(index_id, column_id, ordinal)
);

CREATE TABLE IF NOT EXISTS relations (
    id                INTEGER PRIMARY KEY,
    source_id         INTEGER NOT NULL REFERENCES data_sources(id) ON DELETE CASCADE,
    source_object_id  TEXT,
    relation_code     TEXT,
    relation_name     TEXT,
    comment           TEXT,
    parent_table_id   INTEGER REFERENCES tables(id) ON DELETE CASCADE,
    parent_column_id  INTEGER REFERENCES columns(id) ON DELETE CASCADE,
    child_table_id    INTEGER REFERENCES tables(id) ON DELETE CASCADE,
    child_column_id   INTEGER REFERENCES columns(id) ON DELETE CASCADE,
    parent_table_code TEXT,
    parent_column_code TEXT,
    child_table_code  TEXT,
    child_column_code TEXT
);

CREATE TABLE IF NOT EXISTS search_index (
    id           INTEGER PRIMARY KEY,
    object_type  TEXT NOT NULL,
    source_name  TEXT,
    schema_name  TEXT,
    table_code   TEXT,
    table_name   TEXT,
    column_code  TEXT,
    column_name  TEXT,
    data_type    TEXT,
    comment      TEXT
);
"""

INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_tables_code ON tables(table_code COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_tables_name ON tables(table_name);
CREATE INDEX IF NOT EXISTS idx_columns_code ON columns(column_code COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_columns_name ON columns(column_name);
CREATE INDEX IF NOT EXISTS idx_columns_table_id ON columns(table_id);
CREATE INDEX IF NOT EXISTS idx_rel_parent_table ON relations(parent_table_id);
CREATE INDEX IF NOT EXISTS idx_rel_child_table ON relations(child_table_id);
CREATE INDEX IF NOT EXISTS idx_search_type ON search_index(object_type);
CREATE INDEX IF NOT EXISTS idx_search_table_code ON search_index(table_code COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_search_column_code ON search_index(column_code COLLATE NOCASE);
"""

SEARCH_INDEX_TABLE_SQL = """
INSERT INTO search_index (object_type, source_name, schema_name, table_code, table_name, comment)
SELECT 'table', ds.source_name, t.schema_name, t.table_code, t.table_name, t.comment
FROM tables t
JOIN data_sources ds ON ds.id = t.source_id
WHERE t.source_id = ?;

INSERT INTO search_index (object_type, source_name, schema_name, table_code, table_name,
                          column_code, column_name, data_type, comment)
SELECT 'column', ds.source_name, t.schema_name, t.table_code, t.table_name,
       c.column_code, c.column_name, c.data_type, c.comment
FROM columns c
JOIN tables t ON t.id = c.table_id
JOIN data_sources ds ON ds.id = t.source_id
WHERE t.source_id = ?;
"""


def init_db(conn: sqlite3.Connection) -> None:
    """Create all tables and indexes if they do not already exist."""
    conn.executescript(SCHEMA_SQL)
    conn.executescript(INDEX_SQL)


def rebuild_search_index(conn: sqlite3.Connection, source_id: int) -> None:
    """Rebuild the search_index rows for a given source_id."""
    conn.execute("DELETE FROM search_index WHERE source_name IN (SELECT source_name FROM data_sources WHERE id = ?)", (source_id,))
    conn.executescript(
        SEARCH_INDEX_TABLE_SQL.replace(";", f";-- source_id={source_id}")
    )
    # Execute parameterized versions
    conn.execute(
        """
        DELETE FROM search_index
        WHERE source_name = (SELECT source_name FROM data_sources WHERE id = ?)
        """,
        (source_id,),
    )
    conn.execute(
        """
        INSERT INTO search_index (object_type, source_name, schema_name, table_code, table_name, comment)
        SELECT 'table', ds.source_name, t.schema_name, t.table_code, t.table_name, t.comment
        FROM tables t
        JOIN data_sources ds ON ds.id = t.source_id
        WHERE t.source_id = ?
        """,
        (source_id,),
    )
    conn.execute(
        """
        INSERT INTO search_index (object_type, source_name, schema_name, table_code, table_name,
                                  column_code, column_name, data_type, comment)
        SELECT 'column', ds.source_name, t.schema_name, t.table_code, t.table_name,
               c.column_code, c.column_name, c.data_type, c.comment
        FROM columns c
        JOIN tables t ON t.id = c.table_id
        JOIN data_sources ds ON ds.id = t.source_id
        WHERE t.source_id = ?
        """,
        (source_id,),
    )
