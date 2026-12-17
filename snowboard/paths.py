"""仓库默认路径（相对仓库根目录，Windows / macOS 通用）。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIGS_DIR = ROOT / "configs"
DEFAULT_CONFIG = CONFIGS_DIR / "presets.json"
DEFAULT_RAW_ROOT = ROOT / "data" / "raw" / "heygo"
LEGACY_ARCHIVE_ROOT = ROOT / "data" / "heygo"
DEFAULT_DB = ROOT / "data" / "catalog.sqlite"
DEFAULT_MEDIA = ROOT / "media"
DEFAULT_PROJECTS = ROOT / "projects"
DEFAULT_OUTPUT = ROOT / "output"
DEFAULT_LOGS = ROOT / "logs"
