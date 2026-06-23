#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI-powered natural language query over the data dictionary.

Strategy:
  1. Parse the user's question to extract relevant keywords.
  2. Use the existing query functions to pull matching tables,
     columns, and relations from the SQLite data dictionary.
  3. Build a compact context prompt with the relevant schema info.
  4. Send to an LLM and stream the response.

Supports two backends:
  - OpenAI-compatible API (default: https://api.openai.com/v1)
  - Anthropic API (Claude)

Environment variables:
  DBDICT_AI_PROVIDER   — "openai" (default) or "anthropic"
  DBDICT_AI_API_KEY    — API key
  DBDICT_AI_BASE_URL   — Custom base URL for OpenAI-compatible APIs
  DBDICT_AI_MODEL      — Model name (default: gpt-4o / claude-sonnet-4-6-20250514)
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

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


# ------------------------------------------------------------------
# Context builder — extract relevant schema info for the AI
# ------------------------------------------------------------------

def build_context(conn: sqlite3.Connection, question: str, limit: int = 30) -> str:
    """Build a compact text context from the data dictionary relevant to *question*."""

    parts: list[str] = []

    # 1. Always include overall stats
    stat_rows = stats(conn)
    if stat_rows:
        s = stat_rows[0]
        parts.append(f"## 数据字典概览\n- 数据来源数：{s['sources']}\n- 表数量：{s['tables']}\n- 字段数：{s['columns']}\n- 索引数：{s['indexes']}\n- 关系数：{s['relations']}\n")

    # 2. List data sources
    source_rows = list_sources(conn)
    if source_rows:
        lines = ["## 数据来源"]
        for r in source_rows:
            lines.append(f"- [{r['type']}] {r['name']}" + (f" schema={r['schema']}" if r['schema'] else "") + f" ({r['table_count']}表, {r['column_count']}字段)")
        parts.append("\n".join(lines) + "\n")

    # 3. Keyword search — the core: extract relevant tables/columns
    keyword_results = query_keyword(conn, question, limit)
    if keyword_results:
        lines = ["## 与问题相关的表和字段"]
        current_table = ""
        for r in keyword_results:
            if r["object_type"] == "table":
                lines.append(f"\n### 表 {r['table_code']}（{r['table_name']}）{r['comment'] or ''}")
                current_table = r["table_code"]
            else:
                lines.append(f"  - {r['column_code']} {r['column_name']} {r['data_type'] or ''} {r['comment'] or ''}")
        parts.append("\n".join(lines) + "\n")

    # 4. For each matched table, get full column list
    table_rows = find_tables(conn, question, limit)
    if table_rows:
        table_ids = [int(row["id"]) for row in table_rows[:10]]  # cap at 10 tables
        col_rows = columns_for_tables(conn, table_ids)
        if col_rows:
            lines = ["## 匹配表的完整字段清单"]
            current_table = ""
            for c in col_rows:
                if c["table_code"] != current_table:
                    current_table = c["table_code"]
                    lines.append(f"\n### {current_table}（{c['table_name']}）")
                pk_flag = " PK" if c["pk"] == "PK" else ""
                fk_flag = " FK" if c["fk"] == "FK" else ""
                null_flag = "" if c["nullable"] == "Y" else " NOT NULL"
                lines.append(f"  {c['ordinal']}. {c['column_code']} {c['data_type']}{pk_flag}{fk_flag}{null_flag} — {c['column_name']} {c['comment'] or ''}")
            parts.append("\n".join(lines) + "\n")

    # 5. Relations
    rel_rows = query_relations(conn, question, limit)
    if rel_rows:
        lines = ["## 外键关系"]
        for r in rel_rows:
            lines.append(f"- {r['parent_table_code']}.{r['parent_column_code']} → {r['child_table_code']}.{r['child_column_code']}")
        parts.append("\n".join(lines) + "\n")

    return "\n".join(parts)


def build_system_prompt() -> str:
    return """你是一个数据库专家助手。用户会问关于数据库结构的问题，你会基于提供的数据字典信息来回答。

回答规则：
1. 用中文回答
2. 如果问的是"有哪些表"，列出相关的表名和中文名
3. 如果问的是某个表的结构，列出字段、类型、含义
4. 如果问的是表间关系，描述外键关联
5. 如果信息不足，明确说明并给出你找到的相关线索
6. 适当给出 SQL 查询建议，帮助用户进一步探索"""


def build_user_prompt(question: str, context: str) -> str:
    return f"""以下是从数据字典中检索到的相关信息：

{context}

---

用户问题：{question}

请基于以上数据字典信息回答。"""


# ------------------------------------------------------------------
# AI backends
# ------------------------------------------------------------------

def call_openai(question: str, context: str, model: str, api_key: str, base_url: str | None) -> None:
    """Call an OpenAI-compatible chat API and stream the response."""
    try:
        import httpx
    except ImportError:
        # Fallback to urllib if httpx not available
        _call_openai_urllib(question, context, model, api_key, base_url)
        return

    url = f"{base_url or 'https://api.openai.com/v1'}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": build_system_prompt()},
            {"role": "user", "content": build_user_prompt(question, context)},
        ],
        "stream": True,
        "temperature": 0.3,
    }

    with httpx.stream("POST", url, headers=headers, json=payload, timeout=60.0) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line.startswith("data: "):
                continue
            data = line[6:]
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
                delta = chunk["choices"][0].get("delta", {})
                content = delta.get("content", "")
                if content:
                    print(content, end="", flush=True)
            except (json.JSONDecodeError, KeyError, IndexError):
                continue
    print()  # final newline


def _call_openai_urllib(question: str, context: str, model: str, api_key: str, base_url: str | None) -> None:
    """Non-streaming fallback using urllib (stdlib only)."""
    import urllib.request
    import urllib.error

    url = f"{base_url or 'https://api.openai.com/v1'}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": build_system_prompt()},
            {"role": "user", "content": build_user_prompt(question, context)},
        ],
        "temperature": 0.3,
    }).encode("utf-8")

    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            content = result["choices"][0]["message"]["content"]
            print(content)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"API 请求失败 ({e.code})：{body}", file=sys.stderr)
        raise SystemExit(1)


def call_anthropic(question: str, context: str, model: str, api_key: str) -> None:
    """Call the Anthropic Messages API and stream the response."""
    try:
        import httpx
    except ImportError:
        _call_anthropic_urllib(question, context, model, api_key)
        return

    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": 4096,
        "system": build_system_prompt(),
        "messages": [
            {"role": "user", "content": build_user_prompt(question, context)},
        ],
        "stream": True,
    }

    with httpx.stream("POST", url, headers=headers, json=payload, timeout=60.0) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line.startswith("data: "):
                continue
            data = line[6:]
            try:
                chunk = json.loads(data)
                if chunk["type"] == "content_block_delta":
                    text = chunk["delta"].get("text", "")
                    if text:
                        print(text, end="", flush=True)
            except (json.JSONDecodeError, KeyError, IndexError):
                continue
    print()


def _call_anthropic_urllib(question: str, context: str, model: str, api_key: str) -> None:
    """Non-streaming fallback using urllib."""
    import urllib.request
    import urllib.error

    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    payload = json.dumps({
        "model": model,
        "max_tokens": 4096,
        "system": build_system_prompt(),
        "messages": [
            {"role": "user", "content": build_user_prompt(question, context)},
        ],
    }).encode("utf-8")

    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            for block in result.get("content", []):
                if block["type"] == "text":
                    print(block["text"])
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        print(f"API 请求失败 ({e.code})：{body}", file=sys.stderr)
        raise SystemExit(1)


# ------------------------------------------------------------------
# Public entry point
# ------------------------------------------------------------------

def ask(
    db_path: Path,
    question: str,
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    limit: int = 30,
    context_only: bool = False,
) -> None:
    """Answer a natural language question about the database using AI."""

    conn = connect(db_path)
    try:
        context = build_context(conn, question, limit)
    finally:
        conn.close()

    # If user only wants to see the context (for debugging / manual use)
    if context_only:
        print(context)
        return

    # Resolve provider config
    provider = provider or os.environ.get("DBDICT_AI_PROVIDER", "openai")
    api_key = api_key or os.environ.get("DBDICT_AI_API_KEY", "")
    base_url = base_url or os.environ.get("DBDICT_AI_BASE_URL", None)

    if not api_key:
        raise SystemExit(
            "需要 API Key。请设置环境变量 DBDICT_AI_API_KEY，或使用 --api-key 参数。\n"
            "也可以使用 --context-only 先查看上下文，再手动发送给 AI。"
        )

    if provider == "anthropic":
        model = model or os.environ.get("DBDICT_AI_MODEL", "claude-sonnet-4-6-20250514")
        call_anthropic(question, context, model, api_key)
    else:
        model = model or os.environ.get("DBDICT_AI_MODEL", "gpt-4o")
        call_openai(question, context, model, api_key, base_url)
