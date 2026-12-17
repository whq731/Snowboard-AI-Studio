"""分段级（L1）确定性选片规则引擎。

能力边界（来自 2026-12-17 对 Heygo MCP 的实测）：
- Heygo 只提供 **分段（segment）** 粒度的指标，不提供单弯（turn）与时序数据；
- 因此本模块的候选单元是「分段」，duration 为推算值（见 heygo_archive.segment_spans）；
- 若某趟没有归档 get_run 明细，则回退为「整趟」作为候选（level="run"）。

全部规则都是确定性的（无随机数、无模型调用），方便测试与复现。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from .heygo_archive import segment_spans
from .models import parse_iso

VALID_MODES = ("highlights", "diagnosis")
VALID_SORTS = ("iq_desc", "chronological")


@dataclass(frozen=True)
class SelectionCriteria:
    """选片条件。

    mode="highlights"：按 IQ（主）+ 立刃/速度（辅）挑精彩片段；
    mode="diagnosis"：只挑带 diagnosis 的分段，按受影响比例排序，用于技术复盘。
    """

    mode: str = "highlights"
    min_iq: int = 100
    min_duration_s: float = 20.0
    max_clips: int = 4
    issue_id: Optional[str] = None
    sort: str = "iq_desc"

    def validate(self) -> None:
        if self.mode not in VALID_MODES:
            raise ValueError(f"mode 必须是 {VALID_MODES} 之一，得到 {self.mode!r}")
        if self.sort not in VALID_SORTS:
            raise ValueError(f"sort 必须是 {VALID_SORTS} 之一，得到 {self.sort!r}")
        if self.max_clips < 1:
            raise ValueError("max_clips 必须 >= 1")
        if self.min_duration_s < 0:
            raise ValueError("min_duration_s 不能为负")


@dataclass
class Candidate:
    """一个可被选中的剪辑候选（分段或整趟）。"""

    run_id: str
    run_index: int          # 当天第几趟（1 起，按时间升序）
    segment_index: int      # 分段序号；整趟回退时为 -1
    level: str              # "segment" | "run"
    start_time: datetime
    end_time: datetime
    iq: int
    telemetry: dict
    diagnosis: Optional[dict] = None
    highlight: Optional[dict] = None
    score: float = 0.0
    reason: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def duration_s(self) -> float:
        return (self.end_time - self.start_time).total_seconds()


def _segment_telemetry(seg: dict, run: dict) -> dict:
    tempo = seg.get("tempo") or {}
    return {
        "iq": seg.get("iq"),
        "iq_dimensions": seg.get("iq_dimensions") or {},
        "max_edge_angle_deg": seg.get("max_edge_angle_deg"),
        "max_speed_kmh": seg.get("max_speed_kmh"),
        "turn_count": seg.get("turn_count"),
        "tempo_turns_per_min": tempo.get("value"),
        "avg_radius_m": seg.get("avg_radius_m"),
        "vertical_drop_m": seg.get("vertical_drop_m"),
        "technique": seg.get("technique"),
        "turn_shape": seg.get("turn_shape"),
        "session_iq": run.get("iq"),
        "session_max_edge_angle_deg": run.get("max_edge_angle_deg"),
        "session_max_speed_kmh": run.get("max_speed_kmh"),
        "session_turn_count": run.get("turn_count"),
    }


def _run_telemetry(run: dict) -> dict:
    tempo = run.get("tempo") or {}
    return {
        "iq": run.get("iq"),
        "iq_dimensions": run.get("iq_dimensions") or {},
        "max_edge_angle_deg": run.get("max_edge_angle_deg"),
        "max_speed_kmh": run.get("max_speed_kmh"),
        "turn_count": run.get("turn_count"),
        "tempo_turns_per_min": tempo.get("value"),
        "avg_radius_m": run.get("avg_radius_m"),
        "vertical_drop_m": run.get("vertical_drop_m"),
        "technique": None,
        "turn_shape": None,
        "session_iq": run.get("iq"),
    }


def _highlights_score(telemetry: dict) -> float:
    """精彩度打分：IQ 为主，立刃角与最高速做小幅 tie-bias。"""
    iq = float(telemetry.get("iq") or 0)
    edge = float(telemetry.get("max_edge_angle_deg") or 0)
    speed = float(telemetry.get("max_speed_kmh") or 0)
    return round(iq + 0.05 * edge + 0.02 * speed, 4)


def _diagnosis_score(diag: dict) -> float:
    ratio = float(diag.get("affected_ratio") or 0)
    turns = float(diag.get("affected_turns") or 0)
    return round(1000.0 * ratio + turns, 4)


def candidates_for_run(run: dict, run_index: int, detail: Optional[dict]) -> list[Candidate]:
    """把一趟 run（有明细则按分段，无明细则整趟）展开成候选列表。"""
    out: list[Candidate] = []
    if detail:
        spans = segment_spans(detail)
        segs_by_index = {int(s.get("index", i)): s for i, s in enumerate(detail.get("segments", []))}
        for span in spans:
            seg = segs_by_index.get(span.index, {})
            telemetry = _segment_telemetry(seg, run)
            diag = seg.get("diagnosis")
            hl = seg.get("highlight")
            iq = int(seg.get("iq") or 0)
            cand = Candidate(
                run_id=run["run_id"],
                run_index=run_index,
                segment_index=span.index,
                level="segment",
                start_time=span.start_time,
                end_time=span.end_time,
                iq=iq,
                telemetry=telemetry,
                diagnosis=diag,
                highlight=hl,
                extra={"span_duration_s": span.duration_s},
            )
            cand.score = _highlights_score(telemetry)
            out.append(cand)
        return out

    # 整趟回退
    start = parse_iso(run["start_time"])
    end = start + timedelta(seconds=float(run.get("duration_s", 0.0)))
    telemetry = _run_telemetry(run)
    cand = Candidate(
        run_id=run["run_id"],
        run_index=run_index,
        segment_index=-1,
        level="run",
        start_time=start,
        end_time=end,
        iq=int(run.get("iq") or 0),
        telemetry=telemetry,
    )
    cand.score = _highlights_score(telemetry)
    out.append(cand)
    return out


def build_candidates(
    runs: list[dict],
    details: dict[str, Optional[dict]],
) -> list[Candidate]:
    """把当天所有趟展开为候选。

    参数
    ----
    runs    : 按时间升序的 run 汇总列表（第 1 个即第 1 趟）
    details : run_id -> get_run 明细 dict（或 None）
    """
    all_cands: list[Candidate] = []
    for idx, run in enumerate(runs, start=1):
        detail = details.get(run.get("run_id"))
        all_cands.extend(candidates_for_run(run, idx, detail))
    return all_cands


def score_for(cand: Candidate, mode: str) -> float:
    """按选片模式取分：highlights 用精彩度分，diagnosis 用诊断严重度分。

    注意：同一候选可同时带有 diagnosis 与 telemetry，但不能因为「有诊断」就在
    highlights 模式下拿到更大量纲的分数——分数必须由模式决定。
    """
    if mode == "diagnosis":
        return _diagnosis_score(cand.diagnosis) if cand.diagnosis else 0.0
    return _highlights_score(cand.telemetry)


def select(
    candidates: list[Candidate], criteria: SelectionCriteria
) -> list[Candidate]:
    """按条件过滤 + 排序 + 截断，返回确定性结果。调用方需保证 candidates 顺序稳定。"""
    criteria.validate()
    kept: list[Candidate] = []
    for cand in candidates:
        cand.score = score_for(cand, criteria.mode)
        if cand.duration_s < criteria.min_duration_s:
            continue
        if criteria.mode == "diagnosis":
            if cand.diagnosis is None:
                continue
            if criteria.issue_id and cand.diagnosis.get("issue_id") != criteria.issue_id:
                continue
            kept.append(cand)
        else:
            if cand.iq < criteria.min_iq:
                continue
            kept.append(cand)

    if criteria.mode == "diagnosis":
        kept.sort(key=lambda c: (-c.score, c.start_time, c.segment_index))
    elif criteria.sort == "chronological":
        kept.sort(key=lambda c: (c.start_time, c.segment_index))
    else:
        kept.sort(key=lambda c: (-c.score, c.start_time, c.segment_index))

    selected = kept[: criteria.max_clips]
    for cand in selected:
        cand.reason = _describe_reason(cand, criteria)
    return selected


def _describe_reason(c: Candidate, criteria: SelectionCriteria) -> str:
    if criteria.mode == "diagnosis" and c.diagnosis:
        return (
            f"diagnosis:{c.diagnosis.get('issue_id')} "
            f"ratio={c.diagnosis.get('affected_ratio')} "
            f"affected_turns={c.diagnosis.get('affected_turns')}"
        )
    return f"{criteria.mode}: iq={c.iq} score={c.score:.2f}"
