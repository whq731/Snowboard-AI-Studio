"""读取配置（configs/presets.json）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .paths import DEFAULT_CONFIG


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    p = Path(path) if path else DEFAULT_CONFIG
    if not p.exists():
        raise ConfigError(f"配置文件不存在：{p}")
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件 JSON 损坏：{p}（{exc}）") from exc
    if not isinstance(cfg, dict) or "presets" not in cfg:
        raise ConfigError(f"配置文件缺少 presets：{p}")
    return cfg


def get_preset(cfg: dict[str, Any], name: str) -> dict[str, Any]:
    presets = cfg.get("presets") or {}
    if name not in presets:
        raise ConfigError(
            f"未知 preset：{name!r}（可选：{', '.join(sorted(presets))}）"
        )
    preset = dict(presets[name])
    canvas = preset.get("canvas") or {}
    for key in ("width", "height", "fps"):
        if key not in canvas:
            raise ConfigError(f"preset {name} 的 canvas 缺少 {key}")
    for key in ("target_duration_s", "max_clip_s", "max_clips"):
        if key not in preset:
            raise ConfigError(f"preset {name} 缺少 {key}")
    return preset
