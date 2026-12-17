"""EDL → 1080×1920 竖屏成片（ffmpeg）。

流程：可选片头卡 → 每条 clip（裁剪 + 缩放裁切 + 变速 + ASS HUD 烧录，重编码）
      → 可选片尾数据卡 → concat（流复制，失败自动统一重编码）→ ffprobe 校验画幅/编码/时长。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import hud
from .edl import validate_edl
from .errors import RenderError


@dataclass
class RenderResult:
    out_path: str
    clips: int
    expected_duration_s: float
    duration_s: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    size_bytes: Optional[int] = None
    verified: bool = False
    verify_errors: list[str] = field(default_factory=list)
    commands: list[list[str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    dry_run: bool = False


def _which(name: str) -> Optional[str]:
    exe = shutil.which(name)
    if exe:
        return exe
    if Path(name).exists():
        return name
    return None


def build_cut_command(
    ffmpeg: str,
    src: str,
    in_s: float,
    source_duration_s: float,
    out: str,
    *,
    vf: str,
    video_codec: str = "libx264",
    crf: int = 20,
    preset: str = "veryfast",
    audio_bitrate: str = "160k",
    audio_filter: Optional[str] = None,
) -> list[str]:
    """裁剪一段源素材（-ss/-t 在 -i 前，按源时间）；变速交给 vf 的 setpts 与 audio_filter。"""
    if source_duration_s <= 0:
        raise RenderError(f"无效片段时长：{source_duration_s}")
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{in_s:.3f}", "-t", f"{source_duration_s:.3f}",
        "-i", str(src),
        "-map", "0:v:0", "-map", "0:a?",
        "-vf", vf,
    ]
    if audio_filter:
        cmd += ["-af", audio_filter]
    if video_codec == "h264_nvenc":
        cmd += ["-c:v", video_codec, "-preset", "p4", "-cq", str(crf), "-pix_fmt", "yuv420p"]
    else:
        cmd += ["-c:v", video_codec, "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p"]
    cmd += [
        "-c:a", "aac", "-b:a", audio_bitrate, "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart", str(out),
    ]
    return cmd


def build_card_command(
    ffmpeg: str,
    out: str,
    *,
    width: int,
    height: int,
    fps: int,
    duration_s: float,
    ass_name: str,
    video_codec: str = "libx264",
    crf: int = 20,
    preset: str = "veryfast",
) -> list[str]:
    """生成片头/片尾卡：纯色底 + ASS 文字 + 静音 AAC 音轨（参数与内容片段一致，便于流复制拼接）。"""
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"color=c=0x081428:s={width}x{height}:r={fps}:d={duration_s:.3f}",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-t", f"{duration_s:.3f}",
        "-vf", f"subtitles={ass_name}",
    ]
    if video_codec == "h264_nvenc":
        cmd += ["-c:v", video_codec, "-preset", "p4", "-cq", str(crf), "-pix_fmt", "yuv420p"]
    else:
        cmd += ["-c:v", video_codec, "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p"]
    cmd += ["-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(out)]
    return cmd


def _concat_quote(path: str | Path) -> str:
    text = str(Path(path).resolve()).replace("\\", "/")
    return text.replace("'", "'\\''")


def write_concat_list(paths: list[str | Path], list_file: str | Path) -> None:
    lines = ["ffconcat version 1.0"]
    for p in paths:
        lines.append(f"file '{_concat_quote(p)}'")
    Path(list_file).write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_concat_command(ffmpeg: str, list_file: str, out: str, *, reencode: bool = False,
                         video_codec: str = "libx264", crf: int = 20, preset: str = "veryfast") -> list[str]:
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
           "-f", "concat", "-safe", "0", "-i", str(list_file)]
    if reencode:
        cmd += ["-c:v", video_codec, "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k"]
    else:
        cmd += ["-c", "copy"]
    cmd += ["-movflags", "+faststart", str(out)]
    return cmd


def _run(cmd: list[str], cwd: Path, timeout: float = 1800.0) -> None:
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                              timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise RenderError(f"找不到可执行文件：{cmd[0]}（{exc}）") from exc
    except subprocess.TimeoutExpired as exc:
        raise RenderError(f"ffmpeg 超时（{timeout:.0f}s）") from exc
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip()[-1200:]
        raise RenderError(f"ffmpeg 失败（returncode={proc.returncode}）：{tail}")


def probe_output(path: str | Path, ffprobe: str = "ffprobe") -> dict:
    exe = _which(ffprobe)
    if not exe:
        return {}
    try:
        proc = subprocess.run(
            [exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if proc.returncode != 0:
        return {}
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return {}
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    vs = next((s for s in streams if s.get("codec_type") == "video"), {})
    aus = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fps_raw = vs.get("avg_frame_rate") or vs.get("r_frame_rate") or "0/1"

    def _ratio(t: str) -> Optional[float]:
        try:
            a, b = t.split("/")
            return round(float(a) / float(b), 3) if float(b) else None
        except Exception:  # noqa: BLE001
            return None

    out = {
        "width": vs.get("width"),
        "height": vs.get("height"),
        "fps": _ratio(fps_raw),
        "video_codec": vs.get("codec_name"),
        "pix_fmt": vs.get("pix_fmt"),
        "audio_codec": (aus or {}).get("codec_name"),
        "has_audio": aus is not None,
        "size_bytes": int(fmt.get("size")) if fmt.get("size") else None,
    }
    try:
        out["duration_s"] = round(float(fmt.get("duration")), 3) if fmt.get("duration") else None
    except (TypeError, ValueError):
        out["duration_s"] = None
    return out


def resolve_clip_source(clip: dict, *, conn=None, source_root: Optional[str | Path] = None,
                        project_dir: Optional[str | Path] = None) -> Path:
    """按 DB asset → source_root → project_dir 顺序解析素材路径。"""
    asset_id = clip.get("asset_id")
    asset_file = clip.get("asset_file")
    if conn is not None and asset_id:
        row = conn.execute("SELECT path FROM asset WHERE asset_id = ?", (asset_id,)).fetchone()
        if row and Path(row["path"]).exists():
            return Path(row["path"])
    candidates: list[Path] = []
    if asset_file:
        if source_root:
            candidates.append(Path(source_root) / asset_file)
        if project_dir:
            candidates.append(Path(project_dir) / asset_file)
        candidates.append(Path(asset_file))
    for c in candidates:
        if c.exists():
            return c
    tried = ", ".join(str(c) for c in candidates) or "(无候选)"
    raise RenderError(
        f"找不到素材（asset_id={asset_id}, file={asset_file}）。已尝试：{tried}；"
        "请用 --source-root 指向素材目录，或先 ingest --media 建立索引。"
    )


def render_cache_key(edl: dict, options: Optional[dict] = None) -> str:
    """渲染缓存键：EDL（忽略 generated_at）+ 渲染参数。"""
    payload = {
        "edl": {k: v for k, v in edl.items() if k != "generated_at"},
        "options": options or {},
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def render_edl(
    edl: dict,
    out_path: str | Path,
    *,
    conn=None,
    project_dir: Optional[str | Path] = None,
    source_root: Optional[str | Path] = None,
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
    hud_enabled: bool = True,
    font: Optional[str] = None,
    crf: int = 20,
    preset: str = "veryfast",
    video_codec: str = "libx264",
    audio_bitrate: str = "160k",
    dry_run: bool = False,
    workdir: Optional[str | Path] = None,
    keep_temp: bool = False,
    watermark: Optional[str] = None,
    bookends: bool = False,
    opening_s: float = 1.2,
    ending_s: float = 2.0,
    hud_safe_top: int = 190,
    hud_safe_x: int = 84,
    hud_safe_bottom: int = 430,
    duration_tolerance_s: float = 0.8,
    osv_render: bool = True,
    osv_python: Optional[str] = None,
    osv_stabilize: str = "level",
    osv_seam: str = "flow",
    osv_timeout: float = 1800.0,
) -> RenderResult:
    errs = validate_edl(edl)
    if errs:
        raise RenderError("EDL 校验失败：" + "；".join(errs))

    exe = ffmpeg if dry_run else (_which(ffmpeg) or (ffmpeg if Path(ffmpeg).exists() else None))
    if not exe:
        raise RenderError(f"找不到 ffmpeg（{ffmpeg!r}）。请安装 ffmpeg 并加入 PATH，或 --ffmpeg 指定完整路径。")

    canvas = edl["canvas"]
    w, h, fps = int(canvas["width"]), int(canvas["height"]), int(canvas["fps"])
    clips = edl["clips"]
    out = Path(out_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    font_name = font or hud.DEFAULT_FONT

    warnings: list[str] = list(edl.get("warnings") or [])
    if bookends and not hud_enabled:
        warnings.append("HUD 已关闭，片头/片尾数据卡同时省略")
        bookends = False

    expected = 0.0
    for c in clips:
        expected += (float(c["source_out_s"]) - float(c["source_in_s"])) / float(c.get("playback_rate") or 1.0)
    if bookends:
        expected += float(opening_s) + float(ending_s)
    expected = round(expected, 3)

    temp_dir: Optional[Path] = None
    cleanup = False
    if not dry_run:
        if workdir:
            temp_dir = Path(workdir).resolve()
            temp_dir.mkdir(parents=True, exist_ok=True)
        else:
            temp_dir = Path(tempfile.mkdtemp(prefix="sbs_v1_"))
            cleanup = not keep_temp

    commands: list[list[str]] = []
    outputs: list[Path] = []
    try:
        if bookends:
            open_out = (temp_dir / "card_open.mp4") if temp_dir else Path("card_open.mp4")
            if temp_dir is not None:
                hud.write_card_ass("opening", edl, temp_dir / "card_open.ass", duration_s=opening_s,
                                   font=font_name, canvas=canvas, watermark=watermark)
            cmd = build_card_command(str(exe), str(open_out), width=w, height=h, fps=fps,
                                     duration_s=opening_s, ass_name="card_open.ass",
                                     video_codec=video_codec, crf=crf, preset=preset)
            commands.append(cmd)
            if not dry_run:
                _run(cmd, cwd=temp_dir)  # type: ignore[arg-type]
            outputs.append(open_out)

        for i, clip in enumerate(clips):
            rate = float(clip.get("playback_rate") or 1.0)
            src_dur = float(clip["source_out_s"]) - float(clip["source_in_s"])
            dur = src_dur / rate
            asset_file = str(clip.get("asset_file") or "")
            is_osv = asset_file.lower().endswith(".osv")
            in_s = float(clip["source_in_s"])
            if dry_run:
                if is_osv and osv_render:
                    src_display = f"osvcut_clip_{i:02d}.mp4"
                    in_s = 0.0
                else:
                    src_display = asset_file or clip.get("asset_id") or "source.mp4"
            else:
                src = resolve_clip_source(clip, conn=conn, source_root=source_root, project_dir=project_dir)
                if src.suffix.lower() == ".osv" and osv_render:
                    from . import panorama

                    view = clip.get("view") or {}
                    intermediate = temp_dir / f"osv_{i:02d}.mp4"  # type: ignore[operator]
                    panorama.render_osv_clip(
                        src, float(clip["source_in_s"]), float(clip["source_out_s"]), intermediate,
                        size=(w, h), fps=fps, yaw=float(view.get("yaw", 0.0)),
                        pitch=float(view.get("pitch", 0.0)), fov=float(view.get("fov", 90.0)),
                        keys=view.get("keys"),
                        stabilize=osv_stabilize, seam=osv_seam, python_exe=osv_python,
                        timeout=osv_timeout, workdir=temp_dir,
                    )
                    src_display = str(intermediate)
                    in_s = 0.0
                else:
                    src_display = str(src)
            vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase,"
                  f"crop={w}:{h}")
            if abs(rate - 1.0) > 1e-9:
                vf += f",setpts=PTS/{rate:g}"
            vf += f",fps={fps}"
            ass_name: Optional[str] = None
            if hud_enabled:
                ass_name = f"hud_{i:02d}.ass"
                if temp_dir is not None:
                    hud.write_hud_ass(
                        clip, temp_dir / ass_name, date=edl.get("date", ""), duration_s=dur,
                        font=font_name, canvas=canvas, watermark=watermark,
                        safe_margin_top=hud_safe_top, safe_margin_x=hud_safe_x,
                        safe_margin_bottom=hud_safe_bottom,
                    )
                vf += f",subtitles={ass_name}"
            audio_filter: Optional[str] = None
            if abs(rate - 1.0) > 1e-9:
                has_audio = True if dry_run else bool(probe_output(src_display, ffprobe=ffprobe).get("has_audio"))
                if has_audio:
                    audio_filter = f"atempo={rate:g}"
            clip_out = (temp_dir / f"clip_{i:02d}.mp4") if temp_dir else Path(f"clip_{i:02d}.mp4")
            cmd = build_cut_command(
                str(exe), src_display, in_s, src_dur, str(clip_out),
                vf=vf, video_codec=video_codec, crf=crf, preset=preset,
                audio_bitrate=audio_bitrate, audio_filter=audio_filter,
            )
            commands.append(cmd)
            if not dry_run:
                _run(cmd, cwd=temp_dir)  # type: ignore[arg-type]
            outputs.append(clip_out)

        if bookends:
            end_out = (temp_dir / "card_end.mp4") if temp_dir else Path("card_end.mp4")
            if temp_dir is not None:
                hud.write_card_ass("ending", edl, temp_dir / "card_end.ass", duration_s=ending_s,
                                   font=font_name, canvas=canvas, watermark=watermark)
            cmd = build_card_command(str(exe), str(end_out), width=w, height=h, fps=fps,
                                     duration_s=ending_s, ass_name="card_end.ass",
                                     video_codec=video_codec, crf=crf, preset=preset)
            commands.append(cmd)
            if not dry_run:
                _run(cmd, cwd=temp_dir)  # type: ignore[arg-type]
            outputs.append(end_out)

        list_file = (temp_dir / "concat.txt") if temp_dir else Path("concat.txt")
        if not dry_run and temp_dir is not None:
            write_concat_list(outputs, list_file)
        concat_cmd = build_concat_command(str(exe), str(list_file), str(out),
                                          video_codec=video_codec, crf=crf, preset=preset)
        commands.append(concat_cmd)
        if not dry_run:
            try:
                _run(concat_cmd, cwd=temp_dir)  # type: ignore[arg-type]
            except RenderError:
                warnings.append("concat 流复制失败，已自动改为重编码拼接")
                re_cmd = build_concat_command(str(exe), str(list_file), str(out), reencode=True,
                                              crf=crf, preset=preset)
                commands.append(re_cmd)
                _run(re_cmd, cwd=temp_dir)  # type: ignore[arg-type]
    finally:
        if cleanup and temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)

    res = RenderResult(out_path=str(out), clips=len(clips), expected_duration_s=expected,
                       commands=commands, warnings=warnings, dry_run=dry_run)
    if dry_run:
        return res

    info = probe_output(out, ffprobe=ffprobe)
    res.duration_s = info.get("duration_s")
    res.width = info.get("width")
    res.height = info.get("height")
    res.fps = info.get("fps")
    res.video_codec = info.get("video_codec")
    res.audio_codec = info.get("audio_codec")
    res.size_bytes = info.get("size_bytes")
    verrs: list[str] = []
    if not info:
        verrs.append("ffprobe 无法读取成片信息")
    else:
        if res.width != w or res.height != h:
            verrs.append(f"画幅不符：得到 {res.width}x{res.height}，期望 {w}x{h}")
        if res.video_codec not in ("h264",):
            verrs.append(f"视频编码不是 H.264：{res.video_codec}")
        if res.duration_s is None or abs(res.duration_s - expected) > duration_tolerance_s:
            verrs.append(f"成片时长 {res.duration_s}s 与期望 {expected}s 偏差超过 {duration_tolerance_s}s")
    res.verify_errors = verrs
    res.verified = not verrs
    if verrs:
        raise RenderError("成片校验失败：" + "；".join(verrs) + f"（文件：{out}）")
    return res
