#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Terminal table and JSON display utilities for dbdict.

Handles CJK character width alignment and column clipping.
"""

from __future__ import annotations

import json
import unicodedata
from typing import Sequence

import sqlite3


def display_width(text: object) -> int:
    value = "" if text is None else str(text)
    width = 0
    for char in value:
        width += 2 if unicodedata.east_asian_width(char) in {"F", "W"} else 1
    return width


def clip_display(value: object, max_width: int) -> str:
    text = "" if value is None else str(value)
    width = 0
    output: list[str] = []
    for char in text.replace("\r", " ").replace("\n", " "):
        char_width = 2 if unicodedata.east_asian_width(char) in {"F", "W"} else 1
        if width + char_width > max_width:
            return "".join(output) + "..."
        output.append(char)
        width += char_width
    return "".join(output)


def pad(value: object, width: int) -> str:
    text = "" if value is None else str(value)
    return text + " " * max(width - display_width(text), 0)


# Column max-width presets by Chinese header title
WIDTH_BY_TITLE: dict[str, int] = {
    "来源": 12,
    "来源类型": 10,
    "Schema": 14,
    "文件": 18,
    "包": 24,
    "类型": 10,
    "表": 26,
    "表名": 28,
    "中文名": 34,
    "表中文名": 34,
    "字段": 28,
    "字段中文名": 26,
    "类型": 22,
    "注释": 50,
    "注释/默认值": 50,
    "关系": 28,
    "父表": 28,
    "父字段": 28,
    "子表": 28,
    "子字段": 28,
}

DEFAULT_MAX_WIDTHS = [12, 24, 28, 34, 28, 26, 22, 18, 12, 12, 50]


def print_rows(rows: Sequence[sqlite3.Row], headers: Sequence[tuple[str, str]], limit: int) -> None:
    if not rows:
        print("没有匹配结果。")
        return

    clipped: list[list[str]] = []
    widths = [display_width(title) for _, title in headers]
    max_widths = [
        WIDTH_BY_TITLE.get(headers[index][1], DEFAULT_MAX_WIDTHS[index] if index < len(DEFAULT_MAX_WIDTHS) else 24)
        for index in range(len(headers))
    ]

    for row in rows[:limit]:
        output_row: list[str] = []
        for index, (key, _) in enumerate(headers):
            text = clip_display(row[key], max_widths[index])
            output_row.append(text)
            widths[index] = min(max(widths[index], display_width(text)), max_widths[index] + 3)
        clipped.append(output_row)

    print("  ".join(pad(title, widths[index]) for index, (_, title) in enumerate(headers)))
    print("  ".join("-" * widths[index] for index in range(len(headers))))
    for row in clipped:
        print("  ".join(pad(value, widths[index]) for index, value in enumerate(row)))

    if len(rows) > limit:
        print(f"\n仅显示前 {limit} 条，共 {len(rows)} 条。可用 --limit 调整。")
    else:
        print(f"\n共 {len(rows)} 条。")


def print_json(rows: Sequence[sqlite3.Row]) -> None:
    print(json.dumps([dict(row) for row in rows], ensure_ascii=False, indent=2))
