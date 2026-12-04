"""Canonical repository paths. Everything is relative to the repository root."""

from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    env = os.environ.get("AXIOM_ROOT")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists() and (parent / "CLAUDE.md").exists():
            return parent
    return Path.cwd().resolve()


def data_dir() -> Path:
    return Path(os.environ.get("AXIOM_DATA_DIR", repo_root() / "data")).resolve()


def raw_dir() -> Path:
    return data_dir() / "raw"


def normalized_dir() -> Path:
    return data_dir() / "normalized"


def artifacts_dir() -> Path:
    return Path(os.environ.get("AXIOM_ARTIFACTS_DIR", repo_root() / "artifacts")).resolve()


def research_dir() -> Path:
    return repo_root() / "research"
