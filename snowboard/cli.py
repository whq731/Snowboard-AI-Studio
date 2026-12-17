"""``python -m snowboard <subcommand>``（DESIGN.md v1.0 §11 契约，M1/M2 范围）。

子命令：archive / ingest / sync / select / preview / render / recap / demo
退出码：0 成功；2 可预期错误（原因打印到 stderr）。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import __version__
from . import assets as assets_mod
from . import db as db_mod
from . import ingest as ingest_mod
from . import recap as recap_mod
from . import sync as sync_mod
from .config import get_preset, load_config
from .edl import (
    build_edl, find_run, input_hash, load_edl, load_segments, recompute_timeline,
    save_edl, validate_edl,
)
from .errors import SnowboardError
from .paths import (
    DEFAULT_CONFIG, DEFAULT_DB, DEFAULT_MEDIA, DEFAULT_OUTPUT, DEFAULT_PROJECTS,
    DEFAULT_RAW_ROOT, LEGACY_ARCHIVE_ROOT,
)
from .render import render_cache_key, render_edl
from .timeutil import iso_local, iso_utc, parse_aware, parse_tz_offset


# ----------------------------- 公共辅助 -----------------------------


def _now() -> str:
    return iso_utc(datetime.now(timezone.utc))


def _open_db(path: str | Path):
    conn = db_mod.connect(path)
    db_mod.init_db(conn, now_iso=_now())
    return conn


def _cfg(args) -> dict:
    return load_config(getattr(args, "config", None))


def _tz(args, cfg: dict):
    text = getattr(args, "tz", None) or cfg.get("timezone_offset") or "+08:00"
    tz = parse_tz_offset(text)
    return tz, text


def _ensure_raw_bootstrapped(raw_root: str | Path, legacy_root: str | Path = LEGACY_ARCHIVE_ROOT) -> None:
    """默认 raw 目录为空且存在旧版归档时，把旧版归档原样拷贝到新布局。"""
    if ingest_mod.list_raw_days(raw_root):
        return
    if Path(raw_root).resolve() == DEFAULT_RAW_ROOT.resolve() and Path(legacy_root).exists():
        ingest_mod.migrate_legacy_archive(legacy_root, raw_root)


def _resolve_project(args, conn) -> tuple[str, Path, dict]:
    pid = args.project
    row = conn.execute("SELECT * FROM project WHERE id = ?", (pid,)).fetchone()
    if row:
        edl_path = Path(row["edl_path"])
    else:
        edl_path = Path(args.projects_dir) / pid / "edl.json"
    if not edl_path.exists():
        raise SnowboardError(f"项目不存在：{pid}（找不到 {edl_path}；先运行 select）")
    edl = load_edl(edl_path)
    return pid, edl_path, edl


def _upsert_project(conn, pid: str, date: str, preset: str, edl_path: Path, digest: str,
                    state: str, *, progress: float = 0.0, error: Optional[str] = None,
                    outputs: Optional[list[str]] = None, now: Optional[str] = None) -> None:
    now = now or _now()
    with conn:
        conn.execute(
            """INSERT INTO project(id, date, preset, edl_path, input_hash, state, progress, error,
                                   output_paths_json, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET
                 date=excluded.date, preset=excluded.preset, edl_path=excluded.edl_path,
                 input_hash=excluded.input_hash, state=excluded.state, progress=excluded.progress,
                 error=excluded.error, output_paths_json=excluded.output_paths_json,
                 updated_at=excluded.updated_at""",
            (pid, date, preset, str(edl_path), digest, state, progress, error,
             json.dumps(outputs or [], ensure_ascii=False), now, now),
        )


# ----------------------------- archive -----------------------------


def cmd_archive(args) -> int:
    cfg = _cfg(args)
    tz, tz_text = _tz(args, cfg)
    raw_root = Path(args.raw_root)
    _ensure_raw_bootstrapped(raw_root)
    date = args.date
    raw_dir = raw_root / date
    if args.from_json:
        src = Path(args.from_json)
        raw_dir.mkdir(parents=True, exist_ok=True)
        day_file = raw_dir / "day.json"
        if src.is_dir():
            cand = src / "day.json"
            if not cand.exists():
                raise SnowboardError(f"{src} 下没有 day.json")
            if cand.resolve() != day_file.resolve():
                shutil.copyfile(cand, day_file)
            runs_src = src / "runs"
            if runs_src.is_dir():
                (raw_dir / "runs").mkdir(exist_ok=True)
                for f in runs_src.glob("*.json"):
                    shutil.copyfile(f, raw_dir / "runs" / f.name)
        elif src.is_file():
            if src.resolve() != day_file.resolve():
                shutil.copyfile(src, day_file)
        else:
            raise SnowboardError(f"--from-json 路径不存在：{src}")
    if not ingest_mod.raw_day_path(raw_root, date).exists():
        raise SnowboardError(
            f"未找到 {date} 的原始归档：{ingest_mod.raw_day_path(raw_root, date)}。"
            "本会话未接入 Heygo MCP 实时拉取（不虚构接口）；"
            "请用 --from-json 导入 get_day 原始 JSON，或先运行 ingest 把已有 data/heygo 归档迁移过来。"
        )
    conn = _open_db(args.db)
    try:
        summary = ingest_mod.ingest_day(conn, raw_root, date, timezone_label=tz_text)
    finally:
        conn.close()
    print(f"[archive] {date}: 已入库（离线 JSON 归档，未联网）")
    print(f"  runs={summary['runs']}  details={summary['details']}  segments={summary['segments']}")
    print(f"  raw={ingest_mod.raw_day_path(raw_root, date)}  sha256={summary['raw_sha256'][:16]}…")
    return 0


# ----------------------------- ingest -----------------------------


def cmd_ingest(args) -> int:
    cfg = _cfg(args)
    tz, tz_text = _tz(args, cfg)
    raw_root = Path(args.heygo_json or DEFAULT_RAW_ROOT)
    _ensure_raw_bootstrapped(raw_root)
    conn = _open_db(args.db)
    try:
        media: Optional[Path] = None
        if not args.heygo_only:
            media = Path(args.media) if args.media else Path(DEFAULT_MEDIA)
            if args.media and not media.exists():
                raise SnowboardError(f"素材目录不存在：{media}")
        days = ingest_mod.ingest_all(conn, raw_root, timezone_label=tz_text)
        print(f"[ingest] Heygo 原始归档 → {args.db}")
        print(f"  raw_root={raw_root}")
        print(f"  days={len(days)}  runs={sum(d['runs'] for d in days)}  "
              f"details={sum(d['details'] for d in days)}  segments={sum(d['segments'] for d in days)}")
        if media is not None and media.exists():
            results = assets_mod.index_media(conn, media, tz=tz, tz_source=f"config:{tz_text}")
            print(f"[ingest] 素材索引 → {media}（{len(results)} 个文件）")
            for rec in results:
                dur = f"{rec['duration_ms'] / 1000:.1f}s" if rec["duration_ms"] is not None else "?"
                wh = f"{rec['width']}x{rec['height']}" if rec.get("width") else "?"
                print(f"  {rec['asset_id']}  {rec['kind']:4s}  {Path(rec['path']).name}  "
                      f"start={rec['start_local'] or '未知'} ({rec['start_source']}, tz={rec['tz_source']})  "
                      f"dur={dur}  {wh}  fps={rec['fps']}")
                for w in (rec.get("probe") or {}).get("warnings") or []:
                    print(f"      ! {w}")
        elif media is not None:
            print(f"[ingest] 素材目录不存在，跳过：{media}")
    finally:
        conn.close()
    return 0


# ----------------------------- sync -----------------------------


def _parse_anchor(text: str) -> sync_mod.Anchor:
    if "@" not in text:
        raise SnowboardError(f"--anchor 格式应为 VIDEO_S@ISO时间，例如 105@2026-12-15T12:20:15+08:00，得到 {text!r}")
    v, t = text.split("@", 1)
    try:
        video_s = float(v)
    except ValueError as exc:
        raise SnowboardError(f"--anchor 视频秒数不是数字：{v!r}") from exc
    try:
        dt = parse_aware(t)
    except ValueError as exc:
        raise SnowboardError(f"--anchor 时间必须带时区：{t!r}") from exc
    return sync_mod.Anchor(video_s=video_s, heygo_time=dt)


def cmd_sync(args) -> int:
    cfg = _cfg(args)
    conn = _open_db(args.db)
    try:
        windows = sync_mod.asset_windows_from_db(conn)
        if not windows:
            raise SnowboardError("素材库为空：先运行 ingest --media <素材目录> 建立索引（需要素材有可确定的开拍时间）")
        date = args.date
        base = None
        if args.camera_start:
            base = parse_aware(args.camera_start)
        if args.anchor:
            if base is None:
                base = min(w.camera_start for w in windows)
            anchors = [_parse_anchor(a) for a in args.anchor]
            calib = sync_mod.compute_calibration(base, anchors)
        elif args.offset_ms is not None:
            if base is None:
                base = min(w.camera_start for w in windows)
            calib = sync_mod.Calibration(
                offset_ms=float(args.offset_ms), drift=float(args.drift or 0.0),
                residual_ms=0.0, confidence="manual", ref_camera_utc=iso_utc(base), anchors=[],
            )
        else:
            calib = sync_mod.load_latest_calibration(conn, date)
            if calib is None:
                ref = base or min(w.camera_start for w in windows)
                calib = sync_mod.Calibration(offset_ms=0.0, drift=0.0, residual_ms=0.0,
                                             confidence="uncalibrated", ref_camera_utc=iso_utc(ref), anchors=[])
                print("[sync] 未找到已保存的校准，按 delta=0 试算（未校准）。")
        if args.save:
            version = sync_mod.save_calibration(conn, date, calib)
            print(f"[sync] 已保存校准 version={version}（session={date}）")
        print(f"[sync] {date} 校准：offset_ms={calib.offset_ms:+.1f}  drift={calib.drift:g}  "
              f"residual_ms={calib.residual_ms:.1f}  confidence={calib.confidence}")
        runs = conn.execute("SELECT * FROM run WHERE day_id=? ORDER BY run_index", (date,)).fetchall()
        counts = {"full": 0, "partial": 0, "none": 0, "conflict": 0}
        any_seg = False
        for run in runs:
            segs = load_segments(conn, run["run_id"])
            for seg in segs:
                any_seg = True
                mp = sync_mod.map_interval(seg.start, seg.end, calib, windows)
                counts[mp.status] = counts.get(mp.status, 0) + 1
                pieces = ", ".join(
                    f"{p.asset_id}[{p.video_in_s:.2f}–{p.video_out_s:.2f}s]" for p in mp.pieces
                ) or "-"
                print(f"  第{run['run_index']}趟 段{seg.idx + 1} [{seg.start_local[11:19]} → "
                      f"{seg.end_local[11:19]}]  {mp.status:8s}  素材: {pieces}")
                for w in mp.warnings:
                    print(f"      ! {w}")
        if not any_seg:
            print("  （当天没有带 get_run 明细的分段）")
        print(f"[sync] 汇总：full={counts['full']} partial={counts['partial']} none={counts['none']} conflict={counts['conflict']}")
    finally:
        conn.close()
    return 0


# ----------------------------- select / preview -----------------------------


def cmd_select(args) -> int:
    cfg = _cfg(args)
    conn = _open_db(args.db)
    try:
        rate = float(args.slowmo) if args.slowmo else 1.0
        view_override = _parse_view_arg(args.view) if args.view else None
        auto_frame = False if args.no_auto_frame else None
        if args.all_runs:
            edl = build_edl(conn, date=args.date, preset_name=args.preset, cfg=cfg,
                            run_id=args.run_id, run_index=args.run_index, sort=args.sort,
                            playback_rate=rate, prefer_proxy=bool(args.proxy), all_runs=True,
                            auto_frame=auto_frame, view_override=view_override)
            pid = args.project or f"{args.date}-day-{args.preset}"
        else:
            run = find_run(conn, args.date, run_id=args.run_id, run_index=args.run_index)
            edl = build_edl(conn, date=args.date, preset_name=args.preset, cfg=cfg,
                            run_id=args.run_id, run_index=int(run["run_index"]), sort=args.sort,
                            playback_rate=rate, prefer_proxy=bool(args.proxy),
                            auto_frame=auto_frame, view_override=view_override)
            pid = args.project or f"{args.date}-r{int(run['run_index']):02d}-{args.preset}"
        pdir = Path(args.projects_dir) / pid
        p = save_edl(edl, pdir)
        digest = input_hash(edl)
        _upsert_project(conn, pid, args.date, args.preset, p, digest, "needs_review")
        with conn:
            for rid in sorted({c["run_id"] for c in edl["clips"]}):
                conn.execute("DELETE FROM candidate WHERE segment_key LIKE ?", (f"{rid}:%",))
            for c in edl["clips"]:
                conn.execute(
                    """INSERT INTO candidate(segment_key, asset_id, in_ms, out_ms, purpose, score,
                                             evidence_json, status)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (f"{c['run_id']}:{c['segment_index']}", c["asset_id"],
                     int(round(c["source_in_s"] * 1000)), int(round(c["source_out_s"] * 1000)),
                     f"{args.preset}:{edl['selection']['sort']}", c["candidate_score"],
                     json.dumps(c["evidence"], ensure_ascii=False), c["review_status"]),
                )
        print(f"[select] 项目 {pid}  → {p}")
        print(f"  预设={args.preset}  画布={edl['canvas']['width']}x{edl['canvas']['height']}@{edl['canvas']['fps']}  "
              f"目标={edl['selection']['target_duration_s']}s  实际={edl['selection']['achieved_duration_s']}s  "
              f"候选池={edl['selection']['pool_size']}({edl['selection']['normalization_scope']})  "
              f"排序={edl['selection']['sort']}  playback_rate={edl['selection'].get('playback_rate', 1.0)}")
        for c in edl["clips"]:
            hud = c["hud"]
            print(f"  {c['clip_id']}  @{c['timeline_in_s']:6.2f}s  源[{c['source_in_s']:.2f}→{c['source_out_s']:.2f}]s  "
                  f"score={c['candidate_score']:.3f}  IQ={hud.get('iq')}  刃={hud.get('max_edge_angle_deg')}°  "
                  f"速={hud.get('max_speed_kmh')}  asset={c['asset_id']}  [{c['mapping_status']}]  "
                  f"取景={_view_summary(c.get('view'))}")
        for w in edl.get("warnings") or []:
            print(f"  ! {w}")
    finally:
        conn.close()
    return 0


def _parse_view_arg(text: str) -> dict:
    """解析 --view "yaw,pitch,fov"。"""
    parts = [p.strip() for p in str(text).replace("/", ",").split(",")]
    if len(parts) != 3:
        raise SnowboardError(f"--view 需要 yaw,pitch,fov 三个数字（当前 {text!r}）")
    try:
        yaw, pitch, fov = (float(x) for x in parts)
    except ValueError as exc:
        raise SnowboardError(f"--view 含非数字：{text!r}") from exc
    if not (20 <= fov <= 170):
        raise SnowboardError(f"--view 的 fov 必须在 20–170 之间（当前 {fov}）")
    return {"yaw": yaw, "pitch": pitch, "fov": fov}


def _view_summary(view) -> str:
    """一句话描述 clip 的取景（静态或自动跟踪）。"""
    if not isinstance(view, dict) or not view:
        return "默认"
    keys = view.get("keys")
    if keys:
        yaws = [float(k.get("yaw", 0.0)) for k in keys]
        pitches = [float(k.get("pitch", 0.0)) for k in keys]
        cov = view.get("rider_coverage")
        cov_s = f" 骑手检出={cov}" if cov is not None else ""
        return (f"自动跟踪 keys={len(keys)} yaw {yaws[0]:.0f}→{yaws[-1]:.0f}° "
                f"pitch {pitches[0]:.0f}→{pitches[-1]:.0f}° fov={view.get('fov')}{cov_s}")
    return f"静态 yaw={view.get('yaw')} pitch={view.get('pitch')} fov={view.get('fov')}"


def _print_edl_preview(edl: dict) -> None:
    print(f"  日期={edl['date']}  预设={edl['preset']}  画布={edl['canvas']['width']}x{edl['canvas']['height']}@{edl['canvas']['fps']}")
    print(f"  实际时长={edl['selection'].get('achieved_duration_s')}s（目标 {edl['selection'].get('target_duration_s')}s）"
          f"  排序={edl['selection'].get('sort')}  归一化={edl['selection'].get('normalization_scope')}")
    cal = edl.get("calibration") or {}
    print(f"  校准：offset_ms={cal.get('offset_ms')}  drift={cal.get('drift')}  confidence={cal.get('confidence')}")
    for c in edl["clips"]:
        hud = c["hud"]
        print(f"  {c['clip_id']}  timeline@{c['timeline_in_s']:6.2f}s  source[{c['source_in_s']}→{c['source_out_s']}]s  "
              f"playback_rate={c['playback_rate']}  HUD: IQ={hud.get('iq')} 刃={hud.get('max_edge_angle_deg')}° "
              f"速={hud.get('max_speed_kmh')} km/h 弯={hud.get('turn_count')}  review={c.get('review_status')}  "
              f"取景={_view_summary(c.get('view'))}")
    for w in edl.get("warnings") or []:
        print(f"  ! {w}")


def cmd_frames(args) -> int:
    cfg = _cfg(args)
    hud_cfg = cfg.get("hud") or {}
    conn = _open_db(args.db)
    try:
        pid, p, edl = _resolve_project(args, conn)
        out_dir = Path(args.out_dir) if args.out_dir else (
            Path(args.output_root) / edl["date"] / "frames" / pid
        )
        times = None
        if args.times:
            try:
                times = [float(x) for x in str(args.times).split(",") if x.strip() != ""]
            except ValueError as exc:
                raise SnowboardError(f"--times 需为逗号分隔的秒数（当前 {args.times!r}）") from exc
        fractions = tuple(float(x) for x in str(args.fractions).split(",")) if args.fractions else (0.2, 0.5, 0.8)
        from .frames import generate_frames

        res = generate_frames(
            edl, out_dir, conn=conn, project_dir=p.parent, source_root=args.source_root,
            times=times, fractions=fractions, hud_enabled=not args.no_hud,
            font=args.font or hud_cfg.get("font"), watermark=args.watermark,
            safe_top=int(hud_cfg.get("safe_margin_top", 190)),
            safe_x=int(hud_cfg.get("safe_margin_x", 84)),
            safe_bottom=int(hud_cfg.get("safe_margin_bottom", 430)),
            ffmpeg=args.ffmpeg, osv_python=args.osv_python, osv_seam=args.osv_seam,
            osv_stabilize=args.osv_stabilize, osv_timeout=float(args.osv_timeout),
            make_sheet=not args.no_sheet,
        )
        print(f"[frames] 项目 {pid}：生成 {len(res['frames'])} 张关键帧 → {res['out_dir']}")
        for r in res["records"]:
            v = r.get("view") or {}
            vs = (f"tracked yaw={v.get('yaw')} pitch={v.get('pitch')} fov={v.get('fov')}"
                  if v.get("auto") else f"static yaw={v.get('yaw')} pitch={v.get('pitch')} fov={v.get('fov')}")
            print(f"  {Path(r['file']).name}  clip@{r['t_clip_s']:.1f}s  src@{r['t_source_s']:.2f}s  {vs}")
        if res.get("sheet"):
            print(f"  对照拼图：{res['sheet']}")
        print(f"  清单：{res['manifest']}（这只是静帧确认，未渲染视频）")
    finally:
        conn.close()
    return 0


def cmd_preview(args) -> int:
    conn = _open_db(args.db)
    try:
        pid, p, edl = _resolve_project(args, conn)
        print(f"[preview] 项目 {pid}  → {p}")
        _print_edl_preview(edl)
        if args.commands:
            print("[preview] ffmpeg 命令（dry-run，不落盘）：")
            res = render_edl(edl, Path(args.output) if args.output else Path("<out.mp4>"), dry_run=True,
                             conn=conn, project_dir=p.parent, source_root=args.source_root,
                             hud_enabled=not args.no_hud, font=args.font,
                             video_codec=args.codec, crf=args.crf, preset=args.preset_ff,
                             watermark=args.watermark)
            for i, cmd in enumerate(res.commands):
                print(f"  [{i}] " + " ".join(f'"{x}"' if " " in x else x for x in cmd))
    finally:
        conn.close()
    return 0


# ----------------------------- adjust / confirm（M3 人工修剪与确认） -----------------------------


def cmd_adjust(args) -> int:
    conn = _open_db(args.db)
    try:
        pid, p, edl = _resolve_project(args, conn)
        clip = next((c for c in edl["clips"] if c.get("clip_id") == args.clip), None)
        if clip is None:
            ids = ", ".join(str(c.get("clip_id")) for c in edl["clips"])
            raise SnowboardError(f"片段 {args.clip!r} 不在项目 {pid} 中（可选：{ids}）")
        changed: list[str] = []
        if args.source_in is not None:
            clip["source_in_s"] = round(float(args.source_in), 3)
            changed.append("source_in_s")
        if args.source_out is not None:
            clip["source_out_s"] = round(float(args.source_out), 3)
            changed.append("source_out_s")
        if args.playback_rate is not None:
            clip["playback_rate"] = float(args.playback_rate)
            changed.append("playback_rate")
        if not changed and args.move_to is None:
            raise SnowboardError("没有要修改的字段（用 --source-in / --source-out / --playback-rate / --move-to）")
        if clip["source_in_s"] < 0 or clip["source_out_s"] <= clip["source_in_s"]:
            raise SnowboardError(f"无效区间：{clip['source_in_s']} → {clip['source_out_s']}")
        clip["review_status"] = "adjusted"
        if not (0.5 <= float(clip["playback_rate"]) <= 2.0):
            raise SnowboardError("playback_rate 必须在 0.5–2.0 之间")
        if args.move_to is not None:
            idx = int(args.move_to)
            edl["clips"].remove(clip)
            if not (0 <= idx <= len(edl["clips"])):
                raise SnowboardError("--move-to 越界")
            edl["clips"].insert(idx, clip)
        # 改了源区间且该片段是自动跟踪取景 → 按新区间重算骑手关键帧（失败保留原 keys）
        if ("source_in_s" in changed or "source_out_s" in changed) and isinstance(clip.get("view"), dict) and clip["view"].get("auto"):
            row = conn.execute("SELECT path FROM asset WHERE asset_id = ?", (clip["asset_id"],)).fetchone()
            if row is not None and row["path"]:
                from .edl import _resolve_clip_view
                view, vwarn = _resolve_clip_view(
                    _cfg(args), asset_path=row["path"], src_in=clip["source_in_s"],
                    src_out=clip["source_out_s"], canvas=edl["canvas"],
                    auto_frame=True, view_override=None,
                )
                if view.get("keys"):
                    clip["view"] = view
                    print(f"  [adjust] 已按新源区间重新跟踪骑手取景（{_view_summary(view)}）")
                elif vwarn:
                    print(f"  ! 取景未更新：{vwarn}")
            # 没重算成功也要保证旧 keys 不越界：裁掉超出新区间的关键帧（之后保持最后一帧取景）
            dur_new = float(clip["source_out_s"]) - float(clip["source_in_s"])
            old_keys = clip["view"].get("keys") or []
            kept = [k for k in old_keys if isinstance(k, dict) and float(k.get("t", 0.0)) <= dur_new + 1e-6]
            if kept and len(kept) != len(old_keys):
                clip["view"]["keys"] = kept
        recompute_timeline(edl)
        errs = validate_edl(edl)
        if errs:
            raise SnowboardError("调整后的 EDL 校验失败：" + "；".join(errs))
        save_edl(edl, p.parent)
        _upsert_project(conn, pid, edl["date"], edl["preset"], p, input_hash(edl), "needs_review")
        dur = (clip["source_out_s"] - clip["source_in_s"]) / float(clip["playback_rate"])
        print(f"[adjust] {pid} / {clip['clip_id']} 已更新：源[{clip['source_in_s']}→{clip['source_out_s']}]s  "
              f"rate={clip['playback_rate']}  时长={dur:.2f}s  review=adjusted")
        print(f"  片段总时长={edl['selection']['achieved_duration_s']}s（目标 {edl['selection'].get('target_duration_s')}s）")
    finally:
        conn.close()
    return 0


def cmd_confirm(args) -> int:
    conn = _open_db(args.db)
    try:
        pid, p, edl = _resolve_project(args, conn)
        n = 0
        for c in edl["clips"]:
            if args.clip and c.get("clip_id") != args.clip:
                continue
            c["review_status"] = "confirmed"
            n += 1
        if n == 0:
            raise SnowboardError(f"项目 {pid} 中没有片段 {args.clip!r}")
        save_edl(edl, p.parent)
        _upsert_project(conn, pid, edl["date"], edl["preset"], p, input_hash(edl), "needs_review")
        left = sum(1 for c in edl["clips"] if c.get("review_status") != "confirmed")
        print(f"[confirm] {pid}: 已确认 {n} 段；仍待确认 {left} 段")
    finally:
        conn.close()
    return 0


# ----------------------------- render -----------------------------


def cmd_render(args) -> int:
    cfg = _cfg(args)
    hud_cfg = cfg.get("hud") or {}
    conn = _open_db(args.db)
    try:
        pid, p, edl = _resolve_project(args, conn)
        out = Path(args.out) if args.out else (
            Path(args.output_root) / edl["date"] / f"{pid}{'-cards' if args.bookends else ''}.mp4"
        )
        digest = input_hash(edl)
        render_opts = {
            "codec": args.codec, "crf": args.crf, "preset": args.preset_ff,
            "hud": not args.no_hud, "font": args.font, "watermark": args.watermark,
            "bookends": bool(args.bookends), "opening_s": args.opening_s, "ending_s": args.ending_s,
            "hud_safe_top": int(hud_cfg.get("safe_margin_top", 190)),
            "hud_safe_x": int(hud_cfg.get("safe_margin_x", 84)),
            "hud_safe_bottom": int(hud_cfg.get("safe_margin_bottom", 430)),
            "source_root": str(args.source_root or ""), "out": str(out.resolve()),
        }
        cache_key = render_cache_key(edl, render_opts)
        state_file = p.parent / "render_state.json"
        if not args.dry_run and not args.force and state_file.exists():
            try:
                st = json.loads(state_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                st = {}
            cached_out = Path(str(st.get("out_path") or ""))
            if st.get("cache_key") == cache_key and cached_out.exists() and cached_out.stat().st_size > 0:
                print(f"[render] 复用已有产物（缓存命中，--force 可强制重渲染）：{cached_out}")
                print(f"  key={cache_key[:16]}…  duration={st.get('duration_s')}s  size={st.get('size_bytes')}")
                _upsert_project(conn, pid, edl["date"], edl["preset"], p, digest, "done",
                                progress=1.0, outputs=[str(cached_out)])
                return 0
        _upsert_project(conn, pid, edl["date"], edl["preset"], p, digest, "rendering", progress=0.1)
        try:
            res = render_edl(
                edl, out, conn=None if args.no_db_sources else conn, project_dir=p.parent,
                source_root=args.source_root, ffmpeg=args.ffmpeg, hud_enabled=not args.no_hud,
                font=args.font, crf=args.crf, preset=args.preset_ff, video_codec=args.codec,
                dry_run=args.dry_run, watermark=args.watermark, bookends=args.bookends,
                opening_s=args.opening_s, ending_s=args.ending_s,
                hud_safe_top=render_opts["hud_safe_top"], hud_safe_x=render_opts["hud_safe_x"],
                hud_safe_bottom=render_opts["hud_safe_bottom"],
            )
        except SnowboardError as exc:
            _upsert_project(conn, pid, edl["date"], edl["preset"], p, digest, "failed", error=str(exc))
            raise
        if args.dry_run:
            print(f"[render] dry-run：{len(res.commands)} 条命令（不落盘）")
            for i, cmd in enumerate(res.commands):
                print(f"  [{i}] " + " ".join(f'"{x}"' if " " in x else x for x in cmd))
            _upsert_project(conn, pid, edl["date"], edl["preset"], p, digest, "needs_review")
            return 0
        _upsert_project(conn, pid, edl["date"], edl["preset"], p, digest, "done", progress=1.0,
                        outputs=[res.out_path])
        state_file.write_text(json.dumps({
            "cache_key": cache_key, "out_path": res.out_path, "duration_s": res.duration_s,
            "expected_duration_s": res.expected_duration_s, "size_bytes": res.size_bytes,
            "width": res.width, "height": res.height, "fps": res.fps, "verified": res.verified,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[render] 成片：{res.out_path}")
        print(f"  clips={res.clips}  期望时长={res.expected_duration_s}s  实际={res.duration_s}s  "
              f"{res.width}x{res.height}@{res.fps}  {res.video_codec}/{res.audio_codec}  "
              f"size={res.size_bytes}  verified={res.verified}")
        for w in res.warnings:
            print(f"  ! {w}")
    finally:
        conn.close()
    return 0


# ----------------------------- recap（M3：模板报告 + 海报） -----------------------------


def cmd_recap(args) -> int:
    conn = _open_db(args.db)
    try:
        out_dir = Path(args.out_dir) if args.out_dir else Path(DEFAULT_OUTPUT)
        recap = recap_mod.write_recap(conn, args.date, out_dir, photo=args.photo)
        f = recap["facts"]
        arts = recap["artifacts"]
        print(f"[recap] {args.date} 离线模板复盘（0 次 LLM 调用）")
        print(f"  概览：{f['run_count']} 趟 · {f['total_distance_km']} km · 最佳 IQ {f['best_iq']} · "
              f"最高速 {f['max_speed_kmh']} km/h · 最大立刃 {f['max_edge_angle_deg']}°")
        print(f"  报告：{arts['report_md']}")
        print(f"  海报：{arts['poster_png']}（1080×1920，{'已替换照片' if args.photo else '默认照片占位区'}）")
        print(f"  数据：{arts['json']}")
    finally:
        conn.close()
    return 0


# ----------------------------- demo -----------------------------


def _make_synthetic_source(path: Path, duration_s: float = 180.0) -> None:
    """生成明确标记的合成竖屏测试素材（1080×1920@30 testsrc2 + 正弦音）。"""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SnowboardError("找不到 ffmpeg，无法生成合成测试素材")
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"testsrc2=size=1080x1920:rate=30:duration={duration_s}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration_s}",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k", "-shortest", str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, check=False)
    if proc.returncode != 0:
        raise SnowboardError(f"合成测试素材生成失败：{(proc.stderr or '')[-500:]}")


def cmd_demo(args) -> int:
    cfg = _cfg(args)
    tz, tz_text = _tz(args, cfg)
    base = Path(args.out_dir).resolve()
    media_dir = base / "media"
    db_path = base / "catalog.sqlite"
    projects_dir = base / "projects"
    output_dir = base / "output"
    for d in (media_dir, projects_dir, output_dir):
        d.mkdir(parents=True, exist_ok=True)
    source = media_dir / "CAM_20261215121830_0001_D.test.mp4"
    if args.regenerate or not source.exists():
        print(f"[demo] 生成合成竖屏测试素材（明确标记：非真实滑雪画面）：{source}")
        _make_synthetic_source(source, duration_s=180.0)
    else:
        print(f"[demo] 复用已有合成测试素材：{source}")

    if db_path.exists():
        db_path.unlink()
    conn = _open_db(db_path)
    try:
        ingest_mod.ingest_all(conn, DEFAULT_RAW_ROOT, timezone_label=tz_text)
        recs = assets_mod.index_media(conn, media_dir, tz=tz, tz_source=f"demo:{tz_text}")
        rec = recs[0]
        print(f"[demo] 素材索引：{rec['asset_id']}  start={rec['start_local']} ({rec['start_source']})  "
              f"dur={rec['duration_ms'] / 1000:.1f}s  {rec['width']}x{rec['height']}@{rec['fps']}")
        edl = build_edl(conn, date="2026-12-15", preset_name=args.preset, cfg=cfg, run_index=7)
        pid = f"demo-2026-12-15-r07-{args.preset}"
        p = save_edl(edl, projects_dir / pid)
        _upsert_project(conn, pid, "2026-12-15", args.preset, p, input_hash(edl), "needs_review")
        print(f"[demo] EDL：{p}")
        _print_edl_preview(edl)
        hud_cfg = cfg.get("hud") or {}
        suffix = "-cards" if args.bookends else ""
        out = output_dir / "2026-12-15" / f"{pid}{suffix}.mp4"
        res = render_edl(
            edl, out, conn=conn, project_dir=p.parent, font=args.font,
            crf=args.crf, preset=args.preset_ff, video_codec=args.codec,
            watermark="合成测试素材 · 非真实滑雪画面",
            bookends=args.bookends, opening_s=args.opening_s, ending_s=args.ending_s,
            hud_safe_top=int(hud_cfg.get("safe_margin_top", 190)),
            hud_safe_x=int(hud_cfg.get("safe_margin_x", 84)),
            hud_safe_bottom=int(hud_cfg.get("safe_margin_bottom", 430)),
        )
        _upsert_project(conn, pid, "2026-12-15", args.preset, p, input_hash(edl), "done",
                        progress=1.0, outputs=[res.out_path])
        print(f"[demo] 成片：{res.out_path}")
        print(f"  clips={res.clips}  期望={res.expected_duration_s}s  实际={res.duration_s}s  "
              f"{res.width}x{res.height}@{res.fps}  {res.video_codec}/{res.audio_codec}  verified={res.verified}")
        for w in res.warnings:
            print(f"  ! {w}")
        if not args.no_recap:
            recap = recap_mod.write_recap(conn, "2026-12-15", base / "recap")
            print(f"[demo] 复盘报告：{recap['artifacts']['report_md']}")
            print(f"[demo] 复盘海报：{recap['artifacts']['poster_png']}")
        print("[demo] 提示：这是用合成测试视频验证的渲染链路，不是真实滑雪成片。")
    finally:
        conn.close()
    return 0


# ----------------------------- 参数解析 -----------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m snowboard", description="Snowboard AI Studio v1.0 CLI（M1/M2）")
    p.add_argument("--version", action="version", version=f"snowboard {__version__}")
    p.add_argument("--config", default=str(DEFAULT_CONFIG), help="配置文件（默认 configs/presets.json）")
    p.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 目录（默认 data/catalog.sqlite）")
    sub = p.add_subparsers(dest="command", required=True)

    a = sub.add_parser("archive", help="归档/入库某天 Heygo JSON（离线导入）")
    a.add_argument("--date", required=True)
    a.add_argument("--from-json", help="get_day JSON 文件，或包含 day.json(/runs) 的目录")
    a.add_argument("--raw-root", default=str(DEFAULT_RAW_ROOT))
    a.add_argument("--tz", help="时区偏移（默认取配置 +08:00）")
    a.set_defaults(func=cmd_archive)

    i = sub.add_parser("ingest", help="Heygo 原始归档 + 素材目录 → SQLite")
    i.add_argument("--heygo-json", default=str(DEFAULT_RAW_ROOT), help="原始归档根目录（默认 data/raw/heygo）")
    i.add_argument("--media", help="素材目录（OSV / 已导出 MP4 / LRF）")
    i.add_argument("--tz", help="时区偏移（默认取配置）")
    i.add_argument("--heygo-only", action="store_true", help="只入库 Heygo 归档，不扫素材")
    i.set_defaults(func=cmd_ingest)

    s = sub.add_parser("sync", help="校准并查看分段 ↔ 素材的时间映射")
    s.add_argument("--date", required=True)
    s.add_argument("--anchor", action="append", help="VIDEO_S@ISO时间（可重复）")
    s.add_argument("--offset-ms", type=float, help="直接指定 delta（毫秒）")
    s.add_argument("--drift", type=float, help="线性漂移系数 k（配合 --offset-ms）")
    s.add_argument("--camera-start", help="锚点所相对素材的相机开拍时间（带时区）")
    s.add_argument("--save", action="store_true", help="保存为当日校准")
    s.add_argument("--tz", help="时区偏移（默认取配置）")
    s.set_defaults(func=cmd_sync)

    sel = sub.add_parser("select", help="生成候选 EDL v1")
    sel.add_argument("--date", required=True)
    sel.add_argument("--preset", default="tiktok_30s")
    sel.add_argument("--run-index", type=int)
    sel.add_argument("--run-id")
    sel.add_argument("--project", help="项目 id（默认 <date>-r<趟>-<preset>）")
    sel.add_argument("--sort", choices=["score", "chronological"], default=None,
                     help="默认取 preset 的 sort（多为 score；review_90s 为 chronological）")
    sel.add_argument("--all-runs", action="store_true", help="跨当天所有趟选片（雪日集锦）")
    sel.add_argument("--view", help='强制静态取景 "yaw,pitch,fov"（默认：OSV 素材自动跟踪骑手）')
    sel.add_argument("--no-auto-frame", action="store_true", help="关闭 OSV 自动取景，用配置里的静态取景")
    sel.add_argument("--slowmo", type=float, help="慢放倍率（0.5–1.0，例如 0.6 表示 0.6 倍速）")
    sel.add_argument("--proxy", action="store_true", help="使用 LRF 低清代理素材（快速预览/校时；成片勿用）")
    sel.add_argument("--projects-dir", default=str(DEFAULT_PROJECTS))
    sel.set_defaults(func=cmd_select)

    pv = sub.add_parser("preview", help="查看项目 EDL 摘要 / dry-run 命令")
    pv.add_argument("--project", required=True)
    pv.add_argument("--projects-dir", default=str(DEFAULT_PROJECTS))
    pv.add_argument("--source-root")
    pv.add_argument("--commands", action="store_true", help="打印 ffmpeg dry-run 命令")
    pv.add_argument("--output")
    pv.add_argument("--no-hud", action="store_true")
    pv.add_argument("--font")
    pv.add_argument("--codec", default="libx264")
    pv.add_argument("--crf", type=int, default=20)
    pv.add_argument("--preset-ff", default="veryfast")
    pv.add_argument("--watermark")
    pv.set_defaults(func=cmd_preview)

    r = sub.add_parser("render", help="按项目 EDL 渲染竖屏成片")
    r.add_argument("--project", required=True)
    r.add_argument("--offline", action="store_true", help="离线模式（默认即离线，无任何网络调用）")
    r.add_argument("--out")
    r.add_argument("--output-root", default=str(DEFAULT_OUTPUT))
    r.add_argument("--projects-dir", default=str(DEFAULT_PROJECTS))
    r.add_argument("--source-root")
    r.add_argument("--ffmpeg", default="ffmpeg")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--no-hud", action="store_true")
    r.add_argument("--no-db-sources", action="store_true", help="不按 DB 里的 asset 路径找素材，只用 --source-root")
    r.add_argument("--font")
    r.add_argument("--codec", default="libx264")
    r.add_argument("--crf", type=int, default=20)
    r.add_argument("--preset-ff", default="veryfast")
    r.add_argument("--watermark")
    r.add_argument("--bookends", action="store_true", help="加片头卡 + 片尾雪日数据卡")
    r.add_argument("--opening-s", type=float, default=1.2)
    r.add_argument("--ending-s", type=float, default=2.0)
    r.add_argument("--force", action="store_true", help="忽略渲染缓存强制重渲染")
    r.set_defaults(func=cmd_render)

    adj = sub.add_parser("adjust", help="人工修剪片段入出点 / 倍速 / 顺序")
    adj.add_argument("--project", required=True)
    adj.add_argument("--clip", required=True, help="clip_id，例如 2026-12-15-r07-s02")
    adj.add_argument("--source-in", type=float)
    adj.add_argument("--source-out", type=float)
    adj.add_argument("--playback-rate", type=float)
    adj.add_argument("--move-to", type=int, help="把该片段移到指定下标（0 起）")
    adj.add_argument("--projects-dir", default=str(DEFAULT_PROJECTS))
    adj.set_defaults(func=cmd_adjust)

    cf = sub.add_parser("confirm", help="确认片段（review_status=confirmed）")
    cf.add_argument("--project", required=True)
    cf.add_argument("--clip", help="只确认指定 clip_id（缺省全部）")
    cf.add_argument("--projects-dir", default=str(DEFAULT_PROJECTS))
    cf.set_defaults(func=cmd_confirm)

    fr = sub.add_parser("frames", help="生成关键帧确认图（带 HUD 的静帧 + 拼图，不渲染视频）")
    fr.add_argument("--project", required=True)
    fr.add_argument("--times", help="片段内时间（秒，逗号分隔），如 1.5,5,8.5；默认按 --fractions")
    fr.add_argument("--fractions", default="0.2,0.5,0.8", help="按片段时长比例取帧（默认 0.2,0.5,0.8）")
    fr.add_argument("--out-dir", help="输出目录（默认 output/<date>/frames/<project>）")
    fr.add_argument("--no-hud", action="store_true")
    fr.add_argument("--no-sheet", action="store_true", help="不合并对照拼图")
    fr.add_argument("--font")
    fr.add_argument("--watermark")
    fr.add_argument("--ffmpeg", default="ffmpeg")
    fr.add_argument("--osv-python", help="跑 osvcut 的解释器（默认仓库 .venv）")
    fr.add_argument("--osv-seam", default="flow", choices=["flow", "legacy"])
    fr.add_argument("--osv-stabilize", default="level")
    fr.add_argument("--osv-timeout", type=float, default=600.0)
    fr.add_argument("--source-root")
    fr.add_argument("--db", default=str(DEFAULT_DB))
    fr.add_argument("--projects-dir", default=str(DEFAULT_PROJECTS))
    fr.add_argument("--config", default=str(DEFAULT_CONFIG))
    fr.add_argument("--output-root", default=str(DEFAULT_OUTPUT))
    fr.set_defaults(func=cmd_frames)

    rc = sub.add_parser("recap", help="雪日复盘：离线模板报告 + 1080×1920 海报 PNG")
    rc.add_argument("--date", required=True)
    rc.add_argument("--offline", action="store_true", help="离线模式（默认即离线）")
    rc.add_argument("--photo", help="替换海报照片区（其他版式/文字/数据不变）")
    rc.add_argument("--out-dir", default=str(DEFAULT_OUTPUT))
    rc.set_defaults(func=cmd_recap)

    d = sub.add_parser("demo", help="用明确标记的合成竖屏素材跑通 M2/M3 全流程")
    d.add_argument("--out-dir", default=str(DEFAULT_PROJECTS.parent / "out" / "demo_v1"))
    d.add_argument("--preset", default="tiktok_30s")
    d.add_argument("--regenerate", action="store_true", help="重新生成合成测试素材")
    d.add_argument("--font")
    d.add_argument("--codec", default="libx264")
    d.add_argument("--crf", type=int, default=20)
    d.add_argument("--preset-ff", default="veryfast")
    d.add_argument("--bookends", action="store_true", help="成片加片头卡 + 片尾雪日数据卡")
    d.add_argument("--opening-s", type=float, default=1.2)
    d.add_argument("--ending-s", type=float, default=2.0)
    d.add_argument("--no-recap", action="store_true", help="跳过海报/报告生成")
    d.add_argument("--tz", help="时区偏移（默认取配置）")
    d.set_defaults(func=cmd_demo)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except SnowboardError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
