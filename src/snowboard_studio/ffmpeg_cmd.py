"""ffmpeg 命令构建（纯函数层，不执行进程）+ 轻量探测辅助。

设计原则：
- 命令参数全部在这里拼装，便于单测与在 Windows 上排查；
- 字幕滤镜只传 **文件名**（相对路径），由调用方设置 cwd=工作目录，
  避免 Windows 盘符/空格/中文路径在 filter 参数里转义出错。
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Iterable, Optional

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def find_binary(name: str) -> Optional[str]:
    """在 PATH 中查找可执行文件，找不到返回 None。"""
    return shutil.which(name)


def cut_command(
    ffmpeg: str,
    src: str,
    start_s: float,
    end_s: float,
    out: str,
    *,
    ass_name: Optional[str] = None,
    video_codec: str = "libx264",
    crf: int = 20,
    preset: str = "veryfast",
    audio_bitrate: str = "160k",
) -> list[str]:
    """构建单段剪辑命令：-ss/-t 精确裁剪 + 可选 ASS HUD 烧录（重编码）。"""
    duration = end_s - start_s
    if duration <= 0:
        raise ValueError(f"无效剪辑区间：start={start_s} end={end_s}")
    cmd: list[str] = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{start_s:.3f}", "-t", f"{duration:.3f}",
        "-i", str(src),
        "-map", "0:v:0", "-map", "0:a?",
    ]
    if ass_name:
        # 只传文件名；渲染时 cwd=临时目录（ass 文件就在那里）
        cmd += ["-vf", f"subtitles={ass_name}"]
    cmd += [
        "-c:v", video_codec, "-preset", preset, "-crf", str(crf),
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", audio_bitrate,
        "-movflags", "+faststart",
        str(out),
    ]
    return cmd


def concat_command(
    ffmpeg: str,
    list_file: str,
    out: str,
    *,
    reencode: bool = False,
    crf: int = 20,
    preset: str = "veryfast",
    audio_bitrate: str = "160k",
) -> list[str]:
    """构建拼接命令：默认流复制（无损）；reencode=True 时统一重编码更稳。"""
    cmd: list[str] = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "concat", "-safe", "0", "-i", str(list_file),
    ]
    if reencode:
        cmd += [
            "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", audio_bitrate,
        ]
    else:
        cmd += ["-c", "copy"]
    cmd += ["-movflags", "+faststart", str(out)]
    return cmd


def _concat_quote(path: str | Path) -> str:
    """ffconcat 列表里的路径转义：统一正斜杠、单引号转义。"""
    text = str(Path(path).resolve()).replace("\\", "/")
    return text.replace("'", "'\\''")


def concat_list_content(paths: Iterable[str | Path]) -> str:
    lines = ["ffconcat version 1.0"]
    for p in paths:
        lines.append(f"file '{_concat_quote(p)}'")
    return "\n".join(lines) + "\n"


def write_concat_list(paths: Iterable[str | Path], list_path: str | Path) -> Path:
    p = Path(list_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(concat_list_content(paths), encoding="utf-8")
    return p


def parse_duration_from_ffmpeg_stderr(text: str) -> Optional[float]:
    """从 ``ffmpeg -i`` 的 stderr 文本中解析 Duration 秒数（没有 ffprobe 时的兜底）。"""
    m = _DURATION_RE.search(text or "")
    if not m:
        return None
    h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return round(h * 3600 + mi * 60 + s, 3)


def probe_duration(path: str | Path, ffmpeg: str = "ffmpeg") -> Optional[float]:
    """用 ``ffmpeg -i`` 探测媒体时长；工具缺失或失败返回 None。"""
    exe = find_binary(ffmpeg)
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "-hide_banner", "-i", str(path)],
            capture_output=True, text=True, timeout=20, check=False,
        )
    except Exception:  # noqa: BLE001
        return None
    return parse_duration_from_ffmpeg_stderr((out.stderr or "") + (out.stdout or ""))


def has_subtitles_filter(ffmpeg: str = "ffmpeg") -> Optional[bool]:
    """确认 ffmpeg 是否编译了 libass 的 subtitles 滤镜；探测失败返回 None。"""
    exe = find_binary(ffmpeg)
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "-hide_banner", "-filters"],
            capture_output=True, text=True, timeout=20, check=False,
        )
    except Exception:  # noqa: BLE001
        return None
    return " subtitles " in (out.stdout or "")
