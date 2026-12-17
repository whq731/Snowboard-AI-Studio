"""时间同步与校准（DESIGN.md §6，M1 核心）。

定义（与 DESIGN.md 一致，不得用绝对值抹掉符号）::

    delta_ms = Heygo事件绝对时刻 − 相机记录的同一事件绝对时刻
    C        = camera_start + delta        # 相机校正起点
    s        = H − C                       # Heygo 事件在源片中的秒数

线性漂移模型：设 ``ref`` 为参考相机时刻（校准时的相机起点），
``delta(t) = d0 + k·(t − ref)``（t 为相机记录时刻）。则::

    H = t + delta(t)  =>  t = (H − d0 + k·ref) / (1 + k)

``k=0`` 时退化为 ``t = H − d0``，即 ``s = H − camera_start − d0``。
多文件覆盖：把 Heygo 区间换算到「相机记录时间」轴后，与每个素材的
``[camera_start, camera_start + duration)`` 求交，得到逐素材的视频内区间。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from .errors import SyncError
from .timeutil import iso_utc, parse_aware, to_ms


@dataclass(frozen=True)
class Anchor:
    """一个人工锚点：某事件在视频中的秒数 + 它在 Heygo 中的绝对时刻。"""

    video_s: float
    heygo_time: datetime


@dataclass
class Calibration:
    offset_ms: float               # delta at ref camera time（毫秒）
    drift: float = 0.0             # k：delta 随相机时间的线性漂移（无量纲）
    residual_ms: float = 0.0       # 锚点最大残差
    confidence: str = "low"        # low / medium / high
    ref_camera_utc: Optional[str] = None
    anchors: list[dict] = field(default_factory=list)

    @property
    def offset_s(self) -> float:
        return self.offset_ms / 1000.0

    def to_dict(self) -> dict:
        return {
            "offset_ms": self.offset_ms,
            "drift": self.drift,
            "residual_ms": self.residual_ms,
            "confidence": self.confidence,
            "ref_camera_utc": self.ref_camera_utc,
            "anchors": self.anchors,
        }


def compute_calibration(camera_start: datetime, anchors: list[Anchor]) -> Calibration:
    """由锚点反推 delta（及线性漂移）。

    单锚点：``d0 = H − camera_start − video_s``，无漂移，置信度 low。
    多锚点：最小二乘拟合 ``delta(v) = d0 + k·v``，残差过大时置信度降级。
    """
    if camera_start.tzinfo is None:
        raise SyncError("camera_start 必须带时区")
    if not anchors:
        raise SyncError("至少需要 1 个锚点（video_s + heygo 绝对时刻）")
    ref = camera_start.timestamp()
    rows: list[tuple[float, float]] = []
    for a in anchors:
        if a.heygo_time.tzinfo is None:
            raise SyncError("锚点的 Heygo 时间必须带时区")
        d_i = a.heygo_time.timestamp() - ref - float(a.video_s)  # delta(v)=H−(camera_start+v)
        rows.append((float(a.video_s), d_i))

    n = len(rows)
    if n == 1:
        v0, d0 = rows[0]
        k = 0.0
        offset_s = d0
        residual_s = 0.0
        confidence = "low"
    else:
        mean_v = sum(v for v, _ in rows) / n
        mean_d = sum(d for _, d in rows) / n
        var_v = sum((v - mean_v) ** 2 for v, _ in rows)
        cov = sum((v - mean_v) * (d - mean_d) for v, d in rows)
        k = cov / var_v if var_v > 1e-9 else 0.0
        # 相机晶振漂移量级通常在 ppm 级；若拟合斜率超过 0.5%，说明锚点互相矛盾，
        # 不应用线性漂移去「硬凑」，退回常数偏移并按残差降级置信度。
        if abs(k) > 0.005:
            k = 0.0
            offset_s = mean_d
        else:
            offset_s = mean_d - k * mean_v
        residual_s = max(abs(d - (offset_s + k * v)) for v, d in rows)
        if residual_s * 1000 <= 250:
            confidence = "high"
        elif residual_s * 1000 <= 800:
            confidence = "medium"
        else:
            confidence = "low"

    anchor_records = []
    for (v, d), a in zip(rows, anchors):
        pred = offset_s + k * v
        anchor_records.append({
            "video_s": round(v, 3),
            "heygo_time": a.heygo_time.isoformat(timespec="seconds"),
            "delta_ms": round(d * 1000, 1),
            "predicted_delta_ms": round(pred * 1000, 1),
            "residual_ms": round((d - pred) * 1000, 1),
        })

    return Calibration(
        offset_ms=round(offset_s * 1000, 1),
        drift=round(k, 8),
        residual_ms=round(residual_s * 1000, 1),
        confidence=confidence,
        ref_camera_utc=iso_utc(camera_start),
        anchors=anchor_records,
    )


def heygo_to_camera_seconds(h: datetime, calib: Calibration) -> float:
    """Heygo 绝对时刻 → 相机记录时间轴的 epoch 秒。"""
    if h.tzinfo is None:
        raise SyncError("Heygo 时间必须带时区")
    if not calib.ref_camera_utc:
        raise SyncError("校准缺少 ref_camera_utc")
    ref = parse_aware(calib.ref_camera_utc).timestamp()
    d0 = calib.offset_s
    k = calib.drift
    denom = 1.0 + k
    if abs(denom) < 1e-9:
        raise SyncError("校准 drift 非法（1+k≈0）")
    return (h.timestamp() - d0 + k * ref) / denom


def heygo_to_video_seconds(
    h: datetime, camera_start: datetime, calib: Calibration
) -> float:
    """Heygo 绝对时刻 → 某一素材内的视频秒数（可能为负或超出时长，由调用方判断覆盖）。"""
    return round(heygo_to_camera_seconds(h, calib) - camera_start.timestamp(), 3)


@dataclass(frozen=True)
class AssetWindow:
    asset_id: str
    path: Optional[str]
    camera_start: datetime
    duration_ms: int
    kind: str = "mp4"


@dataclass
class MappedPiece:
    asset_id: str
    path: Optional[str]
    video_in_s: float
    video_out_s: float
    covered_s: float


@dataclass
class IntervalMapping:
    """Heygo 时间区间 ↔ 素材覆盖的映射结果。"""

    status: str                      # full / partial / none / conflict
    pieces: list[MappedPiece] = field(default_factory=list)
    conflicts: list[tuple[str, str]] = field(default_factory=list)
    gaps: list[tuple[float, float]] = field(default_factory=list)  # (相对区间起点秒, 长度秒)
    warnings: list[str] = field(default_factory=list)


def map_interval(
    h_start: datetime,
    h_end: datetime,
    calib: Calibration,
    assets: list[AssetWindow],
    *,
    min_piece_s: float = 0.05,
) -> IntervalMapping:
    """把 Heygo 区间映射到若干素材上的视频内区间，标出覆盖情况/缺口/冲突。"""
    if h_end <= h_start:
        raise SyncError("区间结束时间必须晚于开始时间")
    t0 = heygo_to_camera_seconds(h_start, calib)
    t1 = heygo_to_camera_seconds(h_end, calib)
    total = t1 - t0
    raw_pieces: list[tuple[float, float, MappedPiece]] = []
    for a in assets:
        a0 = a.camera_start.timestamp()
        a1 = a0 + a.duration_ms / 1000.0
        lo = max(t0, a0)
        hi = min(t1, a1)
        if hi - lo > min_piece_s:
            piece = MappedPiece(
                asset_id=a.asset_id, path=a.path,
                video_in_s=round(lo - a0, 3), video_out_s=round(hi - a0, 3),
                covered_s=round(hi - lo, 3),
            )
            raw_pieces.append((lo, hi, piece))
    raw_pieces.sort(key=lambda x: x[0])

    result = IntervalMapping(status="none")
    result.pieces = [p for _, _, p in raw_pieces]

    # 冲突：不同素材覆盖了同一相机时间段（例如重复导出的 MP4 / 原始 OSV + 导出 MP4）
    for i in range(len(raw_pieces)):
        for j in range(i + 1, len(raw_pieces)):
            lo_i, hi_i, p_i = raw_pieces[i]
            lo_j, hi_j, p_j = raw_pieces[j]
            overlap = min(hi_i, hi_j) - max(lo_i, lo_j)
            if overlap > 0.05 and p_i.asset_id != p_j.asset_id:
                result.conflicts.append((p_i.asset_id, p_j.asset_id))

    # 覆盖与缺口
    covered = 0.0
    cursor = t0
    for lo, hi, _ in raw_pieces:
        if lo > cursor + 0.05:
            result.gaps.append((round(cursor - t0, 3), round(lo - cursor, 3)))
        if hi > cursor:
            covered += hi - max(lo, cursor)
            cursor = hi
    if cursor < t1 - 0.05:
        result.gaps.append((round(cursor - t0, 3), round(t1 - cursor, 3)))
    covered = min(covered, total)

    if result.conflicts:
        result.status = "conflict"
    elif covered >= total - 0.05:
        result.status = "full"
    elif covered > 0.01:
        result.status = "partial"
    else:
        result.status = "none"

    if result.status == "partial":
        for off, dur in result.gaps:
            result.warnings.append(f"覆盖不完整：区间内 [{off:.2f}s, {off + dur:.2f}s) 无素材（{dur:.2f}s）")
    elif result.status == "none":
        result.warnings.append("无素材覆盖该时间区间")
    elif result.status == "conflict":
        ids = sorted({x for pair in result.conflicts for x in pair})
        result.warnings.append("重复素材覆盖同一时间段，需要人工确认：" + ", ".join(ids))
    if len(result.pieces) > 1 and result.status in ("full", "partial"):
        result.warnings.append(f"区间被 {len(result.pieces)} 个素材分段覆盖")
    return result


# ----------------------------- DB 持久化 -----------------------------


def save_calibration(conn, session: str, calib: Calibration, *, device: str = "default",
                     now_iso: Optional[str] = None) -> int:
    now = now_iso or iso_utc(datetime.now(timezone.utc))
    with conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS v FROM calibration WHERE device=? AND session=?",
            (device, session),
        ).fetchone()
        version = int(row["v"]) + 1
        cur = conn.execute(
            """INSERT INTO calibration(device, session, anchor_pairs_json, offset_ms, drift,
                                       residual_ms, confidence, ref_camera_utc, version, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                device, session, json.dumps(calib.anchors, ensure_ascii=False), calib.offset_ms,
                calib.drift, calib.residual_ms, calib.confidence, calib.ref_camera_utc or "",
                version, now,
            ),
        )
        return int(cur.lastrowid)


def load_latest_calibration(conn, session: str, device: str = "default") -> Optional[Calibration]:
    row = conn.execute(
        "SELECT * FROM calibration WHERE device=? AND session=? ORDER BY version DESC, id DESC LIMIT 1",
        (device, session),
    ).fetchone()
    if not row:
        return None
    return Calibration(
        offset_ms=float(row["offset_ms"]),
        drift=float(row["drift"]),
        residual_ms=float(row["residual_ms"] or 0.0),
        confidence=str(row["confidence"]),
        ref_camera_utc=row["ref_camera_utc"],
        anchors=json.loads(row["anchor_pairs_json"] or "[]"),
    )


def asset_windows_from_db(conn) -> list[AssetWindow]:
    """把 asset 表中可定位（有 start_utc 与 duration_ms）的素材转成覆盖窗口。"""
    rows = conn.execute(
        "SELECT asset_id, path, start_utc, duration_ms, kind FROM asset WHERE start_utc IS NOT NULL AND duration_ms IS NOT NULL"
    ).fetchall()
    out: list[AssetWindow] = []
    for r in rows:
        out.append(AssetWindow(
            asset_id=r["asset_id"], path=r["path"],
            camera_start=parse_aware(r["start_utc"]),
            duration_ms=int(r["duration_ms"]), kind=r["kind"],
        ))
    return out


def _windows_overlap(a: AssetWindow, b: AssetWindow) -> bool:
    a0 = a.camera_start.timestamp()
    a1 = a0 + a.duration_ms / 1000.0
    b0 = b.camera_start.timestamp()
    b1 = b0 + b.duration_ms / 1000.0
    inter = min(a1, b1) - max(a0, b0)
    return inter > 0.5 * min(a.duration_ms, b.duration_ms) / 1000.0


def filter_proxy_assets(windows: list[AssetWindow], *, prefer_proxy: bool = False) -> list[AssetWindow]:
    """处理 LRF 低清代理与同源主素材（OSV / MP4）重叠的重复覆盖。

    - 默认（成片）：剔除与主素材重叠的 LRF，避免被误判为「重复素材冲突」；
      若某段只有 LRF 没有主素材，则保留 LRF（会在告警里提示）。
    - ``prefer_proxy=True``（低清预览）：对存在 LRF 的时段只保留 LRF，剔除重叠的主素材。
    """
    lrf = [w for w in windows if w.kind == "lrf"]
    main = [w for w in windows if w.kind != "lrf"]
    if not lrf:
        return list(windows)
    out: list[AssetWindow] = []
    for w in windows:
        if w.kind == "lrf":
            if prefer_proxy or not any(_windows_overlap(w, m) for m in main):
                out.append(w)
        else:
            if prefer_proxy and any(_windows_overlap(w, l) for l in lrf):
                continue
            out.append(w)
    return out
