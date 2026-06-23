#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PowerDesigner .pdm file collector.

Parses PDM XML files and writes table/column/key/index/relation metadata
into the unified SQLite data dictionary.
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Iterable
from xml.etree import ElementTree as ET

from dbdict.collectors.base import BaseCollector
from dbdict.schema import rebuild_search_index


# ---------------------------------------------------------------------------
# PDM XML namespace helpers
# ---------------------------------------------------------------------------

NS = {"a": "attribute", "c": "collection", "o": "object"}


def q(prefix: str, name: str) -> str:
    return f"{{{NS[prefix]}}}{name}"


def attr_text(element: ET.Element | None, name: str, default: str = "") -> str:
    if element is None:
        return default
    child = element.find(q("a", name))
    if child is None or child.text is None:
        return default
    return child.text.strip()


def bool_attr(element: ET.Element | None, name: str) -> int:
    value = attr_text(element, name)
    return 1 if value in {"1", "true", "True", "Y", "y"} else 0


def int_or_none(value: str) -> int | None:
    if value == "":
        return None
    try:
        return int(value)
    except ValueError:
        return None


def collection(element: ET.Element, name: str) -> ET.Element | None:
    return element.find(q("c", name))


def direct_objects(element: ET.Element, collection_name: str, object_name: str) -> list[ET.Element]:
    coll = collection(element, collection_name)
    if coll is None:
        return []
    tag = q("o", object_name)
    return [child for child in coll if child.tag == tag and "Id" in child.attrib]


def first_ref(element: ET.Element | None, object_name: str) -> str | None:
    if element is None:
        return None
    child = element.find(q("o", object_name))
    if child is None:
        return None
    return child.attrib.get("Ref")


def first_ref_any(element: ET.Element | None, object_names: Iterable[str]) -> str | None:
    if element is None:
        return None
    for object_name in object_names:
        ref = first_ref(element, object_name)
        if ref:
            return ref
    return None


def refs_from_collection(element: ET.Element, collection_name: str, object_name: str) -> list[str]:
    coll = collection(element, collection_name)
    if coll is None:
        return []
    tag = q("o", object_name)
    return [child.attrib["Ref"] for child in coll if child.tag == tag and "Ref" in child.attrib]


def file_sha1(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# PDM-specific helpers
# ---------------------------------------------------------------------------

def package_path(element: ET.Element, parent_map: dict[ET.Element, ET.Element]) -> str:
    names: list[str] = []
    parent = parent_map.get(element)
    while parent is not None:
        if parent.tag == q("o", "Package"):
            name = attr_text(parent, "Code") or attr_text(parent, "Name")
            if name:
                names.append(name)
        parent = parent_map.get(parent)
    names.reverse()
    return "/".join(names)


def model_info(root: ET.Element) -> tuple[str, str]:
    model = root.find(f".//{q('o', 'Model')}")
    return attr_text(model, "Code"), attr_text(model, "Name")


def resolve_join_columns(
    object1_ref: str | None,
    object2_ref: str | None,
    parent_table_ref: str | None,
    child_table_ref: str | None,
    column_to_table_ref: dict[str, str],
) -> tuple[str | None, str | None]:
    parent_col_ref: str | None = None
    child_col_ref: str | None = None

    for col_ref in (object1_ref, object2_ref):
        table_ref = column_to_table_ref.get(col_ref or "")
        if table_ref and table_ref == parent_table_ref:
            parent_col_ref = col_ref
        elif table_ref and table_ref == child_table_ref:
            child_col_ref = col_ref

    if parent_col_ref is None:
        parent_col_ref = object1_ref
    if child_col_ref is None:
        child_col_ref = object2_ref

    return parent_col_ref, child_col_ref


# ---------------------------------------------------------------------------
# PdmCollector
# ---------------------------------------------------------------------------

class PdmCollector(BaseCollector):
    """Collect metadata from PowerDesigner ``.pdm`` XML files."""

    def __init__(
        self,
        source_name: str,
        source: str | Path = ".",
        pattern: str = "*.pdm",
        schema_name: str | None = None,
        **kwargs,
    ):
        super().__init__(source_name=source_name, schema_name=schema_name)
        self.source = Path(source)
        self.pattern = pattern

    def test_connection(self) -> bool:
        pdm_files = self._find_pdm_files()
        return len(pdm_files) > 0

    def collect(self, conn: sqlite3.Connection) -> dict[str, int]:
        pdm_files = self._find_pdm_files()
        if not pdm_files:
            raise SystemExit(f"没有找到 .pdm 文件：{self.source}")

        self._delete_existing(conn, "pdm")

        total: dict[str, int] = {"files": 0, "tables": 0, "columns": 0, "keys": 0, "indexes": 0, "relations": 0}

        for path in pdm_files:
            stats = self._parse_pdm(conn, path)
            conn.commit()
            total["files"] += 1
            for key, value in stats.items():
                total[key] += value

        conn.execute("VACUUM")
        return total

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _find_pdm_files(self) -> list[Path]:
        if self.source.is_file():
            return [self.source] if self.source.suffix.lower() == ".pdm" else []
        return sorted(self.source.rglob(self.pattern), key=lambda p: str(p).lower())

    def _parse_pdm(self, conn: sqlite3.Connection, path: Path) -> dict[str, int]:
        tree = ET.parse(path)
        root = tree.getroot()
        parent_map = {child: parent for parent in root.iter() for child in parent}
        model_code, model_name = model_info(root)

        source_id = self._insert_data_source(
            conn,
            source_type="pdm",
            connection_info=str(path.resolve()),
            file_hash=file_sha1(path),
        )

        # --- Shortcut resolution ---
        shortcut_to_target_object_id: dict[str, str] = {}
        shortcut_to_code: dict[str, str] = {}
        for shortcut in root.iter(q("o", "Shortcut")):
            shortcut_ref = shortcut.attrib.get("Id")
            if not shortcut_ref:
                continue
            shortcut_to_target_object_id[shortcut_ref] = attr_text(shortcut, "TargetID")
            shortcut_to_code[shortcut_ref] = attr_text(shortcut, "Code")

        # --- First pass: tables + columns ---
        table_ref_to_id: dict[str, int] = {}
        table_ref_to_code: dict[str, str] = {}
        table_object_to_ref: dict[str, str] = {}
        column_ref_to_id: dict[str, int] = {}
        column_ref_to_code: dict[str, str] = {}
        column_object_to_ref: dict[str, str] = {}
        column_to_table_ref: dict[str, str] = {}

        table_count = 0
        column_count = 0
        key_count = 0
        index_count = 0
        relation_count = 0

        table_tag = q("o", "Table")
        for table in root.iter(table_tag):
            table_ref = table.attrib.get("Id")
            if not table_ref:
                continue

            table_code = attr_text(table, "Code")
            table_name = attr_text(table, "Name")
            table_comment = attr_text(table, "Comment")
            object_id = attr_text(table, "ObjectID")
            pkg_path = package_path(table, parent_map)

            cur = conn.execute(
                """
                INSERT INTO tables (source_id, source_object_id, schema_name, table_code, table_name, comment)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (source_id, table_ref, pkg_path, table_code, table_name, table_comment),
            )
            table_id = int(cur.lastrowid)
            table_ref_to_id[table_ref] = table_id
            table_ref_to_code[table_ref] = table_code
            if object_id:
                table_object_to_ref[object_id] = table_ref
            table_count += 1

            for ordinal, column in enumerate(direct_objects(table, "Columns", "Column"), start=1):
                column_ref = column.attrib["Id"]
                mandatory = bool_attr(column, "Mandatory")
                column_code = attr_text(column, "Code")
                col_object_id = attr_text(column, "ObjectID")
                cur = conn.execute(
                    """
                    INSERT INTO columns (
                        table_id, source_object_id, ordinal, column_code, column_name,
                        data_type, length, precision, nullable, default_value, comment
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        table_id,
                        column_ref,
                        ordinal,
                        column_code,
                        attr_text(column, "Name"),
                        attr_text(column, "DataType"),
                        int_or_none(attr_text(column, "Length")),
                        int_or_none(attr_text(column, "Precision")),
                        0 if mandatory else 1,
                        attr_text(column, "DefaultValue"),
                        attr_text(column, "Comment"),
                    ),
                )
                column_id = int(cur.lastrowid)
                column_ref_to_id[column_ref] = column_id
                column_ref_to_code[column_ref] = column_code
                column_to_table_ref[column_ref] = table_ref
                if col_object_id:
                    column_object_to_ref[col_object_id] = column_ref
                column_count += 1

            # --- Keys ---
            primary_key_refs = set(refs_from_collection(table, "PrimaryKey", "Key"))
            for key in direct_objects(table, "Keys", "Key"):
                key_ref = key.attrib["Id"]
                is_primary = 1 if key_ref in primary_key_refs else 0
                cur = conn.execute(
                    """
                    INSERT INTO table_keys (table_id, source_object_id, key_code, key_name, constraint_name, is_primary_key)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        table_id,
                        key_ref,
                        attr_text(key, "Code"),
                        attr_text(key, "Name"),
                        attr_text(key, "ConstraintName"),
                        is_primary,
                    ),
                )
                key_id = int(cur.lastrowid)
                key_count += 1
                for ordinal, col_ref in enumerate(refs_from_collection(key, "Key.Columns", "Column"), start=1):
                    col_id = column_ref_to_id.get(col_ref)
                    if col_id is None:
                        continue
                    conn.execute(
                        "INSERT INTO key_columns (key_id, column_id, ordinal) VALUES (?, ?, ?)",
                        (key_id, col_id, ordinal),
                    )
                    if is_primary:
                        conn.execute("UPDATE columns SET is_primary_key = 1 WHERE id = ?", (col_id,))

            # --- Indexes ---
            for index in direct_objects(table, "Indexes", "Index"):
                index_ref = index.attrib["Id"]
                cur = conn.execute(
                    """
                    INSERT INTO indexes (table_id, source_object_id, index_code, index_name, is_unique, is_clustered, comment)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        table_id,
                        index_ref,
                        attr_text(index, "Code"),
                        attr_text(index, "Name"),
                        bool_attr(index, "Unique"),
                        bool_attr(index, "Cluster"),
                        attr_text(index, "Comment"),
                    ),
                )
                idx_id = int(cur.lastrowid)
                index_count += 1
                for ordinal, index_column in enumerate(direct_objects(index, "IndexColumns", "IndexColumn"), start=1):
                    col_ref = first_ref_any(collection(index_column, "Column"), ("Column", "Shortcut"))
                    if col_ref in shortcut_to_target_object_id:
                        col_ref = column_object_to_ref.get(shortcut_to_target_object_id[col_ref], col_ref)
                    col_id = column_ref_to_id.get(col_ref or "")
                    if col_id is None:
                        continue
                    conn.execute(
                        "INSERT INTO index_columns (index_id, column_id, ordinal) VALUES (?, ?, ?)",
                        (idx_id, col_id, ordinal),
                    )

        # --- Relations ---
        def normalize_table_ref(ref: str | None) -> str | None:
            if ref in table_ref_to_id:
                return ref
            target = shortcut_to_target_object_id.get(ref or "")
            return table_object_to_ref.get(target or "", ref)

        def normalize_column_ref(ref: str | None) -> str | None:
            if ref in column_ref_to_id:
                return ref
            target = shortcut_to_target_object_id.get(ref or "")
            return column_object_to_ref.get(target or "", ref)

        def table_code_for(ref: str | None) -> str:
            return table_ref_to_code.get(ref or "") or shortcut_to_code.get(ref or "") or ""

        def column_code_for(ref: str | None) -> str:
            return column_ref_to_code.get(ref or "") or shortcut_to_code.get(ref or "") or ""

        reference_tag = q("o", "Reference")
        for reference in root.iter(reference_tag):
            relation_ref = reference.attrib.get("Id")
            if not relation_ref:
                continue

            parent_table_ref = normalize_table_ref(
                first_ref_any(collection(reference, "ParentTable"), ("Table", "Shortcut"))
            )
            child_table_ref = normalize_table_ref(
                first_ref_any(collection(reference, "ChildTable"), ("Table", "Shortcut"))
            )
            parent_table_id = table_ref_to_id.get(parent_table_ref or "")
            child_table_id = table_ref_to_id.get(child_table_ref or "")
            relation_code = attr_text(reference, "Code")
            relation_name = attr_text(reference, "Name")
            relation_comment = attr_text(reference, "Comment")
            joins = direct_objects(reference, "Joins", "ReferenceJoin")

            if not joins:
                conn.execute(
                    """
                    INSERT INTO relations (
                        source_id, source_object_id, relation_code, relation_name, comment,
                        parent_table_id, child_table_id, parent_table_code, child_table_code
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_id,
                        relation_ref,
                        relation_code,
                        relation_name,
                        relation_comment,
                        parent_table_id,
                        child_table_id,
                        table_code_for(parent_table_ref),
                        table_code_for(child_table_ref),
                    ),
                )
                relation_count += 1
                continue

            for join in joins:
                object1_ref = normalize_column_ref(first_ref_any(collection(join, "Object1"), ("Column", "Shortcut")))
                object2_ref = normalize_column_ref(first_ref_any(collection(join, "Object2"), ("Column", "Shortcut")))
                parent_col_ref, child_col_ref = resolve_join_columns(
                    object1_ref, object2_ref, parent_table_ref, child_table_ref, column_to_table_ref,
                )
                parent_column_id = column_ref_to_id.get(parent_col_ref or "")
                child_column_id = column_ref_to_id.get(child_col_ref or "")
                conn.execute(
                    """
                    INSERT INTO relations (
                        source_id, source_object_id, relation_code, relation_name, comment,
                        parent_table_id, parent_column_id, child_table_id, child_column_id,
                        parent_table_code, parent_column_code, child_table_code, child_column_code
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_id,
                        relation_ref,
                        relation_code,
                        relation_name,
                        relation_comment,
                        parent_table_id,
                        parent_column_id,
                        child_table_id,
                        child_column_id,
                        table_code_for(parent_table_ref),
                        column_code_for(parent_col_ref),
                        table_code_for(child_table_ref),
                        column_code_for(child_col_ref),
                    ),
                )
                if child_column_id is not None:
                    conn.execute("UPDATE columns SET is_foreign_key = 1 WHERE id = ?", (child_column_id,))
                relation_count += 1

        # --- Rebuild search index ---
        rebuild_search_index(conn, source_id)

        return {
            "tables": table_count,
            "columns": column_count,
            "keys": key_count,
            "indexes": index_count,
            "relations": relation_count,
        }
