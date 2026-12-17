"""Heygo 原始归档读取 + 入库（DESIGN.md §5 / M1）。

原始归档布局（原样 JSON，不裁剪字段）::

    data/raw/heygo/
      2026-12-15/
        day.json               # get_day 原始返回
        runs/<run_id>.json     # get_run 原始返回

历史目录 ``data/heygo/``（旧版布局）可通过 :func:`migrate_legacy_archive` 拷入新布局，
文件内容字节级不变。
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from .errors import ArchiveError
from .timeutil import iso_local, iso_utc, parse_aware


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def list_raw_days(raw_root: str | Path) -> list[str]:
    root = Path(raw_root)
    if not root.exists():
        return []
    return sorted(
        p.name for p in root.iterdir()
        if p.is_dir() and (p / "day.json").exists()
    )


def raw_day_path(raw_root: str | Path, date: str) -> Path:
    return Path(raw_root) / date / "day.json"


def raw_run_path(raw_root: str | Path, date: str, run_id: str) -> Path:
    return Path(raw_root) / date / "runs" / f"{run_id}.json"


def _read_json(path: Path) -> Any:
    if not path.exists():
        raise ArchiveError(f"归档文件不存在：{path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ArchiveError(f"归档 JSON 无法解析：{path}（{exc}）") from exc


def load_raw_day(raw_root: str | Path, date: str) -> dict:
    data = _read_json(raw_day_path(raw_root, date))
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list):
        raise ArchiveError(f"day.json 缺少 runs 数组：{raw_day_path(raw_root, date)}")
    return data


def load_raw_run_detail(raw_root: str | Path, date: str, run_id: str) -> Optional[dict]:
    p = raw_run_path(raw_root, date, run_id)
    if not p.exists():
        return None
    data = _read_json(p)
    if not isinstance(data, dict):
        raise ArchiveError(f"get_run JSON 顶层应为对象：{p}")
    return data


def chronological_runs(day: dict) -> list[dict]:
    """按 start_time 升序返回趟列表（不修改原数据）。"""
    runs = list(day.get("runs") or [])
    for r in runs:
        if not r.get("start_time"):
            raise ArchiveError(f"run 缺少 start_time：{r.get('run_id')!r}")
        try:
            parse_aware(str(r["start_time"]))
        except ValueError as exc:
            raise ArchiveError(
                f"run {r.get('run_id')!r} 的 start_time 无时区或格式错误：{r['start_time']!r}"
            ) from exc
    return sorted(runs, key=lambda r: (parse_aware(str(r["start_time"])), str(r.get("run_id"))))


def infer_segments(run: dict, segments: list[dict]) -> list[dict]:
    """补全每个分段的推算结束时间。

    规则（DESIGN.md §3.1 / §6）：
    - 若分段自带 ``end_time`` → 直接使用，``boundary_source="provided"``；
    - 否则 ``seg[i].end = seg[i+1].start``（``boundary_source="next_segment_start"``）；
    - 末段 ``end = run.start + duration_s``（``boundary_source="run_end_inferred"``）。
    结束时间是候选窗口而非精确边界。
    """
    run_start = parse_aware(str(run["start_time"]))
    run_end = run_start + timedelta(seconds=float(run.get("duration_s") or 0.0))
    ordered = sorted(segments, key=lambda s: int(s.get("index", 0)))
    out: list[dict] = []
    for pos, seg in enumerate(ordered):
        idx = int(seg.get("index", pos))
        if not seg.get("start_time"):
            raise ArchiveError(f"segment {idx} 缺少 start_time")
        start = parse_aware(str(seg["start_time"]))
        if seg.get("end_time"):
            end = parse_aware(str(seg["end_time"]))
            source = "provided"
        elif pos + 1 < len(ordered):
            nxt = ordered[pos + 1]
            if not nxt.get("start_time"):
                raise ArchiveError(f"segment {nxt.get('index')} 缺少 start_time")
            end = parse_aware(str(nxt["start_time"]))
            source = "next_segment_start"
        else:
            end = run_end
            source = "run_end_inferred"
        if end <= start:
            raise ArchiveError(
                f"segment {idx} 推算结束时间不晚于开始时间：{iso_local(start)} → {iso_local(end)}"
            )
        out.append({
            "index": idx,
            "start": start,
            "end": end,
            "boundary_source": source,
            "raw": seg,
        })
    return out


def ingest_day(
    conn,
    raw_root: str | Path,
    date: str,
    *,
    timezone_label: str = "+08:00",
    source: str = "offline-json",
    now_iso: Optional[str] = None,
) -> dict:
    """把一天原始归档写入 SQLite（幂等：重跑会覆盖该日派生行，不动原始文件）。"""
    day_path = raw_day_path(raw_root, date)
    day = load_raw_day(raw_root, date)
    runs = chronological_runs(day)
    fetched_at = (day.get("archive") or {}).get("fetched_at")
    now = now_iso or iso_utc(datetime.now(timezone.utc))

    with conn:
        conn.execute("DELETE FROM run WHERE day_id = ?", (date,))
        conn.execute(
            """INSERT INTO snow_day(date, timezone, source, fetched_at, raw_path, raw_sha256, run_count, report_json)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(date) DO UPDATE SET
                 timezone=excluded.timezone, source=excluded.source, fetched_at=excluded.fetched_at,
                 raw_path=excluded.raw_path, raw_sha256=excluded.raw_sha256,
                 run_count=excluded.run_count, report_json=excluded.report_json""",
            (
                date, timezone_label, source, fetched_at, str(day_path), sha256_file(day_path),
                len(runs), json.dumps(day.get("day_report"), ensure_ascii=False) if day.get("day_report") else None,
            ),
        )
        detail_count = 0
        segment_total = 0
        for idx, run in enumerate(runs, start=1):
            run_id = str(run["run_id"])
            start = parse_aware(str(run["start_time"]))
            duration_s = float(run.get("duration_s") or 0.0)
            detail = load_raw_run_detail(raw_root, date, run_id)
            detail_used = None
            if detail:
                inner = detail.get("run") or run
                if inner.get("run_id") and str(inner["run_id"]) != run_id:
                    raise ArchiveError(f"明细文件 run_id 不匹配：{run_id} vs {inner['run_id']}")
                detail_used = detail
                detail_count += 1
            conn.execute(
                """INSERT INTO run(run_id, day_id, run_index, start_utc, start_local, duration_ms, iq,
                                    score_version, metrics_json, raw_path, has_detail)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run_id, date, idx, iso_utc(start), iso_local(start),
                    int(round(duration_s * 1000)), run.get("iq"), run.get("score_version"),
                    json.dumps(run, ensure_ascii=False),
                    str(raw_run_path(raw_root, date, run_id)) if detail_used else str(day_path),
                    1 if detail_used else 0,
                ),
            )
            if not detail_used:
                continue
            segments = detail_used.get("segments") or []
            if not isinstance(segments, list):
                raise ArchiveError(f"get_run.segments 应为数组：{run_id}")
            for span in infer_segments(run, segments):
                raw = dict(span["raw"])
                diag = raw.pop("diagnosis", None)
                hl = raw.pop("highlight", None)
                conn.execute(
                    """INSERT INTO segment(run_id, idx, start_utc, start_local, end_utc_inferred,
                                           end_local_inferred, boundary_source, metrics_json,
                                           diagnosis_json, highlight_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        run_id, span["index"], iso_utc(span["start"]), iso_local(span["start"]),
                        iso_utc(span["end"]), iso_local(span["end"]), span["boundary_source"],
                        json.dumps(raw, ensure_ascii=False),
                        json.dumps(diag, ensure_ascii=False) if diag is not None else None,
                        json.dumps(hl, ensure_ascii=False) if hl is not None else None,
                    ),
                )
                segment_total += 1
    return {
        "date": date,
        "runs": len(runs),
        "details": detail_count,
        "segments": segment_total,
        "raw_sha256": sha256_file(day_path),
    }


def ingest_all(conn, raw_root: str | Path, *, timezone_label: str = "+08:00") -> list[dict]:
    out = []
    for date in list_raw_days(raw_root):
        out.append(ingest_day(conn, raw_root, date, timezone_label=timezone_label))
    return out


def migrate_legacy_archive(legacy_root: str | Path, raw_root: str | Path) -> list[str]:
    """把旧版 ``data/heygo/days/...`` 归档拷贝到新版 ``data/raw/heygo/YYYY-MM-DD/...``。

    只复制缺失文件，字节不变；返回新创建的文件列表。
    """
    legacy = Path(legacy_root)
    raw = Path(raw_root)
    created: list[str] = []
    days_dir = legacy / "days"
    if not days_dir.exists():
        return created
    for day_file in sorted(days_dir.glob("*.json")):
        date = day_file.stem
        target = raw / date / "day.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copyfile(day_file, target)
            created.append(str(target))
        runs_dir = days_dir / date / "runs"
        if runs_dir.is_dir():
            tdir = raw / date / "runs"
            tdir.mkdir(parents=True, exist_ok=True)
            for rf in sorted(runs_dir.glob("*.json")):
                t = tdir / rf.name
                if not t.exists():
                    shutil.copyfile(rf, t)
                    created.append(str(t))
    return created
