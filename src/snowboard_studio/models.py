"""基础数据模型与时间工具。

约定：
- 所有对外暴露的时间均为带时区的 datetime（Heygo 返回带 +08:00 偏移）。
- 本模块不依赖任何第三方库。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional


class StudioError(Exception):
    """项目内所有可预期错误的基类。"""


class ArchiveError(StudioError):
    """归档数据缺失或格式错误。"""


class TimelineError(StudioError):
    """时间解析或时间轴映射错误。"""


class ManifestError(StudioError):
    """剪辑清单校验失败。"""


class RenderError(StudioError):
    """视频渲染失败。"""


def parse_iso(value: str) -> datetime:
    """解析 ISO 8601 时间为带时区的 datetime。

    支持结尾 ``Z`` 以及 ``+08:00`` 形式；无时区信息时按 UTC 处理并保留标记，
    避免平台相关的本地时区误读。
    """
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def iso(dt: datetime) -> str:
    """把带时区 datetime 输出为 ISO 8601 字符串（秒级，保持偏移）。"""
    return dt.isoformat(timespec="seconds")


@dataclass(frozen=True)
class SourceRef:
    """一段视频素材：路径 + 拍摄开始绝对时刻。"""

    path: str
    recording_start: datetime


@dataclass(frozen=True)
class SegmentSpan:
    """一个 Heygo 分段的起止时间（end 为推算值）。"""

    index: int
    start_time: datetime
    end_time: datetime

    @property
    def duration_s(self) -> float:
        return (self.end_time - self.start_time).total_seconds()


def require_mapping(value: Any, name: str) -> dict:
    """断言 value 是 dict，否则抛出 ArchiveError。"""
    if not isinstance(value, dict):
        raise ArchiveError(f"{name} 应为对象（dict），实际为 {type(value).__name__}")
    return value


def optional_float(value: Any) -> Optional[float]:
    """把可能为 None / 字符串的数值转成 float，失败返回 None。"""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
