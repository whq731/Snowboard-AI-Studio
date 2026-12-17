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
from . import sync as sync_mod
from .config import get_preset, load_config
from .edl import (
    build_edl, find_run, input_hash, load_edl, load_segments, save_edl, validate_edl,
)
from .errors import SnowboardError
from .paths import (
    DEFAULT_CONFIG, DEFAULT_DB, DEFAULT_MEDIA, DEFAULT_OUTPUT, DEFAULT_PROJECTS,
    DEFAULT_RAW_ROOT, LEGACY_ARCHIVE_ROOT,
)
from .render import render_edl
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
        run = find_run(conn, args.date, run_id=args.run_id, run_index=args.run_index)
        edl = build_edl(conn, date=args.date, preset_name=args.preset, cfg=cfg,
                        run_id=args.run_id, run_index=int(run["run_index"]), sort=args.sort)
        pid = args.project or f"{args.date}-r{int(run['run_index']):02d}-{args.preset}"
        pdir = Path(args.projects_dir) / pid
        p = save_edl(edl, pdir)
        digest = input_hash(edl)
        _upsert_project(conn, pid, args.date, args.preset, p, digest, "needs_review")
        print(f"[select] 项目 {pid}  → {p}")
        print(f"  预设={args.preset}  画布={edl['canvas']['width']}x{edl['canvas']['height']}@{edl['canvas']['fps']}  "
              f"目标={edl['selection']['target_duration_s']}s  实际={edl['selection']['achieved_duration_s']}s  "
              f"候选池={edl['selection']['pool_size']}({edl['selection']['normalization_scope']})")
        for c in edl["clips"]:
            hud = c["hud"]
            print(f"  {c['clip_id']}  @{c['timeline_in_s']:6.2f}s  源[{c['source_in_s']:.2f}→{c['source_out_s']:.2f}]s  "
                  f"score={c['candidate_score']:.3f}  IQ={hud.get('iq')}  刃={hud.get('max_edge_angle_deg')}°  "
                  f"速={hud.get('max_speed_kmh')}  asset={c['asset_id']}  [{c['mapping_status']}]")
        for w in edl.get("warnings") or []:
            print(f"  ! {w}")
    finally:
        conn.close()
    return 0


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
              f"速={hud.get('max_speed_kmh')} km/h 弯={hud.get('turn_count')}  review={c.get('review_status')}")
    for w in edl.get("warnings") or []:
        print(f"  ! {w}")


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


# ----------------------------- render -----------------------------


def cmd_render(args) -> int:
    conn = _open_db(args.db)
    try:
        pid, p, edl = _resolve_project(args, conn)
        out = Path(args.out) if args.out else (
            Path(args.output_root) / edl["date"] / f"{pid}.mp4"
        )
        digest = input_hash(edl)
        _upsert_project(conn, pid, edl["date"], edl["preset"], p, digest, "rendering", progress=0.1)
        try:
            res = render_edl(
                edl, out, conn=None if args.no_db_sources else conn, project_dir=p.parent,
                source_root=args.source_root, ffmpeg=args.ffmpeg, hud_enabled=not args.no_hud,
                font=args.font, crf=args.crf, preset=args.preset_ff, video_codec=args.codec,
                dry_run=args.dry_run, watermark=args.watermark,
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
        print(f"[render] 成片：{res.out_path}")
        print(f"  clips={res.clips}  期望时长={res.expected_duration_s}s  实际={res.duration_s}s  "
              f"{res.width}x{res.height}@{res.fps}  {res.video_codec}/{res.audio_codec}  "
              f"size={res.size_bytes}  verified={res.verified}")
        for w in res.warnings:
            print(f"  ! {w}")
    finally:
        conn.close()
    return 0


# ----------------------------- recap（M3 占位） -----------------------------


def cmd_recap(args) -> int:
    raise SnowboardError("recap（雪日复盘海报 + 模板报告）属于 M3 范围，当前 M1/M2 版本尚未实现。")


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
        out = output_dir / "2026-12-15" / f"{pid}.mp4"
        res = render_edl(
            edl, out, conn=conn, project_dir=p.parent, font=args.font,
            crf=args.crf, preset=args.preset_ff, video_codec=args.codec,
            watermark="合成测试素材 · 非真实滑雪画面",
        )
        _upsert_project(conn, pid, "2026-12-15", args.preset, p, input_hash(edl), "done",
                        progress=1.0, outputs=[res.out_path])
        print(f"[demo] 成片：{res.out_path}")
        print(f"  clips={res.clips}  期望={res.expected_duration_s}s  实际={res.duration_s}s  "
              f"{res.width}x{res.height}@{res.fps}  {res.video_codec}/{res.audio_codec}  verified={res.verified}")
        for w in res.warnings:
            print(f"  ! {w}")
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
    sel.add_argument("--sort", choices=["score", "chronological"], default="score")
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
    r.set_defaults(func=cmd_render)

    rc = sub.add_parser("recap", help="雪日复盘海报/报告（M3 占位）")
    rc.add_argument("--date", required=True)
    rc.add_argument("--offline", action="store_true")
    rc.set_defaults(func=cmd_recap)

    d = sub.add_parser("demo", help="用明确标记的合成竖屏素材跑通 M2 基线成片")
    d.add_argument("--out-dir", default=str(DEFAULT_PROJECTS.parent / "out" / "demo_v1"))
    d.add_argument("--preset", default="tiktok_30s")
    d.add_argument("--regenerate", action="store_true", help="重新生成合成测试素材")
    d.add_argument("--font")
    d.add_argument("--codec", default="libx264")
    d.add_argument("--crf", type=int, default=20)
    d.add_argument("--preset-ff", default="veryfast")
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
