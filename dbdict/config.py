#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Configuration loader for dbdict.

Reads ``dbdict.yaml`` and expands ``${ENV_VAR}`` references in values.
If no config file exists, returns an empty config — the CLI falls back
to pure command-line arguments (fully backward compatible).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any


# Pattern: ${VAR} or ${VAR:-default}
_ENV_RE = re.compile(r"\$\{([^}]+)\}")


def _expand_env(value: Any) -> Any:
    """Expand ``${ENV_VAR}`` and ``${ENV_VAR:-default}`` in string values."""
    if not isinstance(value, str):
        return value

    def _replace(m: re.Match) -> str:
        expr = m.group(1)
        if ":-" in expr:
            var, default = expr.split(":-", 1)
            return os.environ.get(var.strip(), default)
        return os.environ.get(expr.strip(), "")

    return _ENV_RE.sub(_replace, value)


def _walk_expand(obj: Any) -> Any:
    """Recursively walk a structure and expand env vars in all strings."""
    if isinstance(obj, str):
        return _expand_env(obj)
    if isinstance(obj, dict):
        return {k: _walk_expand(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_walk_expand(item) for item in obj]
    return obj


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load and parse a dbdict YAML config file.

    Returns an empty dict if the file does not exist or PyYAML is not
    installed (graceful degradation to CLI-only mode).
    """
    if path is None:
        return {}

    config_path = Path(path)
    if not config_path.exists():
        return {}

    try:
        import yaml
    except ImportError:
        raise SystemExit(
            f"配置文件 {config_path} 需要 PyYAML 库。请安装：pip install pyyaml"
        )

    with config_path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    if not raw:
        return {}

    return _walk_expand(raw)


def get_source(config: dict[str, Any], name: str) -> dict[str, Any] | None:
    """Find a source by name in the config. Returns None if not found."""
    for source in config.get("sources", []):
        if source.get("name") == name:
            return source
    return None


def list_source_names(config: dict[str, Any]) -> list[str]:
    """Return a list of all source names in the config."""
    return [s.get("name", "") for s in config.get("sources", [])]


def get_database_path(config: dict[str, Any]) -> str:
    """Return the configured database path, or the default."""
    return config.get("database", "data_dictionary.db")


def get_ai_config(config: dict[str, Any]) -> dict[str, Any]:
    """Return the AI config section (may be empty)."""
    return config.get("ai", {})
