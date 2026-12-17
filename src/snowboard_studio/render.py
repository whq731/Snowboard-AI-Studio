"""渲染执行层：剪辑清单 → 带 HUD 的片段 → 拼接成片。

流程（全部本地、确定性、零模型 Token）::

    manifest.json
      ├─ clip[0] → ffmpeg -ss .. -t .. -i source -vf subtitles=hud_0.ass → clip_0.mp4
      ├─ clip[1] → ... → clip_1.mp4
      └─ concat 列表 → ffmpeg -f concat -safe 0 -i list.txt → out.mp4

注意：M2 的渲染对象是 **DJI Studio 已导出的 MP4**（或任意 ffmpeg 可读视频），
不负责原始 .OSV 的全景拼接（那是模块 C 的职责：DJI Studio / osvcut）。
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import ffmpeg_cmd, hud
from .manifest import validate_manifest
from .models import ManifestError, RenderError


@dataclass
class RenderResult:
    """渲染结果摘要（也便于 dry-run 调试）。"""

    out_path: str
    clips: int
    duration_s: float
    commands: list[list[str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    dry_run: bool = False


def resolve_source(
    source: str,
    *,
    manifest_path: Optional[Path] = None,
    source_root: Optional[str] = None,
    fallback_path: Optional[str] = None,
) -> Path:
    """按 绝对路径 > source_root > 清单目录 > 清单 source.path 目录 > cwd 解析素材路径。"""
    p = Path(source)
    if p.is_absolute():
        return p
    candidates: list[Path] = []
    if source_root:
        candidates.append(Path(source_root) / p)
    if manifest_path:
        candidates.append(manifest_path.resolve().parent / p)
    if fallback_path:
        fp = Path(fallback_path)
        if fp.suffix:  # 指向文件时取所在目录
            fp = fp.parent
        candidates.append(fp / p)
    candidates.append(Path.cwd() / p)
    for c in candidates:
        if c.exists():
            return c
    return candidates[0] if candidates else p


def _run(cmd: list[str], cwd: Path, timeout: float = 3600.0) -> None:
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True,
            timeout=timeout, check=False,
        )
    except FileNotFoundError as exc:
        raise RenderError(f"找不到可执行文件：{cmd[0]}（{exc}）") from exc
    except subprocess.TimeoutExpired as exc:
        raise RenderError(f"ffmpeg 执行超时（{timeout:.0f}s）：{cmd}") from exc
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip()[-1000:]
        raise RenderError(f"ffmpeg 失败（returncode={proc.returncode}）：{tail}")


def render_manifest(
    manifest: dict,
    out_path: str | Path,
    *,
    manifest_path: Optional[str | Path] = None,
    source_root: Optional[str] = None,
    ffmpeg: str = "ffmpeg",
    hud_enabled: bool = True,
    hud_font: Optional[str] = None,
    dry_run: bool = False,
    workdir: Optional[str | Path] = None,
    keep_temp: bool = False,
    crf: int = 20,
    preset: str = "veryfast",
) -> RenderResult:
    """按清单渲染成片。dry_run=True 只生成命令、不执行、不落盘。"""
    errors = validate_manifest(manifest)
    if errors:
        raise ManifestError("清单校验失败：" + "；".join(errors))

    exe: Optional[str] = None
    if not dry_run:
        exe = ffmpeg_cmd.find_binary(ffmpeg)
        if not exe and Path(ffmpeg).exists():
            exe = ffmpeg
        if not exe:
            raise RenderError(
                f"找不到 ffmpeg（{ffmpeg!r}）。请安装 ffmpeg 并加入 PATH，或用 --ffmpeg 指定完整路径。"
            )
    else:
        exe = ffmpeg if ffmpeg else "ffmpeg"

    mpath = Path(manifest_path) if manifest_path else None
    fallback_path = (manifest.get("source") or {}).get("path")
    date = manifest.get("date", "")
    font = hud_font or hud.DEFAULT_FONT

    warnings: list[str] = list(manifest.get("warnings") or [])
    if not hud_enabled and hud_font is None:
        warnings.append("HUD 已禁用")

    clips = manifest["clips"]
    out = Path(out_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    temp_dir: Optional[Path] = None
    cleanup = False
    if not dry_run:
        if workdir:
            temp_dir = Path(workdir).resolve()
            temp_dir.mkdir(parents=True, exist_ok=True)
        else:
            temp_dir = Path(tempfile.mkdtemp(prefix="sbs_render_"))
            cleanup = not keep_temp

    commands: list[list[str]] = []
    outputs: list[Path] = []
    try:
        for i, clip in enumerate(clips):
            src = resolve_source(
                clip["source"],
                manifest_path=mpath,
                source_root=source_root,
                fallback_path=fallback_path,
            )
            if not dry_run and not src.exists():
                raise RenderError(
                    f"找不到素材文件：{clip['source']}。已尝试解析为 {src}；"
                    "请用 --source-root 指向素材所在目录。"
                )
            clip_out = (temp_dir / f"clip_{i:02d}.mp4") if temp_dir else Path(f"clip_{i:02d}.mp4")
            ass_name: Optional[str] = None
            if hud_enabled:
                ass_name = f"hud_{i:02d}.ass"
                if temp_dir is not None:
                    hud.write_ass(
                        clip, temp_dir / ass_name,
                        duration_s=float(clip["clip_end_s"]) - float(clip["clip_start_s"]),
                        font=font, date=date,
                    )
            cmd = ffmpeg_cmd.cut_command(
                exe, str(src),
                float(clip["clip_start_s"]), float(clip["clip_end_s"]),
                str(clip_out),
                ass_name=ass_name, preset=preset, crf=crf,
            )
            commands.append(cmd)
            if not dry_run:
                _run(cmd, cwd=temp_dir)  # type: ignore[arg-type]
            outputs.append(clip_out)

        list_file = (temp_dir / "concat.txt") if temp_dir else Path("concat.txt")
        if not dry_run and temp_dir is not None:
            ffmpeg_cmd.write_concat_list(outputs, list_file)
        concat_cmd = ffmpeg_cmd.concat_command(
            exe, str(list_file), str(out), preset=preset, crf=crf
        )
        commands.append(concat_cmd)
        if not dry_run:
            try:
                _run(concat_cmd, cwd=temp_dir)  # type: ignore[arg-type]
            except RenderError:
                # 流复制失败（片段参数不一致等）时自动改为重编码拼接
                warnings.append("concat 流复制失败，已自动改为重编码拼接")
                reencode_cmd = ffmpeg_cmd.concat_command(
                    exe, str(list_file), str(out), reencode=True, preset=preset, crf=crf
                )
                commands.append(reencode_cmd)
                _run(reencode_cmd, cwd=temp_dir)  # type: ignore[arg-type]
    finally:
        if cleanup and temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)

    total_duration = round(
        sum(float(c["clip_end_s"]) - float(c["clip_start_s"]) for c in clips), 3
    )
    return RenderResult(
        out_path=str(out),
        clips=len(clips),
        duration_s=total_duration,
        commands=commands,
        warnings=warnings,
        dry_run=dry_run,
    )
