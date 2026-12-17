"""时间轴引擎：视频拍摄时间解析 + Heygo 时间轴映射 + 时钟校准。

核心公式（全项目唯一定义，勿在别处重复实现）::

    video_seconds = (heygo_time - recording_start).total_seconds() + clock_offset_s

* ``recording_start``：视频开始拍摄的绝对时刻（来自 OSV/MP4 文件名 ``CAM_YYYYMMDDHHMMSS_*``，
  可用同目录原始 OSV 或容器元数据交叉验证）。
* ``clock_offset_s``：**相机时钟 − 参照时钟（Heygo）**，单位秒。
  相机比手机快 7 秒 → ``clock_offset_s = +7``，同一 Heygo 事件在视频里出现得更晚 7 秒。
* 校准方法：找一个清晰锚点（摔倒 / 急停 / 起滑），记录它在视频中的秒数 ``v`` 与该动作的
  Heygo 时刻 ``h``，调用 :func:`compute_clock_offset` 即可反推出 offset。

本模块所有函数不依赖第三方库；探测类函数在缺少外部工具时优雅降级。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .models import TimelineError, parse_iso

# 匹配 DJI 原始文件名，例如：
#   CAM_20261215121850_0001_D.OSV
#   CAM_20261215121850_0001_D.panorama.4K.mp4
CAMERA_NAME_RE = re.compile(r"^CAM_(\d{14})_\d{4}_[A-Za-z]", re.IGNORECASE)


def parse_camera_filename(name: str) -> Optional[datetime]:
    """从 DJI 文件名解析拍摄开始时间（naive，相机本地时间）。

    返回 None 表示文件名不符合 ``CAM_YYYYMMDDHHMMSS_*`` 规范。
    同时兼容 Windows 反斜杠路径（在 macOS/Linux 上也能解析）。
    """
    base = re.split(r"[\\/]", str(name))[-1]
    m = CAMERA_NAME_RE.match(base)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def attach_timezone(naive: datetime, tz_hours: float = 8.0) -> datetime:
    """给 naive datetime 附上固定 UTC 偏移时区（默认 +08:00）。"""
    if naive.tzinfo is not None:
        return naive
    return naive.replace(tzinfo=timezone(timedelta(hours=tz_hours)))


def source_recording_start(path: str, tz_hours: float = 8.0) -> datetime:
    """获取视频素材的拍摄开始绝对时刻。

    优先取文件名中的 14 位时间（DJI 相机本地时间），缺时区信息，按 ``tz_hours``
    补上偏移（默认 +08:00，即北京时间）。
    """
    naive = parse_camera_filename(path)
    if naive is None:
        raise TimelineError(
            f"无法从文件名解析拍摄时间（需形如 CAM_YYYYMMDDHHMMSS_0001_D.*）：{Path(path).name}"
        )
    return attach_timezone(naive, tz_hours)


def video_seconds_for(
    heygo_time: datetime, recording_start: datetime, clock_offset_s: float = 0.0
) -> float:
    """把 Heygo 绝对时刻映射为源视频内的秒数（见模块头公式）。"""
    if heygo_time.tzinfo is None or recording_start.tzinfo is None:
        raise TimelineError("heygo_time 与 recording_start 必须为带时区的 datetime")
    delta = (heygo_time - recording_start).total_seconds() + float(clock_offset_s)
    return round(delta, 3)


def heygo_time_at(
    video_seconds: float, recording_start: datetime, clock_offset_s: float = 0.0
) -> datetime:
    """把源视频内秒数反算回 Heygo 绝对时刻（video_seconds_for 的逆运算）。"""
    return recording_start + timedelta(seconds=float(video_seconds) - float(clock_offset_s))


def compute_clock_offset(
    recording_start: datetime,
    video_seconds: float,
    heygo_time: datetime,
) -> float:
    """由一个人工锚点反推 ``clock_offset_s``。

    参数
    ----
    recording_start : 视频开拍绝对时刻
    video_seconds   : 锚点动作在视频中出现的秒数（从 0 开始）
    heygo_time      : 同一动作在 Heygo 数据里的绝对时刻
    """
    base = (heygo_time - recording_start).total_seconds()
    return round(float(video_seconds) - base, 3)


def map_span_to_clip(
    start_time: datetime,
    end_time: datetime,
    recording_start: datetime,
    clock_offset_s: float = 0.0,
    source_duration_s: Optional[float] = None,
) -> tuple[float, float, list[str]]:
    """把 Heygo 时间区间映射为视频内的 [start_s, end_s]，并做越界处理。

    返回 ``(clip_start_s, clip_end_s, warnings)``：
    - 起点小于 0 会被夹到 0，并产生 warning（说明该段开头早于视频开拍）。
    - 若已知视频总时长，超过末尾会被夹到总时长。
    """
    warnings: list[str] = []
    start_s = video_seconds_for(start_time, recording_start, clock_offset_s)
    end_s = video_seconds_for(end_time, recording_start, clock_offset_s)

    if start_s < 0:
        warnings.append(f"分段起点 {start_s:.2f}s 早于视频开拍，已夹到 0")
        start_s = 0.0
    if source_duration_s is not None:
        if start_s > source_duration_s:
            warnings.append(
                f"分段起点 {start_s:.2f}s 超出视频时长 {source_duration_s:.2f}s"
            )
        end_s = min(end_s, source_duration_s)
    if end_s <= start_s:
        raise TimelineError(
            f"无效剪辑区间：start={start_s:.2f}s end={end_s:.2f}s"
        )
    return round(start_s, 3), round(end_s, 3), warnings


def _which(name: str) -> Optional[str]:
    return shutil.which(name)


def probe_media_info(
    path: str, ffprobe: str = "ffprobe", timeout: float = 20.0
) -> dict:
    """用 ffprobe 读取容器信息（时长 + creation_time）。工具缺失时返回空 dict。

    不抛异常——探测只是辅助信息，缺 ffprobe 时应继续用文件名时间。
    """
    exe = _which(ffprobe)
    if not exe:
        return {}
    try:
        out = subprocess.run(
            [
                exe, "-v", "error", "-show_entries",
                "format=duration:format_tags=creation_time",
                "-of", "json", str(path),
            ],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
    except Exception:  # noqa: BLE001 - 探测失败一律降级
        return {}
    if out.returncode != 0:
        return {}
    try:
        data = json.loads(out.stdout or "{}")
    except json.JSONDecodeError:
        return {}
    fmt = data.get("format") or {}
    info: dict = {}
    try:
        if fmt.get("duration") is not None:
            info["duration_s"] = float(fmt["duration"])
    except (TypeError, ValueError):
        pass
    tags = fmt.get("tags") or {}
    created = tags.get("creation_time")
    if created:
        try:
            info["creation_time"] = parse_iso(created)
        except ValueError:
            info["creation_time_raw"] = created
    return info


def read_container_creation_time(
    path: str, ffprobe: str = "ffprobe"
) -> Optional[datetime]:
    """读取容器创建时间（若存在且可解析），否则返回 None。"""
    return probe_media_info(path, ffprobe=ffprobe).get("creation_time")


def format_hms(seconds: float) -> str:
    """把秒数格式化为 h:mm:ss.cc（用于日志/报告）。"""
    if seconds < 0:
        sign = "-"
        seconds = -seconds
    else:
        sign = ""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{sign}{h}:{m:02d}:{s:05.2f}"
