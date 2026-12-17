"""剪辑清单（Edit Manifest）生成与校验。

清单是「数据层」与「渲染层」之间唯一的契约：渲染器只认清单里的
``source`` / ``recording_start`` / ``clip_start_s`` / ``clip_end_s`` / ``clock_offset_s`` /
``telemetry``，不关心 Heygo 原始结构，也不要求把时间写回 MP4 元数据。

清单结构（manifest_version = 1）::

    {
      "manifest_version": 1,
      "project": "Snowboard-AI-Studio",
      "date": "2026-12-15",
      "generated_at": "2026-12-17T09:00:00+08:00",
      "source": {"path": "...", "recording_start": "...+08:00", "clock_offset_s": 0.0},
      "selection": {"mode": "highlights", "min_iq": 100, "min_duration_s": 20.0, "max_clips": 4},
      "clips": [
        {
          "clip_id": "2026-12-15-r07-s02",
          "run_id": "...", "run_index": 7, "segment_index": 2, "level": "segment",
          "source": "...", "recording_start": "...+08:00",
          "clip_start_s": 85.0, "clip_end_s": 119.0, "clock_offset_s": 0.0,
          "duration_s": 34.0,
          "telemetry": {"iq": 117, ...},
          "highlight": {...} | null,
          "diagnosis": {...} | null,
          "reason": "highlights: iq=117 score=..."
        }
      ],
      "warnings": []
    }
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Optional

from . import selector
from .models import ManifestError, iso
from .timeline import map_span_to_clip

MANIFEST_VERSION = 1


def _clip_id(date: str, run_index: int, candidate: selector.Candidate) -> str:
    if candidate.level == "run":
        return f"{date}-r{run_index:02d}-run"
    return f"{date}-r{run_index:02d}-s{candidate.segment_index:02d}"


def build_manifest(
    *,
    date: str,
    run: dict,
    run_index: int,
    detail: Optional[dict],
    source_path: str,
    recording_start: datetime,
    criteria: selector.SelectionCriteria,
    clock_offset_s: float = 0.0,
    source_duration_s: Optional[float] = None,
    generated_at: Optional[datetime] = None,
) -> dict:
    """对一趟滑行选片并生成剪辑清单。

    该函数只负责「一趟 run ↔ 一个视频文件」的映射；多趟拼接请用多个单趟清单
    （或后续在 M2 之上扩展）。
    """
    candidates = selector.candidates_for_run(run, run_index, detail)
    selected = selector.select(candidates, criteria)
    if not selected:
        raise ManifestError(
            "没有满足条件的候选片段：可放宽 min_iq / min_duration_s，"
            "或检查该趟是否归档了 get_run 明细"
        )

    warnings: list[str] = []
    clips: list[dict] = []
    for cand in selected:
        start_s, end_s, clip_warnings = map_span_to_clip(
            cand.start_time,
            cand.end_time,
            recording_start,
            clock_offset_s=clock_offset_s,
            source_duration_s=source_duration_s,
        )
        for w in clip_warnings:
            warnings.append(f"{_clip_id(date, run_index, cand)}: {w}")
        clips.append({
            "clip_id": _clip_id(date, run_index, cand),
            "run_id": cand.run_id,
            "run_index": run_index,
            "segment_index": cand.segment_index,
            "level": cand.level,
            "source": Path(source_path).name,
            "recording_start": iso(recording_start),
            "clip_start_s": start_s,
            "clip_end_s": end_s,
            "clock_offset_s": float(clock_offset_s),
            "duration_s": round(end_s - start_s, 3),
            "start_time": iso(cand.start_time),
            "end_time": iso(cand.end_time),
            "telemetry": cand.telemetry,
            "highlight": cand.highlight,
            "diagnosis": cand.diagnosis,
            "reason": cand.reason,
        })

    return {
        "manifest_version": MANIFEST_VERSION,
        "project": "Snowboard-AI-Studio",
        "date": date,
        "generated_at": iso(generated_at or datetime.now().astimezone()),
        "source": {
            "path": str(source_path),
            "recording_start": iso(recording_start),
            "clock_offset_s": float(clock_offset_s),
            "duration_s": source_duration_s,
        },
        "selection": {
            "mode": criteria.mode,
            "min_iq": criteria.min_iq,
            "min_duration_s": criteria.min_duration_s,
            "max_clips": criteria.max_clips,
            "issue_id": criteria.issue_id,
            "sort": criteria.sort,
        },
        "clips": clips,
        "warnings": warnings,
    }


def validate_manifest(manifest: dict) -> list[str]:
    """返回错误列表；空列表表示清单合法。"""
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["清单顶层必须是 JSON 对象"]
    if manifest.get("manifest_version") != MANIFEST_VERSION:
        errors.append(f"manifest_version 必须为 {MANIFEST_VERSION}")
    if not manifest.get("date"):
        errors.append("缺少 date")
    src = manifest.get("source")
    if not isinstance(src, dict):
        errors.append("缺少 source 对象")
    else:
        if not src.get("path"):
            errors.append("source.path 缺失")
        if not src.get("recording_start"):
            errors.append("source.recording_start 缺失")
    clips = manifest.get("clips")
    if not isinstance(clips, list) or not clips:
        errors.append("clips 必须为非空数组")
        return errors
    for i, clip in enumerate(clips):
        pre = f"clips[{i}]"
        if not isinstance(clip, dict):
            errors.append(f"{pre} 必须是对象")
            continue
        for key in ("clip_id", "source", "recording_start", "clip_start_s", "clip_end_s", "telemetry"):
            if key not in clip:
                errors.append(f"{pre}.{key} 缺失")
        try:
            s = float(clip.get("clip_start_s", 0))
            e = float(clip.get("clip_end_s", 0))
            if s < 0:
                errors.append(f"{pre}.clip_start_s 不能为负")
            if e <= s:
                errors.append(f"{pre}: clip_end_s({e}) 必须大于 clip_start_s({s})")
        except (TypeError, ValueError):
            errors.append(f"{pre}: clip_start_s / clip_end_s 必须为数字")
        if not isinstance(clip.get("telemetry"), dict):
            errors.append(f"{pre}.telemetry 必须为对象")
    return errors


def load_manifest(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        raise ManifestError(f"清单文件不存在：{p}")
    try:
        with p.open("r", encoding="utf-8") as f:
            manifest = json.load(f)
    except json.JSONDecodeError as exc:
        raise ManifestError(f"清单 JSON 损坏：{p}（{exc}）") from exc
    errors = validate_manifest(manifest)
    if errors:
        raise ManifestError("清单校验失败：" + "；".join(errors))
    return manifest


def write_manifest(manifest: dict, path: str | Path) -> Path:
    errors = validate_manifest(manifest)
    if errors:
        raise ManifestError("清单校验失败：" + "；".join(errors))
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return p
