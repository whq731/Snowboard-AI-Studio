"""时间工具：UTC 归一化、ISO 解析、时区偏移解析。

与旧版 ``snowboard_studio.models.parse_iso`` 的差别：本包要求时间必须带时区，
**不会把无时区时间静默当成 UTC 或本机时区**（DESIGN.md §6.1）。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

_OFFSET_RE = re.compile(r"^(?:UTC|GMT)?\s*([+-])(\d{1,2})(?::?(\d{2}))?$", re.IGNORECASE)


def parse_aware(value: str) -> datetime:
    """解析带时区的 ISO 8601 时间；缺时区抛 ValueError。"""
    text = (value or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError(f"时间缺少时区偏移（不会自动假定时区）：{value!r}")
    return dt


def iso_utc(dt: datetime) -> str:
    """带时区 datetime → UTC ISO 文本（Z 结尾；有微秒时保留小数秒）。"""
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def iso_local(dt: datetime) -> str:
    """带时区 datetime → 保留原偏移的 ISO 文本（有微秒时保留小数秒）。"""
    return dt.isoformat()


def parse_utc(value: str) -> datetime:
    return parse_aware(value)


def to_ms(dt: datetime) -> int:
    return int(round(dt.timestamp() * 1000))


def parse_tz_offset(text: str) -> timezone:
    """把 ``+08:00`` / ``+0800`` / ``UTC+8`` / ``-05:30`` 解析为 timezone。"""
    if isinstance(text, timezone):
        return text
    m = _OFFSET_RE.match((text or "").strip())
    if not m:
        raise ValueError(f"无法解析时区偏移：{text!r}（应形如 +08:00 / +0800 / -05:30）")
    sign = 1 if m.group(1) == "+" else -1
    hours = int(m.group(2))
    minutes = int(m.group(3) or 0)
    if hours > 23 or minutes > 59:
        raise ValueError(f"时区偏移超出范围：{text!r}")
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def parse_exif_datetime(text: str) -> tuple[datetime | None, bool]:
    """解析 ExifTool 风格时间（``YYYY:MM:DD HH:MM:SS`` 或带偏移）。

    返回 ``(datetime, has_timezone)``；无时区时返回 naive datetime 且 has_timezone=False。
    """
    if not text:
        return None, False
    s = str(text).strip().strip('"')
    # ExifTool 也可能给 "2026:12:15 12:18:30+08:00" 或 "2026-12-15T12:18:30+08:00"
    norm = s.replace(":", "-", 2) if re.match(r"^\d{4}:\d{2}:\d{2}", s) else s
    norm = norm.replace(" ", "T", 1) if "T" not in norm and " " in norm else norm
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError:
        return None, False
    return dt, dt.tzinfo is not None
