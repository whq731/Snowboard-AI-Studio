"""端到端 demo：用 ffmpeg 合成一段「假素材视频」，跑通 选片 → 清单 → HUD → 成片。

用途：没有真实 Osmo 360 素材的机器（CI / 首次克隆）也能验证整条渲染管线。
合成视频的文件名遵守 DJI 命名规范 ``CAM_YYYYMMDDHHMMSS_XXXX_X.*``，
这样它就能被时间轴引擎识别为 2026-12-15 12:18:50 +08:00 开拍，
与归档里第 7 趟（12:18:50 开始，157.36 秒）的 Heygo 分段时间轴直接对齐。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from . import ffmpeg_cmd
from .models import RenderError

# 与归档中 2026-12-15 第 7 趟（run_id 073ed983-…）开拍时刻一致
DEMO_RECORDING_START = "20261215121850"
DEMO_SOURCE_NAME = f"CAM_{DEMO_RECORDING_START}_0001_D.test.mp4"
DEMO_DURATION_S = 170.0


def make_test_video(
    out_path: str | Path,
    *,
    duration_s: float = DEMO_DURATION_S,
    width: int = 960,
    height: int = 540,
    fps: int = 15,
    ffmpeg: str = "ffmpeg",
) -> Path:
    """合成测试素材：彩条运动图案 + 440Hz 正弦音，时长 ``duration_s`` 秒。"""
    exe = ffmpeg_cmd.find_binary(ffmpeg) or (ffmpeg if Path(ffmpeg).exists() else None)
    if not exe:
        raise RenderError("找不到 ffmpeg，无法生成 demo 素材")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        exe, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i",
        f"testsrc2=size={width}x{height}:rate={fps}:duration={duration_s:.2f}",
        "-f", "lavfi", "-i",
        f"sine=frequency=440:duration={duration_s:.2f}",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k",
        "-shortest", "-movflags", "+faststart",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, check=False)
    if proc.returncode != 0:
        raise RenderError(f"合成 demo 素材失败：{(proc.stderr or '').strip()[-500:]}")
    return out


def demo_source_path(out_dir: str | Path, *, ffmpeg: str = "ffmpeg", duration_s: float = DEMO_DURATION_S) -> Path:
    """确保 demo 素材存在并返回其路径。"""
    p = Path(out_dir) / DEMO_SOURCE_NAME
    if not p.exists() or p.stat().st_size == 0:
        make_test_video(p, duration_s=duration_s, ffmpeg=ffmpeg)
    return p
