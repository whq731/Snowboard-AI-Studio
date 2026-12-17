"""候选评分与剪辑清单 EDL v1（DESIGN.md §7 / §8.3）。

评分（P0 规则引擎）：
- 指标：IQ / 流畅性(flow) / 立刃峰值(edge) / 时机(timing) / 一致性(consistency)；
- 权重（默认，可配置）：0.30 / 0.25 / 0.20 / 0.15 / 0.10；
- 先在同一评分版本、同一雪日的分段集合内做百分位归一化 N(x) ∈ [0,1]；
- 缺失指标按可用权重重新归一化；无任何指标的候选得 0 分；
- 不把速度作为目标，不鼓励追求极限刃角。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .errors import EdlError
from .sync import AssetWindow, Calibration, IntervalMapping, map_interval
from .timeutil import iso_utc, parse_aware

EDL_SCHEMA_VERSION = 1

METRIC_LABELS = {
    "iq": "IQ",
    "flow": "流畅性",
    "edge": "立刃峰值",
    "timing": "时机",
    "consistency": "一致性",
}


@dataclass
class SegmentView:
    run_id: str
    run_index: int
    idx: int
    start: datetime
    end: datetime
    start_local: str
    end_local: str
    boundary_source: str
    metrics: dict
    diagnosis: Optional[dict] = None
    highlight: Optional[dict] = None
    score_version: Optional[str] = None


# ----------------------------- 数据读取 -----------------------------


def _run_row(conn, run_id: str):
    row = conn.execute("SELECT * FROM run WHERE run_id = ?", (run_id,)).fetchone()
    if not row:
        raise EdlError(f"未找到 run：{run_id}")
    return row


def find_run(conn, date: str, *, run_id: Optional[str] = None,
             run_index: Optional[int] = None) -> Any:
    if run_id:
        row = _run_row(conn, run_id)
        if row["day_id"] != date:
            raise EdlError(f"run {run_id} 不属于 {date}（属于 {row['day_id']}）")
        return row
    if run_index is not None:
        row = conn.execute(
            "SELECT * FROM run WHERE day_id = ? AND run_index = ?", (date, int(run_index))
        ).fetchone()
        if not row:
            raise EdlError(f"{date} 没有第 {run_index} 趟")
        return row
    # 默认：当天有明细且 IQ 最高的趟
    row = conn.execute(
        "SELECT * FROM run WHERE day_id = ? AND has_detail = 1 ORDER BY iq DESC, run_index ASC LIMIT 1",
        (date,),
    ).fetchone()
    if not row:
        raise EdlError(f"{date} 没有任何带 get_run 明细的趟，无法生成分段级 EDL")
    return row


def load_segments(conn, run_id: str) -> list[SegmentView]:
    run = _run_row(conn, run_id)
    rows = conn.execute(
        "SELECT * FROM segment WHERE run_id = ? ORDER BY idx ASC", (run_id,)
    ).fetchall()
    out: list[SegmentView] = []
    for r in rows:
        out.append(SegmentView(
            run_id=run_id, run_index=int(run["run_index"]), idx=int(r["idx"]),
            start=parse_aware(r["start_utc"]), end=parse_aware(r["end_utc_inferred"]),
            start_local=r["start_local"], end_local=r["end_local_inferred"],
            boundary_source=r["boundary_source"],
            metrics=json.loads(r["metrics_json"] or "{}"),
            diagnosis=json.loads(r["diagnosis_json"]) if r["diagnosis_json"] else None,
            highlight=json.loads(r["highlight_json"]) if r["highlight_json"] else None,
            score_version=run["score_version"],
        ))
    return out


def load_day_segments(conn, date: str, score_version: Optional[str]) -> list[SegmentView]:
    """同一天、同一 score_version 的所有有明细分段（用于百分位归一化的候选集合）。"""
    rows = conn.execute(
        """SELECT s.*, r.run_index AS run_index, r.score_version AS score_version
           FROM segment s JOIN run r ON r.run_id = s.run_id
           WHERE r.day_id = ? ORDER BY r.run_index ASC, s.idx ASC""",
        (date,),
    ).fetchall()
    out: list[SegmentView] = []
    for r in rows:
        if score_version is not None and r["score_version"] != score_version:
            continue
        out.append(SegmentView(
            run_id=r["run_id"], run_index=int(r["run_index"]), idx=int(r["idx"]),
            start=parse_aware(r["start_utc"]), end=parse_aware(r["end_utc_inferred"]),
            start_local=r["start_local"], end_local=r["end_local_inferred"],
            boundary_source=r["boundary_source"],
            metrics=json.loads(r["metrics_json"] or "{}"),
            diagnosis=json.loads(r["diagnosis_json"]) if r["diagnosis_json"] else None,
            highlight=json.loads(r["highlight_json"]) if r["highlight_json"] else None,
            score_version=r["score_version"],
        ))
    return out


# ----------------------------- 评分 -----------------------------


def metric_value(seg: SegmentView, key: str) -> Optional[float]:
    m = seg.metrics
    raw: Any
    if key == "iq":
        raw = m.get("iq")
    elif key == "edge":
        raw = m.get("max_edge_angle_deg")
    elif key in ("flow", "timing", "consistency"):
        raw = (m.get("iq_dimensions") or {}).get(key)
    else:
        return None
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def percentile_ranks(values: list[Optional[float]]) -> list[Optional[float]]:
    """百分位归一化到 [0,1]：严格小于自己的样本数 / (n-1)；全部相等时取 0.5。"""
    present = [v for v in values if v is not None]
    n = len(present)
    if n == 0:
        return [None] * len(values)
    lo, hi = min(present), max(present)
    out: list[Optional[float]] = []
    for v in values:
        if v is None:
            out.append(None)
        elif n == 1 or hi == lo:
            out.append(0.5)
        else:
            lower = sum(1 for x in present if x < v)
            out.append(round(lower / (n - 1), 4))
    return out


def score_segments(
    segments: list[SegmentView],
    weights: dict[str, float],
    pool: Optional[list[SegmentView]] = None,
) -> dict[tuple[str, int], dict]:
    """对 segments 打分；百分位分布取自 pool（缺省为 segments 本身）。

    返回 {(run_id, idx): {"score": float, "evidence": {...}}}。
    """
    dist = pool if pool is not None else segments
    metrics = list(weights.keys())
    ranks_by_metric: dict[str, list[Optional[float]]] = {}
    for key in metrics:
        ranks_by_metric[key] = percentile_ranks([metric_value(s, key) for s in dist])
    # 分布池 → 分数查找
    pool_score: dict[tuple[str, int], dict] = {}
    for i, seg in enumerate(dist):
        used: dict[str, dict] = {}
        wsum = 0.0
        ssum = 0.0
        for key in metrics:
            w = float(weights.get(key, 0.0))
            n = ranks_by_metric[key][i]
            if n is None or w <= 0:
                continue
            used[key] = {"value": metric_value(seg, key), "percentile": n, "weight": w}
            wsum += w
            ssum += w * n
        score = round(ssum / wsum, 4) if wsum > 0 else 0.0
        pool_score[(seg.run_id, seg.idx)] = {
            "score": score,
            "evidence": {
                "metrics": used,
                "weights_used_sum": round(wsum, 4),
                "missing": [k for k in metrics if k not in used],
                "basis": "day_percentile" if pool is not None else "run_percentile",
            },
        }
    return {key: pool_score[key] for key in ((s.run_id, s.idx) for s in segments)}


# ----------------------------- EDL 构建 -----------------------------


def _clip_evidence(ev: dict) -> dict:
    return ev


def _resolve_clip_view(
    cfg: dict,
    *,
    asset_path: Optional[str],
    src_in: float,
    src_out: float,
    canvas: dict,
    auto_frame: Optional[bool],
    view_override: Optional[dict],
) -> tuple[dict, Optional[str]]:
    """决定一条 clip 的 view：静态 {yaw,pitch,fov} 或自动跟踪 {fov, keys:[...]}。

    默认对真实存在的 .osv 素材开启自动跟踪（YOLO 检测骑手 → 多关键帧取景）；
    失败或素材不是 OSV 时回退到静态取景（``cfg.default_view``）。
    """
    if view_override:
        return dict(view_override), None
    static = dict(cfg.get("default_view") or {"yaw": 0.0, "pitch": 0.0, "fov": 90.0})
    is_osv = bool(asset_path) and str(asset_path).lower().endswith(".osv")
    want_auto = auto_frame is True or (auto_frame is None and is_osv and Path(str(asset_path)).exists())
    if not want_auto:
        return static, None
    if not is_osv:
        return static, None
    framing = cfg.get("framing") or {}
    fov = float(framing.get("fov", 100.0))
    tx = float(framing.get("target_x", 0.72))
    ty = float(framing.get("target_y", 0.53))
    try:
        from . import panorama

        res = panorama.auto_view(
            str(asset_path), float(src_in), float(src_out),
            fov=fov, target_x=tx, target_y=ty,
            size=(int(canvas["width"]), int(canvas["height"])),
            sample_dt=float(framing.get("sample_dt", 0.5)),
            smooth=int(framing.get("smooth", 3)),
            min_area_frac=float(framing.get("min_area_frac", 0.01)),
        )
    except Exception as exc:  # 自动取景失败不应阻断 EDL 生成
        return static, f"{Path(str(asset_path)).name} [{src_in:.1f}–{src_out:.1f}s] 自动取景失败，回退静态取景：{exc}"
    keys = res.get("keys") or []
    if not keys:
        return static, (f"{Path(str(asset_path)).name} [{src_in:.1f}–{src_out:.1f}s] "
                        f"自动取景未检测到骑手（coverage={res.get('coverage')}），回退静态取景")
    view = {
        "auto": True,
        "fov": float(res.get("fov", fov)),
        "target_x": tx,
        "target_y": ty,
        "rider_coverage": res.get("coverage"),
        "keys": keys,
    }
    warn = None
    cov = res.get("coverage")
    if isinstance(cov, (int, float)) and cov < 0.6:
        warn = f"{Path(str(asset_path)).name} [{src_in:.1f}–{src_out:.1f}s] 骑手检出率偏低（{cov}），取景可能漂移"
    return view, warn


def build_edl(
    conn,
    *,
    date: str,
    preset_name: str,
    cfg: dict,
    run_id: Optional[str] = None,
    run_index: Optional[int] = None,
    calibration: Optional[Calibration] = None,
    assets: Optional[list[AssetWindow]] = None,
    sort: Optional[str] = None,
    playback_rate: float = 1.0,
    prefer_proxy: bool = False,
    all_runs: bool = False,
    auto_frame: Optional[bool] = None,
    view_override: Optional[dict] = None,
    now: Optional[datetime] = None,
) -> dict:
    """生成一条竖屏成片的 EDL v1（并返回 dict，不写文件）。

    ``prefer_proxy=True``：使用 LRF 低清代理素材（仅用于快速预览）。
    ``auto_frame``：None=对真实 .osv 素材自动跟踪骑手（默认）；False=静态取景；True=强制尝试。
    ``view_override``：强制静态取景 {"yaw","pitch","fov"}，优先于自动取景。
    """
    from .config import get_preset
    from .sync import asset_windows_from_db, filter_proxy_assets, load_latest_calibration

    preset = get_preset(cfg, preset_name)
    if sort is None:
        sort = str(preset.get("sort") or "score")
    rate = float(playback_rate)
    if not (0.5 <= rate <= 2.0):
        raise EdlError(f"playback_rate 必须在 0.5–2.0 之间（当前 {playback_rate}）")
    if all_runs:
        segments = load_day_segments(conn, date, None)
        if not segments:
            raise EdlError(f"{date} 没有任何带 get_run 明细的分段")
        run_rows = {str(r["run_id"]): r for r in conn.execute(
            "SELECT * FROM run WHERE day_id = ?", (date,)).fetchall()}
        run = run_rows.get(segments[0].run_id)
        run_id = str(run["run_id"]) if run else ""
        score_version = segments[0].score_version
    else:
        run = find_run(conn, date, run_id=run_id, run_index=run_index)
        run_id = str(run["run_id"])
        segments = load_segments(conn, run_id)
        if not segments:
            raise EdlError(f"run {run_id} 没有分段明细（get_run），无法生成分段级 EDL")
        run_rows = {run_id: run}
        score_version = run["score_version"]

    all_assets = assets if assets is not None else asset_windows_from_db(conn)
    if not all_assets:
        raise EdlError("素材库为空：请先运行 ingest --media <素材目录> 建立素材索引")
    all_assets = filter_proxy_assets(all_assets, prefer_proxy=prefer_proxy)
    if not all_assets:
        raise EdlError("没有可用素材（LRF 代理与主素材过滤后为空）")

    calib = calibration if calibration is not None else load_latest_calibration(conn, date)
    calib_warning = None
    if calib is None:
        ref_start = min(a.camera_start for a in all_assets)
        calib = Calibration(
            offset_ms=0.0, drift=0.0, residual_ms=0.0, confidence="uncalibrated",
            ref_camera_utc=iso_utc(ref_start), anchors=[],
        )
        calib_warning = "未校准：按 delta=0 映射（假设相机时钟与 Heygo 一致），请用 sync --anchor 校准"

    warnings: list[str] = []
    if calib_warning:
        warnings.append(calib_warning)
    if prefer_proxy:
        warnings.append("预览模式：优先使用 LRF 低清代理素材（画质较低，仅用于预览/校时）")

    pool = load_day_segments(conn, date, score_version)
    if not pool:
        pool = segments
    if score_version in (None, "unknown"):
        warnings.append("score_version=unknown：评分口径不明，百分位仅作同日启发式排序依据")

    weights = dict(cfg.get("scoring_weights") or {})
    if not weights:
        raise EdlError("配置缺少 scoring_weights")
    scores = score_segments(segments, weights, pool=pool if len(pool) >= len(segments) else None)
    basis = "day_percentile" if len(pool) >= len(segments) else "run_percentile"

    candidates: list[dict] = []
    for seg in segments:
        mapping: IntervalMapping = map_interval(seg.start, seg.end, calib, all_assets)
        ev = scores[(seg.run_id, seg.idx)]
        if mapping.status not in ("full", "partial") or not mapping.pieces:
            warnings.append(
                f"第{seg.idx + 1}段（idx={seg.idx}）无法自动选片：{mapping.status}；"
                + "；".join(mapping.warnings)
            )
            continue
        piece = max(mapping.pieces, key=lambda p: p.covered_s)
        if mapping.status == "partial":
            for w in mapping.warnings:
                warnings.append(f"第{seg.idx + 1}段: {w}")
        if len(mapping.pieces) > 1:
            warnings.append(
                f"第{seg.idx + 1}段跨 {len(mapping.pieces)} 个素材，仅取覆盖最长的 {piece.asset_id}"
            )
        candidates.append({
            "seg": seg, "mapping": mapping, "piece": piece, "score": ev["score"],
            "evidence": ev["evidence"], "covered_s": piece.covered_s,
        })

    if not candidates:
        raise EdlError("没有任何分段能映射到已索引的素材（检查校准/素材时间）")

    if sort == "chronological":
        ordered = sorted(candidates, key=lambda c: (c["seg"].start, c["seg"].idx))
    elif sort == "score":
        ordered = sorted(candidates, key=lambda c: (-c["score"], c["seg"].start, c["seg"].idx))
    else:
        raise EdlError(f"未知排序方式：{sort!r}（可选 score / chronological）")

    target = float(preset["target_duration_s"])
    max_clip = float(preset["max_clip_s"])
    min_clip = float(preset.get("min_clip_s", 2.0))
    max_clips = int(preset["max_clips"])
    canvas = dict(preset["canvas"])

    clips: list[dict] = []
    remaining = target
    timeline_in = 0.0
    for cand in ordered:
        if remaining <= 0.05 or len(clips) >= max_clips:
            break
        seg: SegmentView = cand["seg"]
        piece = cand["piece"]
        avail = min(cand["covered_s"], piece.video_out_s - piece.video_in_s)
        take_out = round(min(max_clip, remaining, avail / rate), 3)
        if take_out < min_clip:
            continue
        src_in = round(piece.video_in_s, 3)
        src_out = round(src_in + take_out * rate, 3)
        m = seg.metrics
        dims = m.get("iq_dimensions") or {}
        rrow = run_rows.get(seg.run_id)
        rmetrics = json.loads(rrow["metrics_json"]) if (rrow is not None and rrow["metrics_json"]) else {}
        hud = {
            "iq": m.get("iq"),
            "max_edge_angle_deg": m.get("max_edge_angle_deg"),
            "max_speed_kmh": m.get("max_speed_kmh"),
            "turn_count": m.get("turn_count"),
            "tempo_turns_per_min": (m.get("tempo") or {}).get("value"),
            "iq_dimensions": dims,
            "run_iq": (rrow["iq"] if rrow is not None else None),
            "run_max_edge_angle_deg": rmetrics.get("max_edge_angle_deg"),
            "run_max_speed_kmh": rmetrics.get("max_speed_kmh"),
            "highlight_headline": (seg.highlight or {}).get("headline"),
            "diagnosis_title": (seg.diagnosis or {}).get("title"),
        }
        view, view_warn = _resolve_clip_view(
            cfg, asset_path=(piece.path if piece else None), src_in=src_in, src_out=src_out,
            canvas=canvas, auto_frame=auto_frame, view_override=view_override,
        )
        if view_warn:
            warnings.append(view_warn)
        clips.append({
            "clip_id": f"{date}-r{int(seg.run_index):02d}-s{seg.idx:02d}",
            "asset_id": piece.asset_id,
            "asset_file": Path(piece.path).name if piece.path else None,
            "run_id": seg.run_id,
            "run_index": int(seg.run_index),
            "segment_index": seg.idx,
            "source_in_s": src_in,
            "source_out_s": src_out,
            "timeline_in_s": round(timeline_in, 3),
            "playback_rate": rate,
            "view": view,
            "stats_scope": "source_segment",
            "hud": hud,
            "telemetry_start": seg.start_local,
            "telemetry_end": seg.end_local,
            "boundary_source": "inferred",
            "review_status": "pending",
            "candidate_score": cand["score"],
            "evidence": cand["evidence"],
            "mapping_status": cand["mapping"].status,
        })
        timeline_in += take_out
        remaining -= take_out

    if not clips:
        raise EdlError("按当前预设没有可用的片段（片段都短于 min_clip_s 或目标时长已满足）")
    if remaining > 0.05:
        warnings.append(
            f"素材时长不足：目标 {target:.1f}s，实际 {round(timeline_in, 2)}s（已选 {len(clips)} 段）"
        )

    edl = {
        "schema_version": EDL_SCHEMA_VERSION,
        "preset": preset_name,
        "date": date,
        "canvas": {"width": int(canvas["width"]), "height": int(canvas["height"]), "fps": int(canvas["fps"])},
        "clips": clips,
        "generated_at": iso_utc(now or datetime.now(timezone.utc)),
        "run": {
            "run_id": run_id,
            "run_index": int(run["run_index"]),
            "start_time": run["start_local"],
            "duration_s": round(int(run["duration_ms"]) / 1000.0, 3),
            "iq": run["iq"],
            "score_version": score_version,
        },
        "calibration": calib.to_dict(),
        "day_mode": bool(all_runs),
        "selection": {
            "sort": sort,
            "playback_rate": rate,
            "weights": weights,
            "normalization_scope": basis,
            "pool_size": len(pool) if basis == "day_percentile" else len(segments),
            "target_duration_s": target,
            "max_clip_s": max_clip,
            "achieved_duration_s": round(timeline_in, 3),
        },
        "warnings": warnings,
    }
    errors = validate_edl(edl)
    if errors:
        raise EdlError("生成的 EDL 未通过校验：" + "；".join(errors))
    return edl


def validate_edl(edl: dict) -> list[str]:
    """返回错误列表；空表示合法。"""
    errs: list[str] = []
    if not isinstance(edl, dict):
        return ["EDL 顶层必须是 JSON 对象"]
    if edl.get("schema_version") != EDL_SCHEMA_VERSION:
        errs.append(f"schema_version 必须为 {EDL_SCHEMA_VERSION}")
    for key in ("preset", "date", "canvas", "clips"):
        if key not in edl:
            errs.append(f"缺少 {key}")
    canvas = edl.get("canvas")
    if isinstance(canvas, dict):
        for k in ("width", "height", "fps"):
            if not isinstance(canvas.get(k), int) or canvas.get(k, 0) <= 0:
                errs.append(f"canvas.{k} 必须为正整数")
    else:
        errs.append("canvas 必须为对象")
    clips = edl.get("clips")
    if not isinstance(clips, list) or not clips:
        errs.append("clips 必须为非空数组")
        return errs
    prev_end: Optional[float] = None
    for i, c in enumerate(clips):
        pre = f"clips[{i}]"
        if not isinstance(c, dict):
            errs.append(f"{pre} 必须是对象")
            continue
        for k in ("asset_id", "run_id", "segment_index", "source_in_s", "source_out_s",
                  "timeline_in_s", "playback_rate", "stats_scope", "hud", "boundary_source"):
            if k not in c:
                errs.append(f"{pre}.{k} 缺失")
        try:
            si, so = float(c["source_in_s"]), float(c["source_out_s"])
            ti, rate = float(c["timeline_in_s"]), float(c["playback_rate"])
        except (KeyError, TypeError, ValueError):
            errs.append(f"{pre} 时间/速率字段必须为数字")
            continue
        if si < 0:
            errs.append(f"{pre}.source_in_s 不能为负")
        if so <= si:
            errs.append(f"{pre}: source_out_s 必须大于 source_in_s")
        if rate <= 0:
            errs.append(f"{pre}.playback_rate 必须为正数")
        elif not (0.5 <= rate <= 2.0):
            errs.append(f"{pre}.playback_rate 必须在 0.5–2.0 之间（当前 {rate}）")
        if prev_end is not None and abs(ti - prev_end) > 0.01:
            errs.append(f"{pre}.timeline_in_s({ti}) 与上一片段结束({prev_end})不连续")
        prev_end = round(ti + (so - si) / rate, 3)
        if c.get("stats_scope") != "source_segment":
            errs.append(f"{pre}.stats_scope 必须为 source_segment")
        if not isinstance(c.get("hud"), dict):
            errs.append(f"{pre}.hud 必须为对象")
        view = c.get("view")
        if view is not None:
            if not isinstance(view, dict):
                errs.append(f"{pre}.view 必须为对象")
            elif "keys" in view:
                keys = view.get("keys")
                if not isinstance(keys, list) or not keys:
                    errs.append(f"{pre}.view.keys 必须为非空数组")
                else:
                    last_t = None
                    dur = so - si
                    for j, k in enumerate(keys):
                        if not isinstance(k, dict):
                            errs.append(f"{pre}.view.keys[{j}] 必须为对象")
                            continue
                        ok_num = True
                        for f in ("t", "yaw", "pitch", "fov"):
                            if not isinstance(k.get(f), (int, float)):
                                errs.append(f"{pre}.view.keys[{j}].{f} 必须为数字")
                                ok_num = False
                        if not ok_num:
                            continue
                        if float(k["t"]) < -0.01 or float(k["t"]) > dur + 0.5:
                            errs.append(f"{pre}.view.keys[{j}].t={k['t']} 超出片段范围 0–{dur:.2f}s")
                        if last_t is not None and float(k["t"]) < last_t - 1e-6:
                            errs.append(f"{pre}.view.keys 必须按 t 升序")
                        last_t = float(k["t"])
                        if not (20 <= float(k["fov"]) <= 170):
                            errs.append(f"{pre}.view.keys[{j}].fov 必须在 20–170 之间")
            else:
                for f in ("yaw", "pitch", "fov"):
                    if not isinstance(view.get(f), (int, float)):
                        errs.append(f"{pre}.view.{f} 必须为数字")
    return errs


def recompute_timeline(edl: dict) -> dict:
    """按 clips 当前顺序/源区间/速率重算 timeline_in_s 与 achieved_duration_s。"""
    t = 0.0
    for c in edl.get("clips") or []:
        c["timeline_in_s"] = round(t, 3)
        rate = float(c.get("playback_rate") or 1.0)
        t += (float(c["source_out_s"]) - float(c["source_in_s"])) / rate
    sel = edl.setdefault("selection", {})
    sel["achieved_duration_s"] = round(t, 3)
    return edl


def save_edl(edl: dict, project_dir: str | Path) -> Path:
    errs = validate_edl(edl)
    if errs:
        raise EdlError("EDL 校验失败：" + "；".join(errs))
    d = Path(project_dir)
    d.mkdir(parents=True, exist_ok=True)
    p = d / "edl.json"
    p.write_text(json.dumps(edl, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load_edl(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        raise EdlError(f"EDL 不存在：{p}")
    try:
        edl = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EdlError(f"EDL JSON 损坏：{p}（{exc}）") from exc
    errs = validate_edl(edl)
    if errs:
        raise EdlError("EDL 校验失败：" + "；".join(errs))
    return edl


def input_hash(edl: dict) -> str:
    """对 EDL 做稳定指纹（忽略 generated_at）。"""
    clone = {k: v for k, v in edl.items() if k != "generated_at"}
    return hashlib.sha256(json.dumps(clone, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
