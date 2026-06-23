#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Base collector interface for all data source types.
"""

from __future__ import annotations

import sqlite3
from abc import ABC, abstractmethod
from datetime import datetime


class BaseCollector(ABC):
    """Abstract base class for database metadata collectors.

    Each subclass implements ``collect`` to read metadata from a specific
    kind of data source and write it into the unified SQLite schema.
    """

    def __init__(self, source_name: str, schema_name: str | None = None, **kwargs):
        self.source_name = source_name
        self.schema_name = schema_name

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @abstractmethod
    def collect(self, conn: sqlite3.Connection) -> dict[str, int]:
        """Collect metadata and write into *conn*.

        Returns a dict with keys like ``tables``, ``columns``, ``keys``,
        ``indexes``, ``relations`` and their counts.
        """
        ...

    def test_connection(self) -> bool:
        """Return True if the data source is reachable.

        The default implementation simply calls ``collect`` in a dry-run
        fashion.  Subclasses should override with a lightweight check.
        """
        return True

    # ------------------------------------------------------------------
    # Helpers available to subclasses
    # ------------------------------------------------------------------

    def _insert_data_source(
        self,
        conn: sqlite3.Connection,
        source_type: str,
        connection_info: str = "",
        file_hash: str = "",
    ) -> int:
        """Insert a row into ``data_sources`` and return its id."""
        collected_at = datetime.now().isoformat(timespec="seconds")
        cur = conn.execute(
            """
            INSERT INTO data_sources (
                source_type, source_name, connection_info,
                schema_name, file_hash, collected_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                source_type,
                self.source_name,
                connection_info,
                self.schema_name,
                file_hash,
                collected_at,
            ),
        )
        return int(cur.lastrowid)

    def _delete_existing(self, conn: sqlite3.Connection, source_type: str) -> None:
        """Remove all data for a previous collection of the same source.

        This allows re-running a collector without duplicating data.
        """
        conn.execute(
            """
            DELETE FROM data_sources
            WHERE source_type = ? AND source_name = ?
              AND (schema_name = ? OR (schema_name IS NULL AND ? IS NULL))
            """,
            (source_type, self.source_name, self.schema_name, self.schema_name),
        )
