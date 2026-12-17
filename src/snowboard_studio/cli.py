"""命令行入口：``snowboard-studio <子命令>``（或 ``python -m snowboard_studio``）。

子命令一览::

    env-check     本机环境检查（硬件 / 工具 / 归档状态）
    days          列出已归档的 Heygo 雪日
    day DATE      查看某天摘要与每趟指标
    archive-index 重新生成 data/heygo/index.json
    timestamp     查看视频开拍时刻 / 容器时长，或反推相机时钟偏移
    plan DATE     选片并生成剪辑清单 manifest.json
    validate      校验清单文件
    render        按清单裁剪 + HUD + 拼接成片
    demo          合成测试素材跑通端到端流程（无需真实 OSV/MP4）

退出码：0 成功；2 可预期错误（信息打印到 stderr）。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from . import __version__, demo, envcheck, ffmpeg_cmd, heygo_archive, hud, selector, timeline
from .manifest import build_manifest, load_manifest, validate_manifest, write_manifest
from .models import StudioError, parse_iso
from .render import render_manifest


# ---------------------------------------------------------------------------
# 输出辅助
# ---------------------------------------------------------------------------


def _dump_json(obj, path: Optional[str]) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    if path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")
        print(f"已写入 {p}")
    else:
        print(text)


def _print_manifest_summary(manifest: dict) -> None:
    print(f"清单：{manifest['date']}  模式={manifest['selection']['mode']}  "
          f"片段数={len(manifest['clips'])}")
    src = manifest.get("source") or {}
    print(f"素材：{src.get('path')}  开拍={src.get('recording_start')}  "
          f"clock_offset={src.get('clock_offset_s')}s  时长={src.get('duration_s')}")
    for c in manifest["clips"]:
        tel = c.get("telemetry") or {}
        print(
            f"  - {c['clip_id']}  [{c['clip_start_s']:.2f}s → {c['clip_end_s']:.2f}s] "
            f"({c['duration_s']:.1f}s)  IQ={tel.get('iq')}  "
            f"立刃={tel.get('max_edge_angle_deg')}° 速度={tel.get('max_speed_kmh')}km/h  "
            f"{c.get('reason', '')}"
        )
    for w in manifest.get("warnings") or []:
        print(f"  ! {w}")


# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------


def cmd_env_check(args) -> int:
    root = Path(args.archive_root) if args.archive_root else None
    report = envcheck.collect_environment(root=root)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(envcheck.render_text(report))
    return 0


def cmd_days(args) -> int:
    root = Path(args.archive_root)
    days = heygo_archive.list_days(root)
    if not days:
        print(f"归档目录为空：{root}（先运行 archive，或检查 --archive-root）")
        return 0
    rows = []
    total = 0
    for date in days:
        day = heygo_archive.load_day(root, date)
        summary = heygo_archive.day_summary(day)
        summary["detail_runs"] = len(heygo_archive.list_detail_run_ids(root, date))
        total += summary["run_count"] or 0
        rows.append(summary)
    if args.json:
        _dump_json({"days": rows, "total_runs": total}, None)
        return 0
    print(f"共 {len(rows)} 个雪日 / {total} 趟（{root}）")
    print(f"{'日期':<12}{'趟数':>4}{'最佳IQ':>7}{'明细':>5}  摘要")
    for r in rows:
        print(
            f"{r['date']:<12}{r['run_count']:>4}{str(r['day_best_iq']):>7}"
            f"{r['detail_runs']:>5}  {(r.get('short_summary') or '')[:36]}"
        )
    return 0


def cmd_day(args) -> int:
    root = Path(args.archive_root)
    day = heygo_archive.load_day(root, args.date)
    runs = heygo_archive.chronological_runs(day)
    detail_ids = set(heygo_archive.list_detail_run_ids(root, args.date))
    if args.json:
        _dump_json(day, None)
        return 0
    s = heygo_archive.day_summary(day)
    print(f"{s['date']}：{s['run_count']} 趟  最佳 IQ={s['day_best_iq']}")
    if s.get("short_summary"):
        print(s["short_summary"])
    print(f"{'趟':>3} {'开始时间':<20}{'时长s':>7}{'IQ':>4}{'立刃°':>7}{'速度':>6}{'弯':>4}  明细")
    for i, r in enumerate(runs, start=1):
        st = parse_iso(r["start_time"]).strftime("%H:%M:%S")
        has = "有" if r["run_id"] in detail_ids else "-"
        print(
            f"{i:>3} {st:<20}{r.get('duration_s', 0):>7.1f}{r.get('iq', 0):>4}"
            f"{r.get('max_edge_angle_deg', 0):>7.1f}{r.get('max_speed_kmh', 0):>6.1f}"
            f"{r.get('turn_count', 0):>4}  {has}"
        )
    return 0


def cmd_archive_index(args) -> int:
    root = Path(args.archive_root)
    index = heygo_archive.build_index(root)
    print(f"已生成 {root / 'index.json'}：{index['totals']['days']} 天 / {index['totals']['runs']} 趟")
    return 0


def cmd_timestamp(args) -> int:
    src = args.source
    tz_hours = args.tz_hours
    out: dict = {"source": src}
    try:
        rs = timeline.source_recording_start(src, tz_hours=tz_hours)
        out["recording_start"] = rs.isoformat(timespec="seconds")
        out["recording_start_source"] = "filename"
    except StudioError as exc:
        rs = None
        out["recording_start_error"] = str(exc)

    if args.recording_start:
        rs = parse_iso(args.recording_start)
        out["recording_start"] = rs.isoformat(timespec="seconds")
        out["recording_start_source"] = "argument"

    info = timeline.probe_media_info(src, ffprobe=args.ffprobe)
    if info.get("duration_s") is not None:
        out["container_duration_s"] = info["duration_s"]
    else:
        d = ffmpeg_cmd.probe_duration(src, ffmpeg=args.ffmpeg)
        if d is not None:
            out["container_duration_s"] = d
            out["duration_source"] = "ffmpeg -i"
    if info.get("creation_time"):
        out["container_creation_time"] = info["creation_time"].isoformat(timespec="seconds")
    if info.get("duration_s") is not None:
        out["duration_source"] = "ffprobe"

    if args.anchor_video_s is not None and args.anchor_heygo_time:
        if rs is None:
            raise StudioError("需要 recording_start（来自 --source 文件名或 --recording-start）才能反推 offset")
        offset = timeline.compute_clock_offset(rs, args.anchor_video_s, parse_iso(args.anchor_heygo_time))
        out["computed_clock_offset_s"] = offset
        out["formula"] = "offset = anchor_video_s - (anchor_heygo_time - recording_start)"
    elif args.anchor_video_s is not None or args.anchor_heygo_time:
        raise StudioError("--anchor-video-s 与 --anchor-heygo-time 必须同时给出")

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"素材：{src}")
        for k in ("recording_start", "recording_start_source", "container_duration_s",
                  "duration_source", "container_creation_time", "computed_clock_offset_s"):
            if k in out:
                print(f"  {k}: {out[k]}")
        if "recording_start_error" in out:
            print(f"  recording_start_error: {out['recording_start_error']}")
    return 0


def _criteria_from_args(args: argparse.Namespace) -> selector.SelectionCriteria:
    c = selector.SelectionCriteria(
        mode=args.mode,
        min_iq=args.min_iq,
        min_duration_s=args.min_duration,
        max_clips=args.max_clips,
        issue_id=args.issue_id,
        sort=args.sort,
    )
    c.validate()
    return c


def _make_manifest(
    *,
    root: Path,
    date: str,
    run: dict,
    run_index: int,
    detail: Optional[dict],
    source: str,
    recording_start: datetime,
    criteria: selector.SelectionCriteria,
    clock_offset_s: float = 0.0,
    duration_override: Optional[float] = None,
    ffmpeg: str = "ffmpeg",
) -> dict:
    source_duration_s = duration_override
    if source_duration_s is None:
        info = timeline.probe_media_info(source)
        source_duration_s = info.get("duration_s")
    if source_duration_s is None:
        source_duration_s = ffmpeg_cmd.probe_duration(source, ffmpeg=ffmpeg)
    return build_manifest(
        date=date,
        run=run,
        run_index=run_index,
        detail=detail,
        source_path=source,
        recording_start=recording_start,
        criteria=criteria,
        clock_offset_s=clock_offset_s,
        source_duration_s=source_duration_s,
    )


def cmd_plan(args) -> int:
    root = Path(args.archive_root)
    day = heygo_archive.load_day(root, args.date)

    run_id = args.run_id
    if run_id is None:
        run = heygo_archive.run_at_index(day, args.run_index)
        run_id = run["run_id"]
    else:
        run = heygo_archive.find_run(day, run_id)
        if run is None:
            raise StudioError(f"当天找不到 run_id={run_id}")
    run_index = heygo_archive.run_index_map(day)[run_id]
    detail = heygo_archive.load_run_detail(root, args.date, run_id)

    if args.recording_start:
        recording_start = parse_iso(args.recording_start)
    else:
        recording_start = timeline.source_recording_start(args.source, tz_hours=args.tz_hours)

    clock_offset_s = float(args.clock_offset or 0.0)
    if args.anchor_video_s is not None:
        if not args.anchor_heygo_time:
            raise StudioError("--anchor-video-s 需要配合 --anchor-heygo-time 一起使用")
        clock_offset_s = timeline.compute_clock_offset(
            recording_start, args.anchor_video_s, parse_iso(args.anchor_heygo_time)
        )
        print(f"已由锚点反推 clock_offset_s = {clock_offset_s}")

    criteria = _criteria_from_args(args)
    manifest = _make_manifest(
        root=root,
        date=args.date,
        run=run,
        run_index=run_index,
        detail=detail,
        source=args.source,
        recording_start=recording_start,
        criteria=criteria,
        clock_offset_s=clock_offset_s,
        duration_override=args.duration,
        ffmpeg=args.ffmpeg,
    )
    if detail is None:
        manifest["warnings"].append(
            f"该趟（run {run_index}）未归档 get_run 明细，已按整趟回退（level=run）"
        )
    out = args.out or str(Path("out") / f"manifest_{args.date}.json")
    write_manifest(manifest, out)
    print(f"清单已写入 {out}")
    _print_manifest_summary(manifest)
    return 0


def cmd_validate(args) -> int:
    p = Path(args.manifest)
    if not p.exists():
        raise StudioError(f"清单文件不存在：{p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StudioError(f"清单 JSON 损坏：{exc}") from exc
    errors = validate_manifest(data)
    if errors:
        print("校验失败：")
        for e in errors:
            print(f"  - {e}")
        return 2
    print(f"校验通过：{p}（{len(data.get('clips', []))} 个片段）")
    return 0


def cmd_render(args) -> int:
    manifest = load_manifest(args.manifest)
    result = render_manifest(
        manifest,
        args.out,
        manifest_path=args.manifest,
        source_root=args.source_root,
        ffmpeg=args.ffmpeg,
        hud_enabled=not args.no_hud,
        hud_font=args.font,
        dry_run=args.dry_run,
        workdir=args.workdir,
        keep_temp=args.keep_temp,
        crf=args.crf,
        preset=args.preset,
    )
    if args.dry_run:
        print("dry-run：以下为将执行的命令（未实际运行）")
        for cmd in result.commands:
            print("  " + " ".join(c if " " not in c else f'"{c}"' for c in cmd))
        print(f"将输出：{result.out_path}  片段数={result.clips}  总时长={result.duration_s:.1f}s")
    else:
        print(f"渲染完成：{result.out_path}")
        print(f"  片段数={result.clips}  总时长={result.duration_s:.1f}s")
    for w in result.warnings:
        print(f"  ! {w}")
    return 0


def cmd_demo(args) -> int:
    """无真实素材时的端到端验证：合成素材 → 选片 → 清单 → HUD 渲染。"""
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    source = demo.demo_source_path(out_dir, ffmpeg=args.ffmpeg, duration_s=args.duration)
    root = Path(args.archive_root)
    date = args.date
    day = heygo_archive.load_day(root, date)
    run = heygo_archive.run_at_index(day, args.run_index)
    run_id = run["run_id"]
    detail = heygo_archive.load_run_detail(root, date, run_id)
    recording_start = timeline.source_recording_start(str(source), tz_hours=args.tz_hours)
    criteria = selector.SelectionCriteria(
        mode=args.mode, min_iq=args.min_iq, min_duration_s=args.min_duration,
        max_clips=args.max_clips, sort=args.sort,
    )
    manifest = _make_manifest(
        root=root, date=date, run=run, run_index=args.run_index, detail=detail,
        source=str(source), recording_start=recording_start, criteria=criteria,
        clock_offset_s=args.clock_offset or 0.0, ffmpeg=args.ffmpeg,
    )
    mpath = out_dir / f"demo_manifest_{date}_r{args.run_index:02d}.json"
    write_manifest(manifest, mpath)
    print(f"素材（合成）：{source}")
    print(f"清单：{mpath}")
    _print_manifest_summary(manifest)

    out_mp4 = out_dir / f"demo_{args.mode}_{date}_r{args.run_index:02d}.mp4"
    result = render_manifest(
        manifest, out_mp4, manifest_path=mpath, ffmpeg=args.ffmpeg,
        hud_enabled=not args.no_hud, hud_font=args.font, preset=args.preset, crf=args.crf,
    )
    print(f"成片：{result.out_path}  片段数={result.clips}  总时长={result.duration_s:.1f}s")
    for w in result.warnings:
        print(f"  ! {w}")
    return 0


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    # --archive-root 既可以写在子命令前，也可以写在子命令后：
    # 顶层用正常 default，子命令用 SUPPRESS 避免把顶层已给的值覆盖成 None。
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--archive-root", default=argparse.SUPPRESS,
        help="Heygo 归档根目录（默认 data/heygo，或环境变量 SNOWBOARD_ARCHIVE）",
    )

    p = argparse.ArgumentParser(
        prog="snowboard-studio",
        description="Snowboard AI Studio：Heygo 数据 × 360 视频 → 自动选片 → HUD 成片（全本地、确定性）",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument(
        "--archive-root", default=None,
        help="Heygo 归档根目录（默认 data/heygo，或环境变量 SNOWBOARD_ARCHIVE）",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("env-check", parents=[common], help="检查本机硬件 / 工具 / 归档")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_env_check)

    sp = sub.add_parser("days", parents=[common], help="列出归档雪日")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_days)

    sp = sub.add_parser("day", parents=[common], help="查看某天每趟指标")
    sp.add_argument("date")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_day)

    sp = sub.add_parser("archive-index", parents=[common], help="生成 index.json")
    sp.set_defaults(func=cmd_archive_index)

    sp = sub.add_parser("timestamp", parents=[common], help="查看/校准视频时间轴")
    sp.add_argument("--source", required=True, help="视频文件路径（DJI 命名 CAM_YYYYMMDDHHMMSS_*）")
    sp.add_argument("--recording-start", default=None, help="手动指定开拍时刻 ISO8601（覆盖文件名解析）")
    sp.add_argument("--tz-hours", type=float, default=8.0, help="文件名时间所用时区偏移，默认 +8")
    sp.add_argument("--anchor-video-s", type=float, default=None, help="锚点动作在视频里的秒数")
    sp.add_argument("--anchor-heygo-time", default=None, help="同一动作的 Heygo 时刻 ISO8601")
    sp.add_argument("--ffprobe", default="ffprobe")
    sp.add_argument("--ffmpeg", default="ffmpeg")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_timestamp)

    def add_criteria(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--mode", choices=selector.VALID_MODES, default="highlights")
        parser.add_argument("--min-iq", type=int, default=100)
        parser.add_argument("--min-duration", type=float, default=20.0, help="最短片段秒数，默认 20")
        parser.add_argument("--max-clips", type=int, default=4)
        parser.add_argument("--issue-id", default=None, help="diagnosis 模式下只选指定 issue")
        parser.add_argument("--sort", choices=selector.VALID_SORTS, default="iq_desc")

    sp = sub.add_parser("plan", parents=[common], help="选片并生成剪辑清单 manifest.json")
    sp.add_argument("date")
    g = sp.add_mutually_exclusive_group(required=True)
    g.add_argument("--run-index", type=int, help="第几趟（1 起，按开始时间升序）")
    g.add_argument("--run-id", help="直接指定 run_id")
    sp.add_argument("--source", required=True, help="素材视频路径（DJI 命名以解析开拍时间）")
    sp.add_argument("--recording-start", default=None, help="手动指定开拍时刻 ISO8601")
    sp.add_argument("--clock-offset", type=float, default=0.0, help="相机时钟 − Heygo 时钟（秒）")
    sp.add_argument("--anchor-video-s", type=float, default=None)
    sp.add_argument("--anchor-heygo-time", default=None)
    sp.add_argument("--duration", type=float, default=None, help="手动指定素材时长（秒），覆盖自动探测")
    sp.add_argument("--tz-hours", type=float, default=8.0)
    sp.add_argument("--ffmpeg", default="ffmpeg")
    sp.add_argument("--out", default=None, help="清单输出路径，默认 out/manifest_<date>.json")
    add_criteria(sp)
    sp.set_defaults(func=cmd_plan)

    sp = sub.add_parser("validate", help="校验剪辑清单")
    sp.add_argument("manifest")
    sp.set_defaults(func=cmd_validate)

    sp = sub.add_parser("render", help="按清单渲染成片")
    sp.add_argument("manifest")
    sp.add_argument("--out", required=True, help="输出 MP4 路径")
    sp.add_argument("--source-root", default=None, help="素材目录（清单里的 source 是相对文件名时用）")
    sp.add_argument("--ffmpeg", default="ffmpeg")
    sp.add_argument("--no-hud", action="store_true", help="不烧录 HUD 字幕")
    sp.add_argument("--font", default=None, help=f"字幕字体，默认 {hud.DEFAULT_FONT}")
    sp.add_argument("--dry-run", action="store_true", help="只打印 ffmpeg 命令不执行")
    sp.add_argument("--workdir", default=None, help="临时工作目录（保留中间文件）")
    sp.add_argument("--keep-temp", action="store_true")
    sp.add_argument("--crf", type=int, default=20)
    sp.add_argument("--preset", default="veryfast")
    sp.set_defaults(func=cmd_render)

    sp = sub.add_parser("demo", parents=[common], help="合成素材跑通端到端 demo")
    sp.add_argument("--date", default="2026-12-15")
    sp.add_argument("--run-index", type=int, default=7)
    sp.add_argument("--out-dir", default=str(Path("out") / "demo"))
    sp.add_argument("--duration", type=float, default=demo.DEMO_DURATION_S)
    sp.add_argument("--clock-offset", type=float, default=0.0)
    sp.add_argument("--tz-hours", type=float, default=8.0)
    sp.add_argument("--ffmpeg", default="ffmpeg")
    sp.add_argument("--no-hud", action="store_true")
    sp.add_argument("--font", default=None)
    sp.add_argument("--crf", type=int, default=24)
    sp.add_argument("--preset", default="veryfast")
    add_criteria(sp)
    sp.set_defaults(func=cmd_demo)

    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "archive_root", None) is None:
        args.archive_root = str(heygo_archive.default_archive_root())
    try:
        return int(args.func(args) or 0)
    except (StudioError, ValueError, FileNotFoundError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
