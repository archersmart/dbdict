#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dbdict — 通用数据库数据字典工具 CLI

Usage:
    # 从配置文件同步（按名称）
    dbdict collect --config dbdict.yaml --source-name 金蝶ERP

    # 同步配置文件中所有数据源
    dbdict collect --config dbdict.yaml --all

    # 手动指定参数（无需配置文件）
    dbdict collect --type mysql --host x --port 3306 --database mydb --user root --name "业务库" --db dict.db

    # 查询（支持配置文件自动定位数据库）
    dbdict query 物料 --config dbdict.yaml
    dbdict query --table T_BD_MATERIAL --db dict.db

    # AI 问答
    dbdict ask "有哪些和物料相关的表？" --config dbdict.yaml
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Any, Iterable

from dbdict import __version__
from dbdict.ask import ask
from dbdict.collectors import COLLECTOR_MAP
from dbdict.config import get_ai_config, get_database_path, get_source, list_source_names, load_config
from dbdict.display import print_json, print_rows
from dbdict.query import (
    columns_for_tables,
    connect,
    find_tables,
    list_sources,
    query_column,
    query_keyword,
    query_relations,
    stats,
)
from dbdict.schema import init_db


def configure_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")


# ------------------------------------------------------------------
# Helper: resolve config and db path
# ------------------------------------------------------------------

def _load_and_resolve(args: argparse.Namespace) -> tuple[dict[str, Any], str]:
    """Load config file (if provided) and resolve the database path."""
    config = load_config(getattr(args, "config", None))
    db = getattr(args, "db", None)
    if not db or db == "data_dictionary.db":
        db = get_database_path(config)
    return config, db


# ------------------------------------------------------------------
# collect sub-command
# ------------------------------------------------------------------

def build_collect_parser(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser("collect", help="采集数据库元数据到 SQLite 数据字典")

    # Config-based options
    cfg_group = p.add_argument_group("配置文件选项")
    cfg_group.add_argument("--config", default=None, help="配置文件路径（dbdict.yaml）")
    cfg_group.add_argument("--source-name", default=None, help="从配置文件中按名称选择数据源")
    cfg_group.add_argument("--all", action="store_true", help="同步配置文件中的所有数据源")

    # Manual options
    p.add_argument("--type", "-t", choices=list(COLLECTOR_MAP.keys()), help="数据源类型（手动模式）")
    p.add_argument("--name", "-n", default="", help="数据源名称（手动模式，如'金蝶ERP'）")
    p.add_argument("--db", "-d", default=None, help="输出 SQLite 文件")

    # PDM options
    pdm_group = p.add_argument_group("PDM 选项")
    pdm_group.add_argument("--source", "-s", default=".", help="PDM 文件或目录")
    pdm_group.add_argument("--pattern", default="*.pdm", help="目录扫描模式，默认 *.pdm")

    # MySQL / PostgreSQL options
    db_group = p.add_argument_group("数据库连接选项（MySQL / PostgreSQL）")
    db_group.add_argument("--host", default="localhost", help="数据库主机")
    db_group.add_argument("--port", type=int, default=None, help="数据库端口")
    db_group.add_argument("--database", "--db-name", default="", help="数据库名")
    db_group.add_argument("--user", "-u", default="", help="数据库用户")
    db_group.add_argument("--password", "-p", default="", help="数据库密码")
    db_group.add_argument("--schema", default=None, help="Schema 名（PostgreSQL 默认 public）")

    # SQLite options
    sqlite_group = p.add_argument_group("SQLite 选项")
    sqlite_group.add_argument("--sqlite-source", default="", help="SQLite 文件路径")

    p.set_defaults(func=cmd_collect)


def _collect_one(config: dict[str, Any], source_cfg: dict[str, Any], db_path: str) -> dict[str, int]:
    """Run a single collection based on a source config dict."""
    source_type = source_cfg["type"]
    source_name = source_cfg["name"]
    collector_cls = COLLECTOR_MAP[source_type]

    kwargs: dict[str, Any] = {"source_name": source_name}

    if source_type == "pdm":
        kwargs["source"] = source_cfg.get("source", ".")
        kwargs["pattern"] = source_cfg.get("pattern", "*.pdm")
    elif source_type == "mysql":
        kwargs["host"] = source_cfg.get("host", "localhost")
        kwargs["port"] = source_cfg.get("port", 3306)
        kwargs["database"] = source_cfg.get("database", "")
        kwargs["user"] = source_cfg.get("user", "")
        kwargs["password"] = source_cfg.get("password", "")
        kwargs["schema_name"] = source_cfg.get("schema")
    elif source_type == "postgresql":
        kwargs["host"] = source_cfg.get("host", "localhost")
        kwargs["port"] = source_cfg.get("port", 5432)
        kwargs["database"] = source_cfg.get("database", "")
        kwargs["user"] = source_cfg.get("user", "")
        kwargs["password"] = source_cfg.get("password", "")
        kwargs["schema_name"] = source_cfg.get("schema", "public")
    elif source_type == "sqlite":
        kwargs["source"] = source_cfg.get("source", "")

    collector = collector_cls(**kwargs)
    conn = sqlite3.connect(db_path)
    try:
        init_db(conn)
        print(f"开始采集 [{source_type}] {source_name} ...")
        result = collector.collect(conn)
        conn.commit()
        print(f"  完成：", end="")
        parts = []
        label_map = {
            "files": "文件", "tables": "表", "columns": "字段",
            "keys": "键", "indexes": "索引", "relations": "关系",
        }
        for key, value in result.items():
            parts.append(f"{label_map.get(key, key)} {value}")
        print("，".join(parts))
        return result
    finally:
        conn.close()


def cmd_collect(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    db = args.db or get_database_path(config)

    # --- Config-based mode ---
    if args.source_name or args.all:
        if not config.get("sources"):
            raise SystemExit("配置文件中没有定义数据源，请编辑 dbdict.yaml。")

        if args.all:
            total: dict[str, int] = {}
            for source_cfg in config["sources"]:
                try:
                    result = _collect_one(config, source_cfg, db)
                    for k, v in result.items():
                        total[k] = total.get(k, 0) + v
                except Exception as exc:
                    print(f"  失败：{exc}", file=sys.stderr)
            print(f"\n全部完成，数据库：{Path(db).resolve()}")
            return 0

        # Single source by name
        source_cfg = get_source(config, args.source_name)
        if not source_cfg:
            available = list_source_names(config)
            raise SystemExit(
                f"配置文件中未找到数据源 '{args.source_name}'。\n"
                f"可用数据源：{', '.join(available)}"
            )
        _collect_one(config, source_cfg, db)
        print(f"\n数据库：{Path(db).resolve()}")
        return 0

    # --- Manual mode (original behavior) ---
    if not args.type:
        raise SystemExit("请指定 --type（数据源类型），或使用 --config + --source-name 从配置文件读取。")

    collector_cls = COLLECTOR_MAP[args.type]
    kwargs: dict[str, Any] = {"source_name": args.name, "schema_name": args.schema}

    if args.type == "pdm":
        kwargs["source"] = args.source
        kwargs["pattern"] = args.pattern
    elif args.type == "mysql":
        kwargs["host"] = args.host
        kwargs["port"] = args.port or 3306
        kwargs["database"] = args.database
        kwargs["user"] = args.user
        kwargs["password"] = args.password
    elif args.type == "postgresql":
        kwargs["host"] = args.host
        kwargs["port"] = args.port or 5432
        kwargs["database"] = args.database
        kwargs["user"] = args.user
        kwargs["password"] = args.password
    elif args.type == "sqlite":
        kwargs["source"] = args.sqlite_source or args.source

    collector = collector_cls(**kwargs)
    conn = sqlite3.connect(db)
    try:
        init_db(conn)
        print(f"开始采集 [{args.type}] {args.name} ...")
        result = collector.collect(conn)
        conn.commit()
        print()
        print("完成：")
        print(f"  数据库：{Path(db).resolve()}")
        for key, value in result.items():
            label_map = {
                "files": "文件数", "tables": "表数量", "columns": "字段数",
                "keys": "主键/键", "indexes": "索引数", "relations": "关系数",
            }
            print(f"  {label_map.get(key, key)}：{value}")
        return 0
    except SystemExit:
        raise
    except Exception as exc:
        print(f"采集失败：{exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()


# ------------------------------------------------------------------
# query sub-command
# ------------------------------------------------------------------

def build_query_parser(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser("query", help="查询数据字典")
    p.add_argument("keyword", nargs="?", help="关键词：表名、字段名、中文名或注释")
    p.add_argument("--config", default=None, help="配置文件路径（自动定位数据库）")
    p.add_argument("--db", "-d", default=None, help="SQLite 数据库文件")
    p.add_argument("--table", "-t", help="按表查询字段清单")
    p.add_argument("--column", "-c", help="按字段反查所在表")
    p.add_argument("--relations", "-r", help="查询表/字段相关的外键关系")
    p.add_argument("--stats", action="store_true", help="显示索引库统计信息")
    p.add_argument("--sources", action="store_true", help="列出所有数据来源")
    p.add_argument("--limit", "-n", type=int, default=80, help="最大显示行数，默认 80")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=cmd_query)


def cmd_query(args: argparse.Namespace) -> int:
    config, db = _load_and_resolve(args)
    conn = connect(Path(db))
    try:
        if args.stats:
            rows = stats(conn)
            if args.json:
                print_json(rows)
            else:
                print_rows(
                    rows,
                    [("sources", "来源"), ("tables", "表"), ("columns", "字段"), ("indexes", "索引"), ("relations", "关系")],
                    args.limit,
                )
            return 0

        if args.sources:
            rows = list_sources(conn)
            if args.json:
                print_json(rows)
            else:
                print_rows(
                    rows,
                    [
                        ("id", "ID"),
                        ("type", "来源类型"),
                        ("name", "来源"),
                        ("schema", "Schema"),
                        ("connection_info", "连接信息"),
                        ("table_count", "表数"),
                        ("column_count", "字段数"),
                    ],
                    args.limit,
                )
            return 0

        if args.table:
            tables = find_tables(conn, args.table, args.limit)
            if not tables:
                print("没有匹配表。")
                return 1
            table_ids = [int(row["id"]) for row in tables]
            rows = columns_for_tables(conn, table_ids)
            if args.json:
                print_json(rows)
            else:
                print("匹配表：")
                print_rows(
                    tables,
                    [
                        ("source_name", "来源"),
                        ("schema_name", "Schema"),
                        ("table_code", "表名"),
                        ("table_name", "中文名"),
                        ("comment", "注释"),
                    ],
                    args.limit,
                )
                print("\n字段清单：")
                print_rows(
                    rows,
                    [
                        ("source_name", "来源"),
                        ("table_code", "表"),
                        ("ordinal", "序号"),
                        ("column_code", "字段"),
                        ("column_name", "中文名"),
                        ("data_type", "类型"),
                        ("nullable", "空"),
                        ("pk", "PK"),
                        ("fk", "FK"),
                        ("comment", "注释"),
                    ],
                    args.limit,
                )
            return 0

        if args.column:
            rows = query_column(conn, args.column, args.limit)
            if args.json:
                print_json(rows)
            else:
                print_rows(
                    rows,
                    [
                        ("source_name", "来源"),
                        ("schema_name", "Schema"),
                        ("table_code", "表名"),
                        ("table_name", "表中文名"),
                        ("column_code", "字段"),
                        ("column_name", "字段中文名"),
                        ("data_type", "类型"),
                        ("nullable", "空"),
                        ("pk", "PK"),
                        ("fk", "FK"),
                        ("comment", "注释"),
                    ],
                    args.limit,
                )
            return 0

        if args.relations:
            rows = query_relations(conn, args.relations, args.limit)
            if args.json:
                print_json(rows)
            else:
                print_rows(
                    rows,
                    [
                        ("source_name", "来源"),
                        ("relation_code", "关系"),
                        ("parent_table_code", "父表"),
                        ("parent_column_code", "父字段"),
                        ("child_table_code", "子表"),
                        ("child_column_code", "子字段"),
                        ("relation_name", "名称"),
                    ],
                    args.limit,
                )
            return 0

        if not args.keyword:
            raise SystemExit("请提供关键词，或使用 --table / --column / --relations / --stats / --sources。")

        rows = query_keyword(conn, args.keyword, args.limit)
        if args.json:
            print_json(rows)
        else:
            print_rows(
                rows,
                [
                    ("object_type", "类型"),
                    ("source_name", "来源"),
                    ("schema_name", "Schema"),
                    ("table_code", "表名"),
                    ("table_name", "表中文名"),
                    ("column_code", "字段"),
                    ("column_name", "字段中文名"),
                    ("data_type", "类型"),
                    ("comment", "注释/默认值"),
                ],
                args.limit,
            )
        return 0
    finally:
        conn.close()


# ------------------------------------------------------------------
# ask sub-command
# ------------------------------------------------------------------

def build_ask_parser(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser("ask", help="用自然语言提问，AI 基于数据字典回答")
    p.add_argument("question", help="自然语言问题，如'数据库里有哪些和物料相关的表？'")
    p.add_argument("--config", default=None, help="配置文件路径（自动定位数据库 + AI 配置）")
    p.add_argument("--db", "-d", default=None, help="SQLite 数据库文件")
    p.add_argument("--provider", choices=["openai", "anthropic"], default=None, help="AI 提供商")
    p.add_argument("--model", "-m", default=None, help="模型名称")
    p.add_argument("--api-key", default=None, help="API Key")
    p.add_argument("--base-url", default=None, help="OpenAI 兼容 API 自定义 URL")
    p.add_argument("--limit", "-n", type=int, default=30, help="搜索结果上限，默认 30")
    p.add_argument("--context-only", action="store_true", help="仅输出上下文不发 AI")
    p.set_defaults(func=cmd_ask)


def cmd_ask(args: argparse.Namespace) -> int:
    config, db = _load_and_resolve(args)
    ai_cfg = get_ai_config(config)

    # CLI args override config
    provider = args.provider or ai_cfg.get("provider")
    model = args.model or ai_cfg.get("model")
    api_key = args.api_key or ai_cfg.get("api_key")
    base_url = args.base_url or ai_cfg.get("base_url")

    ask(
        db_path=Path(db),
        question=args.question,
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
        limit=args.limit,
        context_only=args.context_only,
    )
    return 0


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------

def main(argv: Iterable[str] | None = None) -> int:
    configure_stdout()
    parser = argparse.ArgumentParser(
        prog="dbdict",
        description="通用数据库数据字典工具 — 采集任意数据库元数据，统一查询",
    )
    parser.add_argument("--version", action="version", version=f"dbdict {__version__}")

    subparsers = parser.add_subparsers(dest="command")
    build_collect_parser(subparsers)
    build_query_parser(subparsers)
    build_ask_parser(subparsers)

    args = parser.parse_args(argv or sys.argv[1:])

    if not args.command:
        parser.print_help()
        return 0

    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
