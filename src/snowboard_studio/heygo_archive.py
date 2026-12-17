"""Heygo 归档数据读取层。

归档目录约定::

    data/heygo/
      index.json                        # 由 `archive index` 生成
      days/2026-12-15.json              # get_day 原始返回（10 个雪日）
      days/2026-12-15/runs/<run_id>.json  # get_run 原始返回（按需归档）

设计要点：
- **只读归档**，不在运行时调用任何网络/MCP 接口，保证确定性与零 Token。
- 归档为 Heygo MCP ``get_day`` / ``get_run`` 的原始返回，仅额外加了 ``archive`` 溯源字段。
- 分段结束时间接口不提供，由 :func:`segment_spans` 推算：
  ``seg[i].end = seg[i+1].start``，最后一段 ``end = run.start + run.duration_s``。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from .models import ArchiveError, SegmentSpan, parse_iso


def default_archive_root() -> Path:
    """默认归档根目录：环境变量 SNOWBOARD_ARCHIVE > 仓库内 data/heygo。"""
    env = os.environ.get("SNOWBOARD_ARCHIVE")
    if env:
        return Path(env)
    candidate = Path(__file__).resolve().parents[2] / "data" / "heygo"
    if candidate.exists():
        return candidate
    return Path("data/heygo")


def day_path(root: Path | str, date: str) -> Path:
    return Path(root) / "days" / f"{date}.json"


def detail_path(root: Path | str, date: str, run_id: str) -> Path:
    return Path(root) / "days" / date / "runs" / f"{run_id}.json"


def _read_json(path: Path) -> dict:
    if not path.exists():
        raise ArchiveError(f"归档文件不存在：{path}")
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        raise ArchiveError(f"归档 JSON 损坏：{path}（{exc}）") from exc
    if not isinstance(data, dict):
        raise ArchiveError(f"归档 JSON 顶层应为对象：{path}")
    return data


def load_day(root: Path | str, date: str) -> dict:
    """读取某一天的 get_day 归档。"""
    data = _read_json(day_path(root, date))
    if "runs" not in data or not isinstance(data["runs"], list):
        raise ArchiveError(f"雪日归档缺少 runs 列表：{date}")
    return data


def list_days(root: Path | str) -> list[str]:
    """列出归档目录内所有雪日（按日期倒序，与 Heygo 一致）。"""
    days_dir = Path(root) / "days"
    if not days_dir.exists():
        return []
    dates = sorted((p.stem for p in days_dir.glob("*.json")), reverse=True)
    return dates


def load_run_detail(
    root: Path | str, date: str, run_id: str
) -> Optional[dict]:
    """读取单趟 get_run 明细；未归档时返回 None。"""
    p = detail_path(root, date, run_id)
    if not p.exists():
        return None
    data = _read_json(p)
    if "segments" not in data or "run" not in data:
        raise ArchiveError(f"run 明细缺少 run/segments：{p}")
    return data


def list_detail_run_ids(root: Path | str, date: str) -> list[str]:
    """列出某天已归档明细的 run_id。"""
    runs_dir = Path(root) / "days" / date / "runs"
    if not runs_dir.exists():
        return []
    return sorted(p.stem for p in runs_dir.glob("*.json"))


def chronological_runs(day: dict) -> list[dict]:
    """按开始时间升序返回当天所有 run（不修改归档内容）。"""
    return sorted(day.get("runs", []), key=lambda r: r.get("start_time", ""))


def run_index_map(day: dict) -> dict[str, int]:
    """run_id -> 1 起的趟序号（按时间升序）。"""
    runs = chronological_runs(day)
    return {r["run_id"]: i for i, r in enumerate(runs, start=1)}


def find_run(day: dict, run_id: str) -> Optional[dict]:
    for r in day.get("runs", []):
        if r.get("run_id") == run_id:
            return r
    return None


def run_at_index(day: dict, index_1based: int) -> dict:
    """取第 N 趟（1 起，按时间升序）。越界抛 ArchiveError。"""
    runs = chronological_runs(day)
    if not 1 <= index_1based <= len(runs):
        raise ArchiveError(f"趟序号越界：{index_1based}（当天共 {len(runs)} 趟）")
    return runs[index_1based - 1]


def find_nearest_run(
    day: dict, target: datetime, tolerance_s: float = 300.0
) -> Optional[tuple[dict, int, float]]:
    """按开拍时间找最接近的一趟。

    返回 ``(run, run_index_1based, diff_seconds)``，差值超过 ``tolerance_s`` 返回 None。
    diff = run.start_time - target（正值表示 Heygo 记的开滑晚于拍摄开始）。
    """
    best: Optional[tuple[dict, int, float]] = None
    runs = chronological_runs(day)
    for idx, run in enumerate(runs, start=1):
        if not run.get("start_time"):
            continue
        diff = (parse_iso(run["start_time"]) - target).total_seconds()
        if best is None or abs(diff) < abs(best[2]):
            best = (run, idx, diff)
    if best is not None and abs(best[2]) <= tolerance_s:
        return best
    return None


def segment_spans(detail: dict) -> list[SegmentSpan]:
    """推算一趟明细里每个分段的起止时间（接口只给 start_time）。"""
    run = detail.get("run") or {}
    run_start = parse_iso(run["start_time"])
    run_end = run_start + timedelta(seconds=float(run.get("duration_s", 0.0)))
    segs = sorted(detail.get("segments", []), key=lambda s: s.get("index", 0))
    spans: list[SegmentSpan] = []
    for i, seg in enumerate(segs):
        start = parse_iso(seg["start_time"])
        if i + 1 < len(segs):
            end = parse_iso(segs[i + 1]["start_time"])
        else:
            end = run_end
        if end <= start:
            # 数据异常时兜底：至少保证区间为正
            end = start + timedelta(seconds=1.0)
        spans.append(SegmentSpan(index=int(seg.get("index", i)), start_time=start, end_time=end))
    return spans


def build_index(root: Path | str) -> dict:
    """扫描归档目录，生成/刷新 index.json，返回索引内容。"""
    root = Path(root)
    days = []
    total_runs = 0
    for date in list_days(root):
        day = load_day(root, date)
        runs = day.get("runs", [])
        total_runs += len(runs)
        best = max((r.get("iq", 0) for r in runs), default=0)
        days.append({
            "date": date,
            "run_count": len(runs),
            "day_best_iq": day.get("day_report", {}).get("day_best_iq", best),
            "detail_runs": len(list_detail_run_ids(root, date)),
        })
    index = {
        "schema_version": 1,
        "source": "Heygo MCP get_day / get_run (archived)",
        "days": days,
        "totals": {"days": len(days), "runs": total_runs},
    }
    path = root / "index.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
    return index


def day_summary(day: dict) -> dict:
    """给 CLI 输出用的紧凑雪日摘要。"""
    runs = day.get("runs", [])
    return {
        "date": day.get("date"),
        "run_count": len(runs),
        "day_best_iq": day.get("day_report", {}).get("day_best_iq"),
        "short_summary": day.get("day_report", {}).get("short_summary"),
    }
